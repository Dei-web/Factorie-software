"""Corta al modelo cuando se queda repitiendo el mismo texto en una sola respuesta.

Sin esto, el modelo sigue hasta agotar ``max_tokens`` (minutos perdidos), la petición falla y el
texto repetido queda en el historial, donde invita a repetir el bucle. Aquí se detecta mientras
escribe, se descarta esa respuesta y se reintenta con un aviso.
"""

from contextlib import aclosing
from typing import Any

from strands.hooks import AfterModelCallEvent, HookProvider, HookRegistry
from strands.models.openai import OpenAIModel

MAX_RETRIES = 2
MIN_REPEATS = 4
MIN_CHARS = 2000
_PROBE = 200
_CHECK_EVERY = 500

_NUDGE = (
    "[Aviso automático del sistema] Tu intento anterior se descartó porque repetías el mismo texto en bucle. No vuelvas a anunciar "
    "el plan: llama ya a la herramienta que toque, de las que tienes. Si no tienes una para hacerlo tú, "
    "delégalo; si no puedes delegar, termina explicando qué falta."
)


# Algunos modelos (p. ej. Inkling) pueden pasar minutos razonando y cerrar el turno sin texto ni herramientas.
_EMPTY_NUDGE = (
    "[Aviso automático del sistema] Tu respuesta anterior llegó vacía: sin texto y sin llamar a ninguna "
    "herramienta, así que se descartó. Haz ya la tarea con tus herramientas (por ejemplo, escribe los archivos "
    "con `write`) y termina con tu informe. No razones más de lo necesario."
)
MAX_EMPTY_RETRIES = 2


class RepetitionLoopError(Exception):
    def __init__(self, attempt: int):
        super().__init__(
            f"El modelo se quedó repitiendo el mismo texto (intento {attempt} de {MAX_RETRIES + 1}). "
            "Si vuelve a pasar, envía un mensaje más concreto o cambia de modelo."
        )
        self.attempt = attempt


def loop_period(text: str) -> int | None:
    """Longitud del bloque que se repite al final del texto, o None si no hay bucle."""
    if len(text) < MIN_CHARS:
        return None
    previous = text.rfind(text[-_PROBE:], 0, len(text) - 1)
    if previous < 0:
        return None
    period = len(text) - _PROBE - previous
    span = max(MIN_REPEATS * period, MIN_CHARS)
    if span > len(text) or text[-span:-period] != text[-(span - period):]:
        return None
    return period


def collapse_loop(text: str) -> str:
    """Deja una sola copia del bloque repetido al final del texto."""
    period = loop_period(text)
    if period is None:
        return text
    start = len(text) - period
    while start > 0 and text[start - 1] == text[start - 1 + period]:
        start -= 1
    return text[: start + period]


def _clean_history(messages: list) -> list:
    """Copia del historial sin bucles antiguos (la sesión guardada no se toca)."""
    return [
        {**m, "content": [{**b, "text": collapse_loop(b["text"])} if "text" in b else b for b in m["content"]]}
        if m["role"] == "assistant"
        else m
        for m in messages
    ]


def _retry_history(messages: list, nudge: str = _NUDGE) -> list:
    """Historial para reintentar: sin los «ahora voy a…» que el modelo imita y con el aviso al final."""
    result = []
    for m in messages:
        if m["role"] == "assistant" and any("toolUse" in b for b in m["content"]):
            m = {**m, "content": [b for b in m["content"] if "text" not in b]}
        result.append(m)
    if result and result[-1]["role"] == "user":
        result[-1] = {**result[-1], "content": [*result[-1]["content"], {"text": nudge}]}
    else:
        result.append({"role": "user", "content": [{"text": nudge}]})
    return result


def _must_delegate(tool_specs: list | None) -> bool:
    """El orquestador del equipo: puede delegar, pero no escribir."""
    names = {spec["name"] for spec in tool_specs or []}
    return "subagent" in names and not names & {"write", "edit", "shell"}


class LoopGuardModel(OpenAIModel):
    _loops = 0
    _empty = 0  # respuestas vacías seguidas; la siguiente llamada lleva el aviso
    # Lo activa ProgressGuard: la próxima llamada del orquestador tiene que delegar.
    force_delegation = False

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs: Any):
        messages = _clean_history(messages)
        if self._loops:
            messages = _retry_history(messages)
        elif self._empty:
            messages = _retry_history(messages, _EMPTY_NUDGE)
        forced, self.force_delegation = self.force_delegation or self._loops == MAX_RETRIES, False
        if forced and _must_delegate(tool_specs):
            # El aviso no bastó, así que se le obliga a delegar.
            kwargs["tool_choice"] = {"tool": {"name": "subagent"}}
        text, checked = "", 0
        async with aclosing(super().stream(messages, tool_specs, system_prompt, **kwargs)) as chunks:
            async for chunk in chunks:
                if "contentBlockStart" in chunk:
                    text, checked = "", 0
                delta = chunk.get("contentBlockDelta", {}).get("delta", {})
                # Solo prosa y razonamiento: el contenido de un archivo sí puede ser repetitivo.
                text += delta.get("text") or (delta.get("reasoningContent") or {}).get("text") or ""
                if len(text) - checked >= _CHECK_EVERY:
                    checked = len(text)
                    if loop_period(text):
                        attempt = self._loops + 1
                        self._loops = attempt if attempt <= MAX_RETRIES else 0
                        raise RepetitionLoopError(attempt)
                yield chunk
        self._loops = 0


def is_empty(message: dict) -> bool:
    """Sin texto visible y sin llamadas a herramientas (el razonamiento no cuenta)."""
    return not any(
        "toolUse" in block or ("text" in block and block["text"].strip()) for block in message.get("content") or []
    )


class RetryOnLoop(HookProvider):
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterModelCallEvent, self._after_model)

    @staticmethod
    def _after_model(event: AfterModelCallEvent) -> None:
        if isinstance(event.exception, RepetitionLoopError) and event.exception.attempt <= MAX_RETRIES:
            event.retry = True
            return
        model = event.agent.model
        response = event.stop_response
        if not isinstance(model, LoopGuardModel) or response is None:
            return
        if response.stop_reason == "end_turn" and is_empty(response.message) and model._empty < MAX_EMPTY_RETRIES:
            model._empty += 1
            event.retry = True
        else:
            model._empty = 0
