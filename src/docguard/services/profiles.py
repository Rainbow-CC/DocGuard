from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path

from docguard.domain.models import AuditAgentDefinition, ReviewTypeDefinition
from docguard.settings import Settings
from docguard.services.sqlite import connect_existing_database


class ReviewTypeRegistry:
    """Versioned review types assembled from reusable agent definitions in SQLite.

    The database schema and initial review types are provisioned by operations
    before the application starts.
    """

    # 绑定 SQLite 路径并初始化审核类型的内存视图。
    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)
        self._definitions: dict[str, ReviewTypeDefinition] = {}
        self.reload()

    # 按环境配置的数据库路径创建审核类型注册表。
    @classmethod
    def from_environment(cls) -> ReviewTypeRegistry:
        return cls(Settings.from_environment().database_path)

    # 从数据库重建启用的审核类型及其 Agent 绑定。
    def reload(self) -> None:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT review.definition AS review_definition, agent.definition AS agent_definition
                FROM review_type_definitions AS review
                LEFT JOIN review_type_agent_definitions AS assignment
                  ON assignment.review_type_id = review.review_type_id
                 AND assignment.review_type_version = review.version
                LEFT JOIN agent_definitions AS agent
                  ON agent.agent_definition_pk = assignment.agent_definition_pk
                WHERE review.enabled = 1
                ORDER BY review.review_type_id, review.version, assignment.position
                """
            ).fetchall()
        definitions_by_key: dict[tuple[str, str], ReviewTypeDefinition] = {}
        for row in rows:
            definition = ReviewTypeDefinition.model_validate_json(row["review_definition"])
            key = (definition.review_type_id, definition.version)
            if key not in definitions_by_key:
                definition.agents = []
                definitions_by_key[key] = definition
            if row["agent_definition"] is not None:
                definitions_by_key[key].agents.append(
                    AuditAgentDefinition.model_validate_json(row["agent_definition"])
                )
        definitions = list(definitions_by_key.values())
        self._definitions = {definition.review_type_id: definition for definition in definitions}

    # 按 ID 返回独立的审核类型副本，便于任务固化执行配置。
    def get(self, review_type_id: str) -> ReviewTypeDefinition:
        try:
            # 创建任务时会调整副本中的 Agent 配置，深拷贝避免影响注册表和后续任务。
            return self._definitions[review_type_id].model_copy(deep=True)
        except KeyError as exc:
            raise KeyError(f"Unknown or disabled review type: {review_type_id}") from exc

    # 返回所有已加载审核类型的独立副本。
    def list(self) -> list[ReviewTypeDefinition]:
        return [definition.model_copy(deep=True) for definition in self._definitions.values()]

    # 保存审核类型和 Agent 分配关系，并刷新内存视图。
    def register(self, definition: ReviewTypeDefinition, *, enabled: bool = True) -> None:
        """Install a new immutable version and make it the active version when requested."""
        with closing(self._connect()) as connection, connection:
            if enabled:
                connection.execute(
                    "UPDATE review_type_definitions SET enabled = 0 WHERE review_type_id = ?",
                    (definition.review_type_id,),
                )
            connection.execute(
                """
                INSERT OR REPLACE INTO review_type_definitions
                    (review_type_id, version, enabled, definition)
                VALUES (?, ?, ?, ?)
                """,
                (
                    definition.review_type_id,
                    definition.version,
                    int(enabled),
                    definition.model_dump_json(exclude={"agents"}),
                ),
            )
            self._replace_agent_assignments(connection, definition)
        self.reload()

    # 注册版本化的 Agent 定义，供审核类型分配使用。
    def register_agent(self, definition: AuditAgentDefinition, *, enabled: bool = True) -> None:
        """Register an immutable Agent definition for later reuse by review types."""
        with closing(self._connect()) as connection, connection:
            self._get_or_create_agent_pk(connection, definition, enabled=enabled)

    # 用当前审核类型声明的 Agent 集合重建绑定关系。
    @staticmethod
    def _replace_agent_assignments(connection: sqlite3.Connection, definition: ReviewTypeDefinition) -> None:
        connection.execute(
            "DELETE FROM review_type_agent_definitions WHERE review_type_id = ? AND review_type_version = ?",
            (definition.review_type_id, definition.version),
        )
        for position, agent in enumerate(definition.agents):
            agent_pk = ReviewTypeRegistry._get_or_create_agent_pk(connection, agent)
            connection.execute(
                """
                INSERT INTO review_type_agent_definitions
                    (review_type_id, review_type_version, agent_definition_pk, position)
                VALUES (?, ?, ?, ?)
                """,
                (definition.review_type_id, definition.version, agent_pk, position),
            )

    # 复用相同 ID 和版本的定义，或插入新定义并返回主键。
    @staticmethod
    def _get_or_create_agent_pk(
        connection: sqlite3.Connection, definition: AuditAgentDefinition, *, enabled: bool = True
    ) -> int:
        existing = connection.execute(
            "SELECT agent_definition_pk, definition FROM agent_definitions WHERE agent_id = ? AND version = ?",
            (definition.agent_id, definition.version),
        ).fetchone()
        if existing:
            if AuditAgentDefinition.model_validate_json(existing["definition"]) != definition:
                raise ValueError(
                    f"Agent {definition.agent_id}@{definition.version} is immutable; register a new version"
                )
            return existing["agent_definition_pk"]
        cursor = connection.execute(
            """
            INSERT INTO agent_definitions (agent_id, version, enabled, definition)
            VALUES (?, ?, ?, ?)
            """,
            (definition.agent_id, definition.version, int(enabled), definition.model_dump_json()),
        )
        return int(cursor.lastrowid)

    # 连接保存审核类型和 Agent 定义的现有数据库。
    def _connect(self) -> sqlite3.Connection:
        connection = connect_existing_database(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
