from typing import Any

from pydantic import BaseModel, Field


class TaskRequest(BaseModel):
    description: str
    source: str


class PendingInterrupt(BaseModel):
    """Algo que el agente necesita del usuario para seguir."""

    id: str
    # "question": handoff_to_user (respuesta libre) · "approval": aprobar/rechazar una acción
    kind: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class TaskResult(BaseModel):
    execution_id: str
    response: str
    interrupted: bool = False
    # Primer interrupt pendiente (compatibilidad con CLI/Telegram).
    interrupt_id: str | None = None
    interrupts: list[PendingInterrupt] = Field(default_factory=list)
    cancelled: bool = False
