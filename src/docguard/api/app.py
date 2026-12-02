import logging
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from docguard.domain.models import (
    CreateTaskRequest,
    TaskCreatedResponse,
    UploadDocumentResponse,
)
from docguard.logging_config import configure_logging
from docguard.settings import Settings
from docguard.services.action_chains import render_action_chain
from docguard.services.adk import ADK_APP_NAME
from docguard.services.profiles import ReviewTypeRegistry
from docguard.services.store import SQLiteTaskStore
from docguard.services.tasks import AuditTaskService
from docguard.services.uploads import UploadStorage, UploadTooLargeError, UploadValidationError


settings = Settings.from_environment()
configure_logging(settings)
logger = logging.getLogger("docguard.api")

store = SQLiteTaskStore(settings.database_path)
review_types = ReviewTypeRegistry(store.database_path)
service = AuditTaskService(store, review_types, settings=settings)
app = FastAPI(title="DocGuard", version="0.1.0")
app.state.upload_storage = UploadStorage(
    settings.upload_write_root, max_upload_bytes=settings.upload_max_bytes
)

_WEB_ROOT = Path(__file__).parent
app.mount("/static", StaticFiles(directory=_WEB_ROOT / "static"), name="static")
templates = Jinja2Templates(directory=_WEB_ROOT / "templates")
_DASHBOARD_ASSET_VERSION = "adk-events-v1"


# 从应用状态获取上传存储，便于替换依赖。
def get_upload_storage(request: Request) -> UploadStorage:
    return request.app.state.upload_storage


# 渲染操作台并传入静态资源版本和导出开关。
@app.get("/", include_in_schema=False)
def dashboard(request: Request):
    """Serve the operator console while keeping the API usable independently."""
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "dashboard_asset_version": _DASHBOARD_ASSET_VERSION,
            "action_chain_export_enabled": settings.action_chain_export_enabled,
            "adk_app_name": ADK_APP_NAME,
            "adk_web_url": f"http://127.0.0.1:{settings.adk_web_port}/dev-ui/",
        },
    )


# 提供用于探活的轻量接口。
@app.get("/healthz")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


# 列出已启用审核类型的公开字段，供表单选择。
@app.get("/api/v1/review-types")
def list_review_types():
    """Return the enabled, startup-loaded review products for the creation form."""
    return [
        {
            "review_type_id": definition.review_type_id,
            "version": definition.version,
            "display_name": definition.display_name,
            "description": definition.description,
        }
        for definition in review_types.list()
    ]


# 保存任务配置并注册进程内后台审核回调。
@app.post("/api/v1/tasks", response_model=TaskCreatedResponse, status_code=status.HTTP_202_ACCEPTED)
def create_task(request: CreateTaskRequest, background_tasks: BackgroundTasks) -> TaskCreatedResponse:
    try:
        task = service.create(request)
    except KeyError as exc:
        logger.warning("task.create.rejected review_type_id=%s error=%s", request.review_type_id, exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # 后台回调随应用进程运行。SQLite 保存任务状态，进程重启后不会自动重放回调。
    background_tasks.add_task(service.run, task.task_id)
    logger.info("task.queued task_id=%s backend=%s", task.task_id, task.agent_backend.value)
    return TaskCreatedResponse(
        task_id=task.task_id,
        status=task.status,
        status_url=f"/api/v1/tasks/{task.task_id}",
    )


# 按创建时间倒序返回任务，供操作台刷新。
@app.get("/api/v1/tasks")
def list_tasks():
    """List tasks newest first for the operator console."""
    return sorted(store.list(), key=lambda task: task.created_at, reverse=True)


# 验证并保存上传的 DOCX，返回任务可引用的文件 URI。
@app.post(
    "/api/v1/agents/{agent_id}/uploads",
    response_model=UploadDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    agent_id: str,
    file: Annotated[UploadFile, File(description="DOCX document to make available to the agent")],
    upload_storage: Annotated[UploadStorage, Depends(get_upload_storage)],
) -> UploadDocumentResponse:
    try:
        stored = await upload_storage.store_docx(agent_id, file)
    except UploadTooLargeError as exc:
        logger.warning("upload.rejected_too_large agent_id=%s error=%s", agent_id, exc)
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
    except UploadValidationError as exc:
        logger.warning("upload.rejected agent_id=%s error=%s", agent_id, exc)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("upload.persistence_failed agent_id=%s", agent_id)
        raise HTTPException(status_code=500, detail="Unable to persist upload") from exc
    finally:
        await file.close()

    return UploadDocumentResponse(
        upload_id=stored.upload_id,
        agent_id=stored.agent_id,
        filename=stored.filename,
        size_bytes=stored.size_bytes,
        content_sha256=stored.sha256,
        agent_path=stored.agent_path,
        source_uri=stored.source_uri,
    )


# 按 ID 查询已保存的任务状态和审核结果。
@app.get("/api/v1/tasks/{task_id}")
def get_task(task_id: str):
    try:
        return store.get(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc


# 返回供操作台证据抽屉使用的证据数据。
@app.get("/api/v1/tasks/{task_id}/evidence")
def get_task_evidence(task_id: str):
    """Return the safe evidence bundle projection used by the review drawer."""
    try:
        task = store.get(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    try:
        evidence = service.artifacts.evidence_presentation(task)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if evidence is None:
        raise HTTPException(status_code=404, detail="Evidence bundle is not available")
    return evidence


# 按任务和图片 ID 返回证据包内的 PNG。
@app.get("/api/v1/tasks/{task_id}/evidence/images/{image_id}")
def get_task_evidence_image(task_id: str, image_id: str) -> FileResponse:
    try:
        task = store.get(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    try:
        image_path = service.artifacts.evidence_image_path(task, image_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if image_path is None:
        raise HTTPException(status_code=404, detail="Evidence image is not available")
    return FileResponse(image_path, media_type="image/png")


# 下载已生成的 Markdown 报告，并兼容中文文件名。
@app.get("/api/v1/tasks/{task_id}/report.md")
def download_task_report(task_id: str) -> Response:
    """Download the deterministic Markdown report for a completed task."""
    try:
        task = store.get(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    if task.report_markdown is None:
        raise HTTPException(status_code=409, detail="Report is not available yet")

    source_filename = task.document.filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    document_stem = Path(source_filename).stem or "document"
    filename = f"docguard-report-{document_stem}-{task.task_id}.md"
    fallback_filename = f"docguard-report-{task.task_id}.md"
    logger.info("task.report.downloaded task_id=%s filename=%s", task.task_id, filename)
    return Response(
        content=task.report_markdown,
        media_type="text/markdown",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{fallback_filename}"; '
                f"filename*=UTF-8''{quote(filename, safe='')}"
            )
        },
    )


# 导出最近一次审核的 ADK 工具调用记录，受配置开关控制。
@app.get("/api/v1/tasks/{task_id}/action-chain.md")
def download_task_action_chain(task_id: str) -> Response:
    if not settings.action_chain_export_enabled:
        raise HTTPException(status_code=404, detail="Action chain export is disabled")
    try:
        task = store.get(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    content = render_action_chain(task, service.artifacts)
    if content is None:
        raise HTTPException(status_code=409, detail="ADK action chain is unavailable")
    return Response(
        content, media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="docguard-action-chain-{task.task_id}.md"'},
    )


# 尝试重新收集已落盘的审核结果。
@app.post("/api/v1/tasks/{task_id}/collect")
def collect_task(task_id: str):
    """Internal worker hook to reconcile an artifact after worker execution."""
    logger.info("task.collect.requested task_id=%s", task_id)
    try:
        return service.collect(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
