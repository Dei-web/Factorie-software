"""Persistencia de los eventos del flujo de agentes en SQLite.

Los eventos se guardan en la misma base de datos del harness (``data/harness.db``), así el
panel web puede seguir en vivo una ejecución lanzada desde la CLI, Telegram o la propia web,
aunque corran en procesos distintos.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class FlowEventStore:
    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS flow_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    execution_id TEXT NOT NULL,
                    ts REAL NOT NULL,
                    agent_id TEXT NOT NULL,
                    parent_agent_id TEXT,
                    agent_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'info',
                    title TEXT NOT NULL DEFAULT '',
                    ref TEXT,
                    data TEXT NOT NULL DEFAULT '{}'
                )
            """)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_flow_events_exec ON flow_events (execution_id, id)"
            )

    def add(
        self,
        execution_id: str,
        *,
        agent_id: str,
        agent_name: str,
        kind: str,
        status: str = "info",
        title: str = "",
        parent_agent_id: str | None = None,
        ref: str | None = None,
        data: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> int:
        payload = json.dumps(data or {}, ensure_ascii=False, default=str)
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO flow_events (
                    execution_id, ts, agent_id, parent_agent_id, agent_name,
                    kind, status, title, ref, data
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    ts if ts is not None else time.time(),
                    agent_id,
                    parent_agent_id,
                    agent_name,
                    kind,
                    status,
                    title,
                    ref,
                    payload,
                ),
            )
            return int(cursor.lastrowid)

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        event = dict(row)
        event["data"] = json.loads(event["data"] or "{}")
        return event

    def for_execution(self, execution_id: str, after_id: int = 0, limit: int = 5000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM flow_events
                WHERE execution_id = ? AND id > ?
                ORDER BY id LIMIT ?
                """,
                (execution_id, after_id, limit),
            ).fetchall()
        return [self._row(row) for row in rows]

    def since(self, after_id: int, limit: int = 1000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM flow_events WHERE id > ? ORDER BY id LIMIT ?",
                (after_id, limit),
            ).fetchall()
        return [self._row(row) for row in rows]

    def last_id(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COALESCE(MAX(id), 0) AS m FROM flow_events").fetchone()
        return int(row["m"])

    def summaries(self) -> dict[str, dict[str, Any]]:
        """Resumen por ejecución: nº de eventos, fallos, agentes, primer y último evento."""
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT execution_id,
                       COUNT(*) AS events,
                       SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
                       COUNT(DISTINCT agent_id) AS agents,
                       COUNT(DISTINCT CASE WHEN parent_agent_id IS NOT NULL THEN agent_id END) AS subagents,
                       SUM(CASE WHEN kind = 'tool_end' THEN 1 ELSE 0 END) AS tools,
                       SUM(CASE WHEN kind = 'run_start' AND parent_agent_id IS NULL THEN 1 ELSE 0 END) AS runs,
                       MIN(ts) AS first_ts,
                       MAX(ts) AS last_ts
                FROM flow_events
                GROUP BY execution_id
            """).fetchall()
            prompts = connection.execute("""
                SELECT f.execution_id, json_extract(f.data, '$.prompt') AS prompt
                FROM flow_events f
                JOIN (
                    SELECT execution_id, MIN(id) AS id FROM flow_events
                    WHERE kind = 'run_start' AND parent_agent_id IS NULL
                      AND COALESCE(json_extract(data, '$.prompt'), '') != ''
                    GROUP BY execution_id
                ) first ON first.id = f.id
            """).fetchall()
            last_kinds = connection.execute("""
                SELECT f.execution_id, f.kind, f.status
                FROM flow_events f
                JOIN (
                    SELECT execution_id, MAX(id) AS id FROM flow_events
                    WHERE kind IN ('run_start', 'run_end', 'handoff')
                    GROUP BY execution_id
                ) last ON last.id = f.id
            """).fetchall()

        result = {row["execution_id"]: dict(row) for row in rows}
        for row in prompts:
            prompt = row["prompt"] or ""
            # El primer mensaje lleva cabeceras (EXECUTION_ID, WORKDIR): interesa solo la tarea.
            if "TAREA:" in prompt:
                prompt = prompt.split("TAREA:", 1)[1]
            result.setdefault(row["execution_id"], {})["title"] = " ".join(prompt.split())[:160]
        for row in last_kinds:
            state = {
                "run_start": "running",
                "handoff": "waiting",
            }.get(row["kind"], "error" if row["status"] == "error" else "done")
            result.setdefault(row["execution_id"], {})["state"] = state
        return result
