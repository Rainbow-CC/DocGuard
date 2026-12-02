from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from docguard.services.adk import DocGuardAdk
from docguard.domain.models import (
    AgentBackend,
    AgentRun,
    AgentRunStatus,
    AttemptStatus,
    AuditAttempt,
    AuditTask,
    CreateTaskRequest,
    TaskStatus,
)
from docguard.services.artifacts import ArtifactStore, ArtifactValidationError
from docguard.services.profiles import ReviewTypeRegistry
from docguard.services.preprocessing import AuditPreprocessor, NativeDocxPreprocessor
from docguard.services.reporting import render_markdown
from docguard.services.store import TaskStore
from docguard.settings import Settings

_UNSET = object()
logger = logging.getLogger("docguard.tasks")


class AuditTaskService:
    # 装配任务编排所需的注册表、存储、预处理和 ADK 执行器。
    def __init__(
        self,
        store: TaskStore,
        review_types: ReviewTypeRegistry,
        artifacts: ArtifactStore | None = None,
        adk: DocGuardAdk | None = None,
        preprocessor: AuditPreprocessor | None = None,
        settings: Settings | None = None,
    ) -> None:
        settings = settings or Settings.from_environment()
        self.store = store
        self.review_types = review_types
        self.artifacts = artifacts or ArtifactStore(settings.result_write_root)
        self.adk = adk or DocGuardAdk(settings, self.artifacts)
        self.preprocessor = preprocessor or NativeDocxPreprocessor(settings)
        self.adk_model = settings.adk_model

    # 校验审核配置并创建待执行任务，固化本轮使用的 Agent 和模型。
    def create(self, request: CreateTaskRequest) -> AuditTask:
        review_type = self.review_types.get(request.review_type_id)
        agents = review_type.resolved_agents()
        if not agents:
            raise KeyError(f"Review type {request.review_type_id} has no registered agents")
        if any(agent.agent_backend != AgentBackend.GOOGLE_ADK for agent in agents):
            raise KeyError(f"Review type {request.review_type_id} requires an ADK agent definition")
        # 创建任务时固化实际使用的 Agent 和模型，后台执行直接使用这份配置。
        review_type.agents = [
            agent.model_copy(update={"agent_model_ref": self.adk_model}) for agent in agents
        ]
        task = AuditTask(
            document=request.document,
            profile=review_type.profile,
            review_type=review_type,
            agent_backend=AgentBackend.GOOGLE_ADK,
        )
        created = self.store.create(task)
        logger.info(
            "task.created task_id=%s backend=%s review_type=%s@%s filename=%s",
            created.task_id,
            created.agent_backend.value,
            created.review_type.review_type_id,
            created.review_type.version,
            created.document.filename,
        )
        return created

    # 为排队任务执行预处理、并行审核和结果收集。
    def run(self, task_id: str) -> AuditTask:
        task = self.store.get(task_id)
        if task.status is not TaskStatus.QUEUED:
            return task
        attempt = None
        try:
            attempt = self.artifacts.prepare(task)
            task.attempts.append(attempt)
            self._set_attempt_status(attempt, AttemptStatus.RUNNING)
            self.store.update(task, status=TaskStatus.RUNNING, error=None)
            self.preprocessor.prepare(task, attempt)
            self._dispatch_agent_runs(task, attempt)
            self._set_attempt_status(attempt, AttemptStatus.COLLECTING)
            self.store.update(task, status=TaskStatus.COLLECTING, error=attempt.error)
            return self.collect(task_id, attempt.attempt_id)
        except Exception as exc:
            logger.exception("task.run.failed task_id=%s", task_id)
            if attempt is not None:
                self._set_attempt_status(attempt, AttemptStatus.FAILED, str(exc))
            return self.store.update(task, status=TaskStatus.FAILED, error=str(exc))

    # 以磁盘中的结果为准核对本轮状态，结果齐全时生成报告。
    def collect(self, task_id: str, attempt_id: str | None = None) -> AuditTask:
        """Reconcile a durable agent result after a local run."""
        task = self.store.get(task_id)
        logger.info("task.collect.started task_id=%s attempt_id=%s", task_id, attempt_id)
        if task.status is TaskStatus.COMPLETED:
            logger.info("task.collect.skipped_completed task_id=%s", task_id)
            return task
        attempt = self._attempt(task, attempt_id)
        try:
            results = self.artifacts.read_results(task, attempt)
        except ArtifactValidationError as exc:
            logger.exception(
                "task.collect.invalid_artifact task_id=%s attempt_id=%s",
                task_id,
                attempt.attempt_id,
            )
            self._set_attempt_status(attempt, AttemptStatus.FAILED, str(exc))
            return self.store.update(task, status=TaskStatus.FAILED, error=str(exc))
        # 以通过校验的结果文件为准。即使执行阶段报错，只要结果齐全仍可生成报告。
        if len(results) < len(attempt.agent_runs):
            completed_stems = {
                f"{result.dimension}.{result.scope}" if result.scope else result.dimension
                for result in results
            }
            for run in attempt.agent_runs:
                if run.agent.artifact_stem in completed_stems:
                    self._set_agent_run_status(run, AgentRunStatus.COMPLETED)
                elif run.status is not AgentRunStatus.FAILED:
                    self._set_agent_run_status(run, AgentRunStatus.COLLECTING)
            if attempt.error and task.agent_backend is AgentBackend.GOOGLE_ADK:
                for run in attempt.agent_runs:
                    if run.status is not AgentRunStatus.COMPLETED:
                        self._set_agent_run_status(
                            run, AgentRunStatus.FAILED, run.error or attempt.error
                        )
                self._set_attempt_status(attempt, AttemptStatus.FAILED, attempt.error)
                return self.store.update(task, status=TaskStatus.FAILED, error=attempt.error)
            self._set_attempt_status(attempt, AttemptStatus.COLLECTING)
            logger.info(
                "task.collect.waiting_for_artifact task_id=%s attempt_id=%s",
                task_id,
                attempt.attempt_id,
            )
            return self.store.update(task, status=TaskStatus.COLLECTING)

        task.findings = [finding for result in results for finding in result.findings]
        findings_by_dimension: dict[str, list] = {}
        for result in results:
            label = (
                result.dimension if result.scope is None else f"{result.dimension} / {result.scope}"
            )
            findings_by_dimension[label] = result.findings
        task.report_markdown = render_markdown(
            task.profile,
            task.findings,
            self.artifacts.read_evidence(task, attempt),
            findings_by_dimension,
        )
        for run in attempt.agent_runs:
            self._set_agent_run_status(run, AgentRunStatus.COMPLETED, None)
        self._set_attempt_status(attempt, AttemptStatus.COMPLETED, None)
        completed = self.store.update(task, status=TaskStatus.COMPLETED, error=None)
        logger.info(
            "task.collect.completed task_id=%s attempt_id=%s findings=%s",
            task_id,
            attempt.attempt_id,
            len(completed.findings),
        )
        return completed

    # 重新收集处于收集中且已创建执行轮次的任务。
    def collect_pending(self) -> list[AuditTask]:
        """Hook for a recurring worker; safe to call repeatedly."""
        reconciled: list[AuditTask] = []
        for task in self.store.list():
            if task.status is TaskStatus.COLLECTING and task.attempts:
                reconciled.append(self.collect(task.task_id))
        return reconciled

    # 更新执行轮次状态和时间戳，按需覆盖已有错误。
    @staticmethod
    def _set_attempt_status(
        attempt: AuditAttempt, status: AttemptStatus, error: str | None | object = _UNSET
    ) -> None:
        attempt.status = status
        if error is not _UNSET:
            attempt.error = error
        attempt.updated_at = datetime.now().astimezone()

    # 更新单个 AgentRun 状态，按需保留此前记录的错误。
    @staticmethod
    def _set_agent_run_status(
        run: AgentRun, status: AgentRunStatus, error: str | None | object = _UNSET
    ) -> None:
        run.status = status
        if error is not _UNSET:
            run.error = error

    # 有界并行执行本轮 Agent，并汇总各自的失败信息。
    def _dispatch_agent_runs(self, task: AuditTask, attempt: AuditAttempt) -> None:
        if not attempt.agent_runs:
            raise ValueError("Review type has no registered audit agents")

        # 单个 Agent 失败时仍等待其余 Agent 结束，再统一核对本轮结果。
        with ThreadPoolExecutor(max_workers=min(len(attempt.agent_runs), 8)) as executor:
            futures = {}
            for run in attempt.agent_runs:
                self._set_agent_run_status(run, AgentRunStatus.RUNNING)
                futures[executor.submit(self.adk.run, task, attempt, run)] = run
            for future in as_completed(futures):
                run = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    logger.exception(
                        "adk.run.failed task_id=%s agent=%s", task.task_id, run.agent.agent_id
                    )
                    self._set_agent_run_status(
                        run, AgentRunStatus.FAILED, str(exc) or type(exc).__name__
                    )
                else:
                    self._set_agent_run_status(run, AgentRunStatus.COLLECTING)
        errors = [run.error for run in attempt.agent_runs if run.error]
        attempt.error = "; ".join(errors) if errors else None

    # 选择指定执行轮次，省略 ID 时使用最近一次。
    @staticmethod
    def _attempt(task: AuditTask, attempt_id: str | None) -> AuditAttempt:
        if not task.attempts:
            raise ValueError(f"Task {task.task_id} has no audit attempt")
        if attempt_id is None:
            return task.attempts[-1]
        for attempt in task.attempts:
            if attempt.attempt_id == attempt_id:
                return attempt
        raise ValueError(f"Unknown attempt {attempt_id}")
