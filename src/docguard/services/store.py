from __future__ import annotations

from contextlib import closing
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Protocol

from docguard.settings import Settings
from docguard.services.sqlite import connect_existing_database

from docguard.domain.models import AuditTask, TaskStatus


class TaskStore(Protocol):
    """Persistence boundary shared by the development and durable stores."""

    # 保存任务初始快照并返回任务。
    def create(self, task: AuditTask) -> AuditTask: ...

    # 按 ID 读取指定任务。
    def get(self, task_id: str) -> AuditTask: ...

    # 枚举存储中的任务快照。
    def list(self) -> list[AuditTask]: ...

    # 保存执行进度及可选的状态变更。
    def update(
        self, task: AuditTask, status: TaskStatus | None = None, error: str | None = None
    ) -> AuditTask: ...


class InMemoryTaskStore:
    """Small test double for workflows that do not need durable state."""

    # 初始化供测试或临时运行使用的内存任务表。
    def __init__(self) -> None:
        self._tasks: dict[str, AuditTask] = {}

    # 将新任务写入内存索引。
    def create(self, task: AuditTask) -> AuditTask:
        self._tasks[task.task_id] = task
        return task

    # 按 ID 从内存索引定位任务。
    def get(self, task_id: str) -> AuditTask:
        return self._tasks[task_id]

    # 返回当前内存索引中的任务。
    def list(self) -> list[AuditTask]:
        return list(self._tasks.values())

    # 更新内存中的任务快照和状态。
    def update(self, task: AuditTask, status: TaskStatus | None = None, error: str | None = None) -> AuditTask:
        if status is not None:
            task.status = status
        task.error = error
        task.updated_at = datetime.now().astimezone()
        self._tasks[task.task_id] = task
        return task


class SQLiteTaskStore:
    """Durable local task store backed by the Python standard-library SQLite driver."""

    # 绑定 SQLite 文件路径，供后续任务读写使用。
    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)

    # 根据环境配置创建 SQLite 任务存储。
    @classmethod
    def from_environment(cls) -> SQLiteTaskStore:
        return cls(Settings.from_environment().database_path)

    # 把新任务序列化为初始快照并插入数据库。
    def create(self, task: AuditTask) -> AuditTask:
        payload = task.model_dump_json()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO audit_tasks (task_id, project_id, created_at, updated_at, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.project_id,
                    task.created_at.isoformat(),
                    task.updated_at.isoformat(),
                    payload,
                ),
            )
        return task

    # 按任务 ID 读取并反序列化持久化快照。
    def get(self, task_id: str) -> AuditTask:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT payload FROM audit_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            raise KeyError(task_id)
        return AuditTask.model_validate_json(row["payload"])

    # 反序列化数据库中的任务快照，供列表和收集逻辑使用。
    def list(self) -> list[AuditTask]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute("SELECT payload FROM audit_tasks").fetchall()
        return [AuditTask.model_validate_json(row["payload"]) for row in rows]

    # 保存任务快照及更新时间，持久化当前执行状态。
    def update(
        self, task: AuditTask, status: TaskStatus | None = None, error: str | None = None
    ) -> AuditTask:
        if status is not None:
            task.status = status
        task.error = error
        task.updated_at = datetime.now().astimezone()
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                UPDATE audit_tasks
                SET project_id = ?, updated_at = ?, payload = ?
                WHERE task_id = ?
                """,
                (task.project_id, task.updated_at.isoformat(), task.model_dump_json(), task.task_id),
            )
        if cursor.rowcount == 0:
            raise KeyError(task.task_id)
        return task

    # 连接已初始化的 SQLite 任务库。
    def _connect(self) -> sqlite3.Connection:
        connection = connect_existing_database(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection
