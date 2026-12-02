import asyncio
from dataclasses import replace
from hashlib import sha256

import pytest
from google.adk.cli.service_registry import get_service_registry
from google.adk.models import lite_llm
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import PrivateAttr

from docguard.domain.models import AgentBackend, CreateTaskRequest, InputDocument, TaskStatus
from docguard.services.action_chains import render_action_chain
from docguard.services.adk import ADK_APP_NAME
from docguard.services.store import SQLiteTaskStore
from docguard.services.tasks import AuditTaskService
from docguard.settings import Settings
from test_docx_formatting import write_docx


class AuditModel(BaseLlm):
    _step: int = PrivateAttr(0)

    async def generate_content_async(self, llm_request, stream=False):
        calls = [
            ("load_skill", {"skill_name": "docx-tech-architecture-audit"}),
            (
                "load_skill_resource",
                {
                    "skill_name": "docx-tech-architecture-audit",
                    "file_path": "references/technical-architecture/review-rules.md",
                },
            ),
            (
                "load_skill_resource",
                {
                    "skill_name": "docx-tech-architecture-audit",
                    "file_path": "references/finding-contract.md",
                },
            ),
            ("read_audit_input", {"offset": 0}),
            ("submit_findings", {"findings": []}),
        ]
        name, arguments = calls[self._step]
        self._step += 1
        declared = {tool.name for tool in llm_request.config.tools[0].function_declarations}
        assert name in declared
        assert "run_skill_script" not in declared
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part.from_function_call(name=name, args=arguments)],
            )
        )


class NoSubmissionModel(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Done")]))


@pytest.mark.parametrize(
    "model,expected",
    [
        (AuditModel, TaskStatus.COMPLETED),
        (NoSubmissionModel, TaskStatus.FAILED),
    ],
)
def test_native_docx_to_adk_report(monkeypatch, tmp_path, review_type_registry, model, expected):
    monkeypatch.setattr(lite_llm, "LiteLlm", model)
    source = tmp_path / "local document.docx"
    session_db = tmp_path / "debug storage" / "sessions.db"
    write_docx(source)
    service = AuditTaskService(
        SQLiteTaskStore(review_type_registry.database_path),
        review_type_registry,
        settings=replace(
            Settings.from_environment(),
            result_write_root=tmp_path / "results",
            adk_session_db=session_db,
        ),
    )
    task = service.create(
        CreateTaskRequest(
            review_type_id="technical-architecture",
            document=InputDocument(
                filename=source.name,
                content_sha256=sha256(source.read_bytes()).hexdigest(),
                source_uri=source.as_uri(),
            ),
        )
    )

    completed = service.run(task.task_id)

    assert completed.agent_backend is AgentBackend.GOOGLE_ADK
    assert completed.status is expected, completed.error
    run = completed.attempts[0].agent_runs[0]
    assert run.invocation_id
    assert run.session_id == service.store.get(task.task_id).attempts[0].agent_runs[0].session_id
    assert run.session_id
    web_sessions = get_service_registry().create_session_service(
        f"sqlite:///{session_db.as_posix()}"
    )
    session = asyncio.run(
        web_sessions.get_session(
            app_name=ADK_APP_NAME, user_id=task.task_id, session_id=run.session_id
        )
    )
    assert session and session.events
    if expected is TaskStatus.COMPLETED:
        assert completed.findings == []
        assert "技术文档审核报告" in completed.report_markdown
        assert "`submit_findings`" in render_action_chain(completed, service.artifacts)
        assert any(
            response.name == "submit_findings" and response.response.get("status") == "accepted"
            for event in session.events
            for response in event.get_function_responses()
        )
    else:
        assert "without a validated findings submission" in completed.error
