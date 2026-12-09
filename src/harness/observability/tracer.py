"""Hook de Strands que registra cómo interactúan los agentes de una ejecución.

Se engancha al orquestador y, como ``strands-harness`` reenvía los ``hooks`` a los subagentes
que crea la tool ``subagent``, también a cada hijo. Así cada evento queda atribuido al agente
que lo produjo y cada hijo enlazado con la llamada ``subagent`` que lo lanzó.

Tipos de evento (``kind``):
  run_start / run_end      una petición del usuario al orquestador (inicio y fin)
  handoff                  el orquestador pide información al usuario
  agent_start / agent_end  un subagente empieza / termina su tarea
  model                    una llamada al modelo (duración, motivo de parada, error)
  thought                  texto que escribe un agente entre llamadas a tools
  tool_start / tool_end    una tool (entrada, salida, duración, error)
  exception                excepción no controlada que rompió la petición
  routing                  modo elegido para la conversación (agente único / equipo) y por qué
  budget                   se agotó el presupuesto de tokens de la petición
  verification             el harness comprobó el proyecto (instalar, probar, arrancar)
"""

import threading
import time
from typing import Any
from uuid import uuid4

from strands.hooks import (
    AfterInvocationEvent,
    AfterModelCallEvent,
    AfterToolCallEvent,
    BeforeInvocationEvent,
    BeforeModelCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
    MessageAddedEvent,
)

from harness.observability.store import FlowEventStore

ROOT_AGENT_ID = "orquestador"
SUBAGENT_TOOL = "subagent"
MAX_TEXT = 6000


