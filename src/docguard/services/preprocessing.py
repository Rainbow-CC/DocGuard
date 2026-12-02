"""Application-owned DOCX preparation executed on the application host."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from urllib.request import url2pathname

from docguard.domain.models import AuditAttempt, AuditTask
from docguard.settings import Settings
from docguard.services.vision import QwenVisionAdapter, VisionAdapter, VisionResponseCache

logger = logging.getLogger("docguard.preprocessing")
MAX_VISION_IMAGES = 50
MAX_VISION_WORKERS = 10


class PreprocessingError(RuntimeError):
    pass


class AuditPreprocessor(Protocol):
    # 约定预处理器为指定任务和执行轮次生成审核输入。
    def prepare(self, task: AuditTask, attempt: AuditAttempt) -> None: ...


class NoopPreprocessor:
    """Test seam for artifact-only unit tests."""

    # 为只验证产物流程的测试提供空预处理实现。
    def prepare(self, task: AuditTask, attempt: AuditAttempt) -> None:
        return None


class NativeDocxPreprocessor:
    """Build the same evidence bundle on Windows and Linux."""

    # 绑定脚本目录、渲染器配置和可注入的视觉分析依赖。
    def __init__(
        self,
        settings: Settings,
        vision_adapter: VisionAdapter | None = None,
        vision_cache: VisionResponseCache | None = None,
    ) -> None:
        self.skill_root = settings.skill_root / "docx-tech-architecture-audit"
        self.write_root = settings.result_write_root
        self.soffice = settings.soffice
        self.vision_adapter = vision_adapter or QwenVisionAdapter()
        self.vision_cache = vision_cache or VisionResponseCache(settings.database_path)

    # 从本地 DOCX 提取结构和图片，为本轮审核准备证据与可选视觉结果。
    def prepare(self, task: AuditTask, attempt: AuditAttempt) -> None:
        if task.review_type is None:
            raise PreprocessingError("Task has no frozen review type definition")
        uri = urlsplit(task.document.source_uri)
        if uri.scheme != "file" or uri.netloc not in {"", "localhost"}:
            raise PreprocessingError("DOCX source must be a local file URI")
        # 按宿主平台解析文件 URI，兼容 Windows 盘符和经过百分号编码的路径。
        document = Path(url2pathname(uri.path))
        attempt_dir = self.write_root / task.task_id / attempt.attempt_id
        work = attempt_dir / "work"
        extracted = work / "extracted"
        evidence = attempt_dir / "evidence"
        review_pack = self.skill_root / "review-packs" / "technical-architecture"
        (work / "vision-responses").mkdir(parents=True, exist_ok=True)
        evidence.mkdir(exist_ok=True)

        render_options = ["--soffice", self.soffice] if self.soffice else []
        self._script(
            "extract_docx_structure.py",
            document,
            "--output",
            extracted,
            "--render-png",
            "--revision-mode",
            "accept",
            *render_options,
        )
        self._script(
            "build_audit_packet.py",
            extracted / "document-structure.json",
            "--context-output",
            work / "audit-context.md",
            "--evidence-output",
            work / "audit-evidence.json",
        )
        shutil.copyfile(work / "audit-evidence.json", evidence / "audit-evidence.json")
        shutil.copytree(extracted / "rendered", evidence / "rendered")
        if task.review_type.visual_policy.get("enabled"):
            self._script(
                "build_vision_prompt.py",
                "--template",
                review_pack / "vision-prompt.md",
                "--schema",
                review_pack / "vision-facts.schema.json",
                "--output",
                work / "vision-prompt.txt",
            )
            self._understand_images(task, attempt)

    # 用应用的 Python 环境执行预处理脚本，并将启动或执行失败转换为预处理错误。
    def _script(self, name: str, *arguments: str | Path) -> None:
        # 复用应用的 Python 环境，让 Windows 和 Linux 通过同一入口调用脚本。
        command = [sys.executable, "-X", "utf8", str(self.skill_root / "scripts" / name)]
        command.extend(map(str, arguments))
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=900,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PreprocessingError(f"Unable to run {name}: {exc}") from exc
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()
            raise PreprocessingError(
                f"{name} failed (exit {completed.returncode}): {detail[-2000:]}"
            )
        if completed.stderr.strip():
            logger.warning("preprocessing.script name=%s stderr=%s", name, completed.stderr.strip())

    # 汇总候选渲染图的视觉分析结果，限制图片数量和并发量。
    def _understand_images(self, task: AuditTask, attempt: AuditAttempt) -> None:
        work = self.write_root / task.task_id / attempt.attempt_id / "work"
        prompt = (work / "vision-prompt.txt").read_text(encoding="utf-8")
        rendered = work / "extracted" / "rendered"
        raw_dir = work / "vision-responses"
        images = sorted(rendered.glob("*.png"))
        if len(images) > MAX_VISION_IMAGES:
            raise PreprocessingError(
                f"Visual review has {len(images)} images; maximum is {MAX_VISION_IMAGES}. No model calls were made."
            )
        raw_dir.mkdir(exist_ok=True)

        # 读取单张图片并通过缓存复用或生成视觉分析产物。
        def understand(image: Path) -> None:
            raw = raw_dir / f"{image.stem}.raw.txt"
            try:
                response, cached = self.vision_cache.get_or_create(
                    image.read_bytes(), prompt, self.vision_adapter
                )
                raw.write_text(response.raw_response, encoding="utf-8")
                logger.info(
                    "vision.completed task_id=%s image=%s cache_hit=%s",
                    task.task_id,
                    image.stem,
                    cached,
                )
            except Exception as exc:
                raw.write_text("图片理解失败\n", encoding="utf-8")
                logger.warning(
                    "vision.failed task_id=%s image=%s error=%s", task.task_id, image.stem, exc
                )

        logger.info(
            "vision.batch_started task_id=%s images=%s max_workers=%s",
            task.task_id,
            len(images),
            MAX_VISION_WORKERS,
        )
        with ThreadPoolExecutor(
            max_workers=MAX_VISION_WORKERS, thread_name_prefix="docguard-vision"
        ) as executor:
            futures = [executor.submit(understand, image) for image in images]
            for future in as_completed(futures):
                future.result()
