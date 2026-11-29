from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


class TaskMemory(BaseModel):
    task_id: str
    agent: str
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    result: str | None = None
    error: str | None = None
    dependencies: list[str] = Field(default_factory=list)


class ExecutionMemory(BaseModel):
    execution_id: str
    project_name: str
    workdir: str
    current_phase: str
    # Modo con el que trabaja esta conversación ("single" | "team"); en modo auto se decide
    # una vez, al empezar, y se mantiene en los mensajes siguientes.
    mode: str | None = None
    mode_reason: str | None = None
    # Puntuación de la tarea inicial (routing.score_task): decide también si usar `todo_write`.
    mode_score: int | None = None
    tasks: list[TaskMemory] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
