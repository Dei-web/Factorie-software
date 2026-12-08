from datetime import datetime, timezone

from harness.memory.database import Database
from harness.memory.memories import ExecutionMemory


class MemoryRepository:
    def __init__(self, database: Database):
        self.database = database

    def save(self, execution: ExecutionMemory):
        execution.updated_at = datetime.now(timezone.utc)

        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO executions (execution_id, project_name, status, data, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (execution_id)
                DO UPDATE SET
                    status = excluded.status,
                    data = excluded.data,
                    updated_at = excluded.updated_at
                """,
                (
                    execution.execution_id,
                    execution.project_name,
                    "running",
                    execution.model_dump_json(),
                    execution.updated_at,
                ),
            )

    def get(self, execution_id: str):
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT data FROM executions WHERE execution_id = %s", (execution_id,)
            ).fetchone()

        return None if row is None else ExecutionMemory.model_validate(row["data"])

    def get_conversation(self, conversation_key: str) -> str | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT execution_id FROM conversations WHERE conversation_key = %s",
                (conversation_key,),
            ).fetchone()

        return None if row is None else row["execution_id"]

    def set_conversation(self, conversation_key: str, execution_id: str):
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO conversations (conversation_key, execution_id, updated_at)
                VALUES (%s, %s, %s)
                ON CONFLICT (conversation_key)
                DO UPDATE SET
                    execution_id = excluded.execution_id,
                    updated_at = excluded.updated_at
                """,
                (conversation_key, execution_id, datetime.now(timezone.utc)),
            )

    def delete_conversation(self, conversation_key: str):
        with self.database.connect() as connection:
            connection.execute(
                "DELETE FROM conversations WHERE conversation_key = %s",
                (conversation_key,),
            )

    def list_executions(self) -> list[dict]:
        """Todas las ejecuciones (más recientes primero) con la conversación que las usa, si alguna."""
        with self.database.connect() as connection:
            rows = connection.execute("""
                SELECT e.execution_id, e.project_name, e.data, e.updated_at,
                       c.conversation_key
                FROM executions e
                LEFT JOIN conversations c ON c.execution_id = e.execution_id
                ORDER BY e.updated_at DESC
            """).fetchall()

        return [
            {
                "execution_id": row["execution_id"],
                "project_name": row["project_name"],
                "workdir": ExecutionMemory.model_validate(row["data"]).workdir,
                "updated_at": row["updated_at"].isoformat(),
                "conversation_key": row["conversation_key"],
            }
            for row in rows
        ]
