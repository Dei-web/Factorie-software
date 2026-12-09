"""Persistencia de los eventos del flujo de agentes en PostgreSQL.

Los eventos se guardan en la misma base de datos del harness, así el
panel web puede seguir en vivo una ejecución lanzada desde la CLI, Telegram o la propia web,
aunque corran en procesos distintos.
"""

import json
import time
from typing import Any

from harness.memory.database import EVENTS_LOCK, Database, clean


class FlowEventStore:
    def __init__(self, database: Database):
        self.database = database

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
        payload = json.dumps(clean(data or {}), ensure_ascii=False)
        with self.database.connect() as connection:
            # Los id deben hacerse visibles en orden: el panel pide «los posteriores al último que
            # vi» y, con dos procesos escribiendo a la vez, se saltaría el que confirme más tarde.
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (EVENTS_LOCK,))
            row = connection.execute(
                """
                INSERT INTO flow_events (
                    execution_id, ts, agent_id, parent_agent_id, agent_name,
                    kind, status, title, ref, data
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    execution_id,
                    ts if ts is not None else time.time(),
                    agent_id,
                    parent_agent_id,
                    agent_name,
                    kind,
                    status,
                    clean(title),
                    clean(ref),
                    payload,
                ),
            ).fetchone()
            return int(row["id"])

    def for_execution(self, execution_id: str, after_id: int = 0, limit: int = 5000) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM flow_events
                WHERE execution_id = %s AND id > %s
                ORDER BY id LIMIT %s
                """,
                (execution_id, after_id, limit),
            ).fetchall()
        return rows

    def since(self, after_id: int, limit: int = 1000) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM flow_events WHERE id > %s ORDER BY id LIMIT %s",
                (after_id, limit),
            ).fetchall()
        return rows

    def last_of_kind(self, execution_id: str, kind: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM flow_events WHERE execution_id = %s AND kind = %s ORDER BY id DESC LIMIT 1",
                (execution_id, kind),
            ).fetchone()

    def last_id(self) -> int:
        with self.database.connect() as connection:
            row = connection.execute("SELECT COALESCE(MAX(id), 0) AS m FROM flow_events").fetchone()
        return int(row["m"])

    def summaries(self) -> dict[str, dict[str, Any]]:
        """Resumen por ejecución: nº de eventos, fallos, agentes, primer y último evento."""
        with self.database.connect() as connection:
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
                SELECT f.execution_id, f.data ->> 'prompt' AS prompt
                FROM flow_events f
                JOIN (
                    SELECT execution_id, MIN(id) AS id FROM flow_events
                    WHERE kind = 'run_start' AND parent_agent_id IS NULL
                      AND COALESCE(data ->> 'prompt', '') != ''
                    GROUP BY execution_id
                ) first ON first.id = f.id
            """).fetchall()
            last_kinds = connection.execute("""
                SELECT f.execution_id, f.kind, f.status, f.data ->> 'response' AS response
                FROM flow_events f
                JOIN (
                    SELECT execution_id, MAX(id) AS id FROM flow_events
                    WHERE kind IN ('run_start', 'run_end', 'handoff', 'verification')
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
            }.get(row["kind"], {"error": "error", "running": "running"}.get(row["status"], "done"))
            summary = result.setdefault(row["execution_id"], {})
            summary["state"] = state
            summary["response"] = row["response"] if row["kind"] in {"run_end", "verification"} else None
        return result
