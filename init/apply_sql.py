"""Provision a DocGuard SQLite database from the operations-owned init directory."""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


SQL_DIRECTORY = Path(__file__).with_name("sql")


# 执行数据库初始化 SQL，并衔接旧数据库的配置迁移。
def provision_database(database_path: Path | str) -> list[str]:
    """Create or upgrade a database using the checked-in operations scripts."""

    path = Path(database_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    scripts = sorted(SQL_DIRECTORY.glob("*.sql"))
    if not scripts:
        raise RuntimeError(f"No SQL initialization scripts found in {SQL_DIRECTORY}")

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        for script in scripts:
            connection.executescript(script.read_text(encoding="utf-8"))
        _upgrade_legacy_embedded_agents(connection)
    return [script.name for script in scripts]


# 将旧审核类型内嵌的 Agent 定义迁移至独立版本表及绑定关系。
def _upgrade_legacy_embedded_agents(connection: sqlite3.Connection) -> None:
    """Move pre-agent-table JSON definitions during an operations-led upgrade."""

    rows = connection.execute(
        "SELECT review_type_id, version, definition FROM review_type_definitions"
    ).fetchall()
    for row in rows:
        try:
            definition = json.loads(row["definition"])
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Invalid JSON for review type {row['review_type_id']}@{row['version']}"
            ) from exc
        agents = definition.pop("agents", [])
        if not agents:
            continue
        if not isinstance(agents, list):
            raise RuntimeError(
                f"Invalid agents list for review type {row['review_type_id']}@{row['version']}"
            )
        assigned = connection.execute(
            """
            SELECT 1 FROM review_type_agent_definitions
            WHERE review_type_id = ? AND review_type_version = ?
            """,
            (row["review_type_id"], row["version"]),
        ).fetchone()
        if not assigned:
            _replace_agent_assignments(connection, row["review_type_id"], row["version"], agents)
        connection.execute(
            """
            UPDATE review_type_definitions SET definition = ?
            WHERE review_type_id = ? AND version = ?
            """,
            (
                json.dumps(definition, ensure_ascii=False, separators=(",", ":")),
                row["review_type_id"],
                row["version"],
            ),
        )


# 重建审核类型与独立 Agent 定义之间的分配关系。
def _replace_agent_assignments(
    connection: sqlite3.Connection, review_type_id: str, review_type_version: str, agents: list[object]
) -> None:
    for position, agent in enumerate(agents):
        if not isinstance(agent, dict):
            raise RuntimeError(f"Agent #{position} for {review_type_id}@{review_type_version} is not an object")
        try:
            agent_id = agent["agent_id"]
            version = agent["version"]
        except KeyError as exc:
            raise RuntimeError(
                f"Agent #{position} for {review_type_id}@{review_type_version} is missing {exc.args[0]}"
            ) from exc
        definition = json.dumps(agent, ensure_ascii=False, separators=(",", ":"))
        existing = connection.execute(
            "SELECT agent_definition_pk, definition FROM agent_definitions WHERE agent_id = ? AND version = ?",
            (agent_id, version),
        ).fetchone()
        if existing is not None:
            if json.loads(existing["definition"]) != agent:
                raise RuntimeError(f"Agent {agent_id}@{version} conflicts with the stored definition")
            agent_definition_pk = existing["agent_definition_pk"]
        else:
            cursor = connection.execute(
                """
                INSERT INTO agent_definitions (agent_id, version, enabled, definition)
                VALUES (?, ?, 1, ?)
                """,
                (agent_id, version, definition),
            )
            agent_definition_pk = cursor.lastrowid
        connection.execute(
            """
            INSERT INTO review_type_agent_definitions
                (review_type_id, review_type_version, agent_definition_pk, position)
            VALUES (?, ?, ?, ?)
            """,
            (review_type_id, review_type_version, agent_definition_pk, position),
        )


# 解析数据库初始化命令行参数并启动初始化。
def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a DocGuard SQLite database")
    parser.add_argument("--database-path", type=Path, required=True)
    arguments = parser.parse_args()
    scripts = provision_database(arguments.database_path)
    print(f"Provisioned {arguments.database_path.resolve()} using: {', '.join(scripts)}")


if __name__ == "__main__":
    main()