def _truncate(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"… [+{len(value) - limit} caracteres]"
    if isinstance(value, dict):
        return {k: _truncate(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_truncate(v, limit) for v in value[:200]]
    return value


def _content_text(content: list[dict[str, Any]] | None) -> str:
    parts = []
    for block in content or []:
        if "text" in block:
            parts.append(block["text"])
        elif "json" in block:
            parts.append(str(block["json"]))
        elif "image" in block:
            parts.append("[imagen]")
    return "\n".join(parts)


def _messages_text(messages: Any) -> str:
    if isinstance(messages, str):
        return messages
    texts = []
    for message in messages or []:
        if isinstance(message, dict):
            texts.append(_content_text(message.get("content")))
    return "\n".join(t for t in texts if t)


def _decode_shell_output(text: str) -> tuple[str, int | None] | None:
    """La tool `shell` responde con JSON {output, error, exit_code}; se pasa a texto legible."""
    import json

    first = text.lstrip()
    if not first.startswith("{"):
        return None
    try:
        payload = json.loads(first.split("\n\n[hook ", 1)[0])
    except ValueError:
        return None
    if not isinstance(payload, dict) or "exit_code" not in payload:
        return None
    body = str(payload.get("output") or "")
    if payload.get("error"):
        body += ("\n" if body else "") + str(payload["error"])
    rest = text[len(text.split("\n\n[hook ", 1)[0]):]  # notas de hooks, si las hay
    try:
        code = int(payload["exit_code"])
    except (TypeError, ValueError):
        code = None
    return body + rest, code


def _usage(agent: Any) -> dict[str, int]:
    try:
        usage = agent.event_loop_metrics.accumulated_usage
        return {
            "input": int(usage.get("inputTokens", 0)),
            "output": int(usage.get("outputTokens", 0)),
            "total": int(usage.get("totalTokens", 0)),
        }
    except Exception:
        return {"input": 0, "output": 0, "total": 0}


def _usage_delta(after: dict[str, int], before: dict[str, int]) -> dict[str, int]:
    return {k: max(0, after.get(k, 0) - before.get(k, 0)) for k in ("input", "output", "total")}


class _AgentInfo:
    __slots__ = ("agent_id", "name", "parent_id", "call_id", "started", "usage_start", "model_started")

    def __init__(self, agent_id: str, name: str, parent_id: str | None, call_id: str | None):
        self.agent_id = agent_id
        self.name = name
        self.parent_id = parent_id
        self.call_id = call_id
        self.started = 0.0
        self.usage_start: dict[str, int] = {}
        self.model_started = 0.0


class FlowTracer(HookProvider):
    def __init__(self, execution_id: str, store: FlowEventStore):
        self.execution_id = execution_id
        self.store = store
        self._lock = threading.RLock()
        # id(agent) -> _AgentInfo
        self._agents: dict[int, _AgentInfo] = {}
        # Llamadas a `subagent` en curso aún sin hijo asignado: [(call_id, parent_id, task, rol)]
        self._pending_calls: list[tuple[str, str, str, str | None]] = []
        self._role_count: dict[str, int] = {}
        self._tool_started: dict[str, float] = {}
        self._child_count = 0

    # ------------------------------------------------------------------ registro
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._before_invocation)
        registry.add_callback(AfterInvocationEvent, self._after_invocation)
        registry.add_callback(BeforeModelCallEvent, self._before_model)
        registry.add_callback(AfterModelCallEvent, self._after_model)
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)
        registry.add_callback(MessageAddedEvent, self._message_added)

    def _emit(self, info: _AgentInfo, kind: str, **fields: Any) -> None:
        try:
            self.store.add(
                self.execution_id,
                agent_id=info.agent_id,
                agent_name=info.name,
                parent_agent_id=info.parent_id,
                kind=kind,
                **fields,
            )
        except Exception:
            # La observabilidad nunca debe tumbar al agente.
            pass

    def _info(self, agent: Any) -> _AgentInfo | None:
        return self._agents.get(id(agent))

    def _child_name(self, role: str | None) -> str:
        """Nombre visible del hijo: el rol del especialista (Coding, Coding #2…) o «Subagente N»."""
        from harness.prompts.team import SPECIALIST_LABELS

        self._child_count += 1
        if not role:
            return f"Subagente {self._child_count}"
        count = self._role_count.get(role, 0) + 1
        self._role_count[role] = count
        label = SPECIALIST_LABELS.get(role, role)
        return label if count == 1 else f"{label} #{count}"

    def _resolve_agent(self, agent: Any, prompt_text: str) -> _AgentInfo:
        """Identifica al agente: el orquestador, o un hijo de una llamada `subagent` pendiente."""
        with self._lock:
            info = self._agents.get(id(agent))
            if info is not None:
                return info

            if not self._pending_calls:
                info = _AgentInfo(ROOT_AGENT_ID, "Orquestador", None, None)
            else:
                match = next(
                    (call for call in self._pending_calls if call[2] and call[2][:200] in prompt_text),
                    self._pending_calls[0],
                )
                self._pending_calls.remove(match)
                call_id, parent_id, _task, role = match
                info = _AgentInfo(f"sub-{uuid4().hex[:6]}", self._child_name(role), parent_id, call_id)
            self._agents[id(agent)] = info
            return info

    # ---------------------------------------------------------------- invocación
    def _before_invocation(self, event: BeforeInvocationEvent) -> None:
        prompt_text = _messages_text(event.messages)
        info = self._resolve_agent(event.agent, prompt_text)
        info.started = time.time()
        info.usage_start = _usage(event.agent)

        interrupt_state = getattr(event.agent, "_interrupt_state", None)
        is_resume = bool(getattr(interrupt_state, "activated", False)) or isinstance(event.messages, list) and any(
            isinstance(block, dict) and "interruptResponse" in block
            for message in event.messages
            for block in (message.get("content", []) if isinstance(message, dict) else [])
        )

        if info.parent_id is None:
            self._emit(
                info,
                "run_start",
                status="running",
                title=(
                    "Respuesta del usuario" if is_resume
                    else "Nueva petición" if prompt_text.strip()
                    else "Continuación automática"
                ),
                data={"prompt": _truncate(prompt_text), "resume": is_resume},
            )
        else:
            self._emit(
                info,
                "agent_start",
                status="running",
                title=f"{info.name} continúa" if is_resume else f"{info.name} recibe la tarea",
                ref=info.call_id,
                data={"task": _truncate(prompt_text)},
            )

    def _after_invocation(self, event: AfterInvocationEvent) -> None:
        info = self._info(event.agent)
        if info is None:
            return
        result = event.result
        duration = time.time() - info.started if info.started else None
        usage = _usage_delta(_usage(event.agent), info.usage_start)
        stop_reason = getattr(result, "stop_reason", None)
        text = ""
        if result is not None:
            try:
                text = str(result)
            except Exception:
                text = ""

        data = {
            "stop_reason": stop_reason,
            "duration": duration,
            "usage": usage,
            "response": _truncate(text),
        }

        if info.parent_id is None and stop_reason == "interrupt":
            interrupts = getattr(result, "interrupts", None) or []
            data["interrupts"] = [
                {
                    "id": i.id,
                    "name": i.name,
                    "reason": _truncate(i.reason if isinstance(i.reason, dict) else str(i.reason)),
                }
                for i in interrupts
            ]
            approvals = [i for i in interrupts if isinstance(i.reason, dict) and i.reason.get("type") == "approval"]
            if approvals:
                first = approvals[0].reason
                reason = f"{first.get('message', 'Aprobación')}: {first.get('command') or first.get('tool', '')}"
                title = "Espera aprobación del usuario"
            else:
                reason = next((str(i.reason) for i in interrupts), "")
                title = "Espera respuesta del usuario"
            self._emit(info, "handoff", status="waiting", title=title,
                       data={**data, "reason": _truncate(reason)})
            return

        if info.parent_id is None and stop_reason == "cancelled":
            self._emit(info, "run_end", status="info", title="Detenida por el usuario", data=data)
            return

        if info.parent_id is not None and stop_reason == "interrupt":
            self._emit(info, "agent_end", status="waiting", title=f"{info.name} espera al usuario",
                       ref=info.call_id, data=data)
            return

        failed = result is None or stop_reason in {"max_tokens", "guardrail_intervened"}
        status = "error" if failed else "ok"
        if info.parent_id is None:
            title = "Petición terminada" if not failed else "La petición terminó con fallo"
            self._emit(info, "run_end", status=status, title=title, data=data)
        else:
            title = f"{info.name} entrega su resultado" if not failed else f"{info.name} falló"
            self._emit(info, "agent_end", status=status, title=title, ref=info.call_id, data=data)

    # --------------------------------------------------------------------- modelo
    def _before_model(self, event: BeforeModelCallEvent) -> None:
        info = self._info(event.agent)
        if info is not None:
            info.model_started = time.time()

    def _after_model(self, event: AfterModelCallEvent) -> None:
        info = self._info(event.agent)
        if info is None:
            return
        duration = time.time() - info.model_started if info.model_started else None
        if event.exception is not None:
            self._emit(
                info,
                "model",
                status="error",
                title=f"Error del modelo: {type(event.exception).__name__}",
                data={"duration": duration, "error": _truncate(str(event.exception))},
            )
            return
        stop_reason = event.stop_response.stop_reason if event.stop_response else None
        self._emit(
            info,
            "model",
            status="error" if stop_reason == "max_tokens" else "ok",
            title="Llamada al modelo",
            data={"duration": duration, "stop_reason": stop_reason},
        )

    def _message_added(self, event: MessageAddedEvent) -> None:
        info = self._info(event.agent)
        message = event.message or {}
        if info is None or message.get("role") != "assistant":
            return
        text = "\n".join(b["text"] for b in message.get("content", []) if "text" in b).strip()
        if text:
            self._emit(info, "thought", title="Mensaje del agente", data={"text": _truncate(text)})

    # ---------------------------------------------------------------------- tools
    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        info = self._info(event.agent)
        if info is None:
            return
        tool_use = event.tool_use
        call_id = tool_use.get("toolUseId", "")
        name = tool_use.get("name", "?")
        tool_input = tool_use.get("input") or {}
        self._tool_started[call_id] = time.time()

        if name == SUBAGENT_TOOL:
            task = tool_input.get("task", "") if isinstance(tool_input, dict) else ""
            role = tool_input.get("agent_type") if isinstance(tool_input, dict) else None
            with self._lock:
                self._pending_calls.append((call_id, info.agent_id, task, role))

        self._emit(
            info,
            "tool_start",
            status="running",
            title=name,
            ref=call_id,
            data={"tool": name, "input": _truncate(tool_input), "missing": event.selected_tool is None},
        )

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        info = self._info(event.agent)
        if info is None:
            return
        tool_use = event.tool_use
        call_id = tool_use.get("toolUseId", "")
        name = tool_use.get("name", "?")
        started = self._tool_started.pop(call_id, None)
        duration = event.duration if event.duration is not None else (
            time.time() - started if started else None
        )
        result = event.result or {}
        output = _content_text(result.get("content"))
        exit_code = None
        shell_output = _decode_shell_output(output)
        if shell_output is not None:
            output, exit_code = shell_output

        if name == SUBAGENT_TOOL:
            with self._lock:
                self._pending_calls = [c for c in self._pending_calls if c[0] != call_id]

        # `shell` devuelve "success" aunque el comando falle: el código de salida manda.
        failed = (
            result.get("status") == "error"
            or event.exception is not None
            or (exit_code is not None and exit_code != 0)
        )
        error = None
        if event.exception is not None:
            error = f"{type(event.exception).__name__}: {event.exception}"
        elif failed:
            error = output
        if event.cancel_message:
            error = event.cancel_message

        self._emit(
            info,
            "tool_end",
            status="error" if failed else "ok",
            title=name,
            ref=call_id,
            data={
                "tool": name,
                "duration": duration,
                "output": _truncate(output),
                "error": _truncate(error) if error else None,
                "cancelled": bool(event.cancel_message),
                "exit_code": exit_code,
            },
        )

    # ------------------------------------------------------------- desde el servicio
    def record_routing(self, mode: str, configured: str, reason: str, data: dict | None = None) -> None:
        label = "equipo de especialistas" if mode == "team" else "agente único"
        how = "automático" if configured == "auto" else "fijado en la configuración"
        info = _AgentInfo(ROOT_AGENT_ID, "Orquestador", None, None)
        self._emit(
            info,
            "routing",
            title=f"Modo: {label} ({how})",
            data={"mode": mode, "configured": configured, "reason": reason, **(data or {})},
        )

    def record_budget(self, spent: int, budget: int) -> None:
        info = _AgentInfo(ROOT_AGENT_ID, "Orquestador", None, None)
        self._emit(
            info,
            "budget",
            status="error",
            title="Presupuesto de tokens agotado",
            data={"spent": spent, "budget": budget},
        )

    def record_verification(self, status: str, title: str, data: dict) -> None:
        info = _AgentInfo(ROOT_AGENT_ID, "Orquestador", None, None)
        # Sin recortar la respuesta: es la que muestra el panel.
        checks = [{**c, "detail": c["detail"][-MAX_TEXT:]} for c in data.get("checks", [])]
        self._emit(info, "verification", status=status, title=title, data={**data, "checks": checks})

    def last_verification(self) -> dict[str, Any] | None:
        try:
            return self.store.last_of_kind(self.execution_id, "verification")
        except Exception:
            return None

    def record_failure(self, error: BaseException) -> None:
        """Error que rompió la petición completa (excepción no controlada)."""
        info = _AgentInfo(ROOT_AGENT_ID, "Orquestador", None, None)
        self._emit(
            info,
            "exception",
            status="error",
            title=f"Excepción: {type(error).__name__}",
            data={"error": _truncate(str(error))},
        )
