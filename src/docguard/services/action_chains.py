"""Render local ADK tool traces for the operator console."""

import json
from pathlib import Path

from docguard.domain.models import AuditTask
from docguard.services.artifacts import ArtifactStore


# 将最近一次执行中各 Agent 的工具调用记录渲染为 Markdown。
def render_action_chain(task: AuditTask, artifacts: ArtifactStore) -> str | None:
    if not task.attempts:
        return None
    attempt = task.attempts[-1]
    work = artifacts.write_root / task.task_id / attempt.attempt_id / "work"
    sections = []
    for run in attempt.agent_runs:
        path: Path = work / f"{run.agent.artifact_stem}.adk-tools.jsonl"
        if path.is_file():
            calls = [
                json.loads(line)["tool"]
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.endswith("}")
            ]
            if calls:
                sections.append(
                    f"## {run.agent.agent_id}\n\n"
                    + "\n".join(f"{index}. `{name}`" for index, name in enumerate(calls, 1))
                )
    return "# Google ADK\n\n" + "\n\n".join(sections) + "\n" if sections else None
