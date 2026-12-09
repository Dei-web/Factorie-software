"""Corta a un agente que relee lo mismo sin avanzar y reintenta cuando se cae la conexión.

Caso real: un especialista pasó una hora «revisando» los mismos 148 archivos, 42 veces cada uno, sin
cambiar nada. Cada lectura tenía éxito, así que ni el anti-bucle de fallos ni el de texto lo veían.

1. Si ya leyó lo mismo ``MAX_SAME_READ`` veces sin cambiar nada entre medias, la lectura se bloquea
   con un aviso para que escriba, pruebe o entregue.
2. Si sigue así ``MAX_STUCK_TURNS`` turnos, se le detiene con un informe de los archivos que cambió.
   Al orquestador, que no puede escribir, un turno antes se le obliga a delegar.

Una acción nueva (escribir, editar, un comando distinto, delegar…) cuenta como avance y lo reinicia.
"""

import asyncio
import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any
from weakref import WeakKeyDictionary

import httpx
import openai
from strands.hooks import (
    AfterInvocationEvent,
    AfterModelCallEvent,
    AfterToolCallEvent,
    BeforeModelCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
)

from harness.policies.repetition import LoopGuardModel

logger = logging.getLogger(__name__)

MAX_SAME_READ = 3
MAX_STUCK_TURNS = 4
READ_TOOLS = {"read", "retrieve_context"}
# No cambian nada del proyecto: ni cuentan como lectura ni como avance.
NEUTRAL_TOOLS = {"todo_write"}

# Esperas antes de reintentar un corte de conexión o un proveedor saturado (unos 9 min en total). Los
# endpoints gratuitos de NVIDIA devuelven 503 «Overloaded» cuando su cola pasa de 15 s.
CONNECTION_DELAYS = (5, 15, 30, 60, 120, 120, 180)
_TRANSIENT_STATUS = {500, 502, 503, 504, 529}


def _key(tool_use: dict) -> tuple[str, str]:
    return (
        tool_use.get("name", ""),
        json.dumps(tool_use.get("input") or {}, sort_keys=True, ensure_ascii=False, default=str),
    )


@dataclass
class _State:
    reads: dict[tuple[str, str], int] = field(default_factory=dict)
    actions: set[int] = field(default_factory=set)
    changed: list[str] = field(default_factory=list)
    blocked: bool = False  # hubo lecturas bloqueadas desde la última llamada al modelo
    stuck_turns: int = 0
    connection_failures: int = 0

    def progress(self) -> None:
        self.reads.clear()
        self.blocked = False
        self.stuck_turns = 0


class ProgressGuard(HookProvider):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Los especialistas se crean y se descartan: la entrada desaparece con el agente.
        self._states: WeakKeyDictionary[Any, _State] = WeakKeyDictionary()

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)
        registry.add_callback(BeforeModelCallEvent, self._before_model)
        registry.add_callback(AfterModelCallEvent, self._after_model)
        registry.add_callback(AfterInvocationEvent, self._after_invocation)

    def _state(self, agent: Any) -> _State:
        return self._states.setdefault(agent, _State())

    # ------------------------------------------------------------------ lecturas repetidas
    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        if event.tool_use.get("name") not in READ_TOOLS:
            return
        with self._lock:
            state = self._state(event.agent)
            if state.reads.get(_key(event.tool_use), 0) < MAX_SAME_READ:
                return
            state.blocked = True
        event.cancel_tool = (
            f"Bloqueado: ya leíste esto {MAX_SAME_READ} veces y no has cambiado nada desde entonces. "
            "Deja de revisar: escribe o corrige lo que falte (si no tienes `write` ni `edit`, delégalo con "
            "`subagent`), ejecuta las pruebas, o termina ya con tu informe "
            "final (qué está hecho, qué falta y qué no pudiste verificar)."
        )

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        name = event.tool_use.get("name", "")
        failed = event.exception is not None or (event.result or {}).get("status") == "error"
        # Una lectura fallida también cuenta: buscar una y otra vez un archivo que no existe es atascarse.
        if event.cancel_message or name in NEUTRAL_TOOLS or (failed and name not in READ_TOOLS):
            return
        key = _key(event.tool_use)
        with self._lock:
            state = self._state(event.agent)
            if name in READ_TOOLS:
                state.reads[key] = state.reads.get(key, 0) + 1
                return
            # Repetir el mismo comando o reescribir el mismo contenido no es avanzar.
            if hash(key) in state.actions:
                return
            state.actions.add(hash(key))
            state.progress()
            path = (event.tool_use.get("input") or {}).get("path")
            if name in {"write", "edit"} and path and path not in state.changed:
                state.changed.append(path)

    def _before_model(self, event: BeforeModelCallEvent) -> None:
        with self._lock:
            state = self._state(event.agent)
            if not state.blocked:
                return
            state.blocked = False
            state.stuck_turns += 1
            if state.stuck_turns == MAX_STUCK_TURNS - 1 and isinstance(event.agent.model, LoopGuardModel):
                event.agent.model.force_delegation = True
            if state.stuck_turns < MAX_STUCK_TURNS:
                return
            files = "\n".join(f"- {path}" for path in state.changed[-60:]) or "- ninguno"
            state.progress()
        event.cancel = (
            "Detenido automáticamente: el agente releía los mismos archivos sin avanzar. El trabajo NO está "
            f"verificado.\n\nArchivos que cambió antes de atascarse:\n{files}\n\n"
            "Para seguir, pide solo lo que falte, en una tarea pequeña y concreta."
        )

    def _after_invocation(self, event: AfterInvocationEvent) -> None:
        # Petición nueva, cuenta nueva: el orquestador vive durante toda la conversación.
        if getattr(event.result, "stop_reason", None) == "interrupt":
            return
        with self._lock:
            self._states.pop(event.agent, None)

    # ------------------------------------------------------------------ conexión
    async def _after_model(self, event: AfterModelCallEvent) -> None:
        with self._lock:
            state = self._state(event.agent)
            if not _is_connection_error(event.exception):
                if event.exception is None:
                    state.connection_failures = 0
                return
            attempt = state.connection_failures
            if attempt >= len(CONNECTION_DELAYS):
                state.connection_failures = 0
                return
            state.connection_failures += 1
        logger.warning("conexión con el modelo caída | reintento=<%d>", attempt + 1)
        await asyncio.sleep(CONNECTION_DELAYS[attempt])
        event.retry = True


def _is_connection_error(error: BaseException | None) -> bool:
    if isinstance(error, openai.APIStatusError):
        return error.status_code in _TRANSIENT_STATUS
    return isinstance(error, (openai.APIConnectionError, httpx.TransportError))
