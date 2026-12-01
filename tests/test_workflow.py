from dataclasses import replace
from hashlib import sha256

import pytest
from google.adk.models import lite_llm
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import PrivateAttr

from docguard.domain.models import AgentBackend, CreateTaskRequest, InputDocument, TaskStatus
from docguard.services.action_chains import render_action_chain
from docguard.services.store import InMemoryTaskStore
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
    write_docx(source)
    service = AuditTaskService(
        InMemoryTaskStore(),
        review_type_registry,
        settings=replace(Settings.from_environment(), result_write_root=tmp_path / "results"),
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
    if expected is TaskStatus.COMPLETED:
        assert completed.findings == []
        assert "技术文档审核报告" in completed.report_markdown
        assert "`submit_findings`" in render_action_chain(completed, service.artifacts)
    else:
        assert "without a validated findings submission" in completed.error
