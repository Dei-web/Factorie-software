"""Copia ``data/harness.db`` (SQLite, versiones anteriores) a PostgreSQL.

    uv run harness-migrate-sqlite [ruta.db]

Se puede repetir sin duplicar nada y no modifica el archivo SQLite.
"""

import json
import sqlite3
import sys
from pathlib import Path

from harness.config.settings import PROJECT_ROOT
from harness.memory.database import EVENTS_LOCK, Database, clean, database

_EVENT_COLUMNS = (
    "execution_id", "ts", "agent_id", "parent_agent_id", "agent_name",
    "kind", "status", "title", "ref", "data",
)


def _event_key(row) -> tuple:
    return (row["execution_id"], row["ts"], row["agent_id"], row["kind"], row["ref"], row["title"])


def migrate(source: Path, target: Database) -> dict[str, int]:
    """Devuelve cuántas filas se insertaron o actualizaron en cada tabla."""
    old = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    try:
        executions = old.execute("SELECT * FROM executions").fetchall()
        conversations = old.execute("SELECT * FROM conversations").fetchall()
        events = old.execute("SELECT * FROM flow_events ORDER BY id").fetchall()
    finally:
        old.close()

    counts = {"executions": 0, "conversations": 0, "flow_events": 0}
    with target.connect() as connection:
        for row in executions:
            counts["executions"] += connection.execute(
                """
                INSERT INTO executions (execution_id, project_name, status, data, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (execution_id) DO UPDATE SET
                    status = excluded.status, data = excluded.data, updated_at = excluded.updated_at
                WHERE executions.updated_at < excluded.updated_at
                """,
                (row["execution_id"], row["project_name"], row["status"], row["data"], row["updated_at"]),
            ).rowcount
        for row in conversations:
            counts["conversations"] += connection.execute(
                """
                INSERT INTO conversations (conversation_key, execution_id, updated_at)
                VALUES (%s, %s, %s)
                ON CONFLICT (conversation_key) DO UPDATE SET
                    execution_id = excluded.execution_id, updated_at = excluded.updated_at
                WHERE conversations.updated_at < excluded.updated_at
                """,
                (row["conversation_key"], row["execution_id"], row["updated_at"]),
            ).rowcount

        # Los id se reasignan (en el mismo orden) para no chocar con eventos ya creados en PostgreSQL.
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (EVENTS_LOCK,))
        existing = {
            _event_key(row)
            for row in connection.execute(
                "SELECT execution_id, ts, agent_id, kind, ref, title FROM flow_events"
            )
        }
        pending = []
        for row in events:
            event = {column: clean(row[column]) for column in _EVENT_COLUMNS}
            if _event_key(event) not in existing:
                event["data"] = json.dumps(clean(json.loads(row["data"] or "{}")), ensure_ascii=False)
                pending.append(tuple(event.values()))
        with connection.cursor() as cursor:
            cursor.executemany(
                f"INSERT INTO flow_events ({', '.join(_EVENT_COLUMNS)}) "
                f"VALUES ({', '.join(['%s'] * len(_EVENT_COLUMNS))})",
                pending,
            )
        counts["flow_events"] = len(pending)
    return counts


def main() -> None:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "data" / "harness.db"
    if not source.exists():
        sys.exit(f"No existe {source}: no hay nada que migrar.")
    counts = migrate(source, database)
    database.close()
    print("Migrado a PostgreSQL: " + ", ".join(f"{n} {table}" for table, n in counts.items()))


if __name__ == "__main__":
    main()
