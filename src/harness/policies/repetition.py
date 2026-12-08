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
    "\n\n# Aviso\nTu intento anterior se descartó porque repetías el mismo texto en bucle. No vuelvas a anunciar "
    "el plan: llama ya a la herramienta que toque, de las que tienes. Si no tienes una para hacerlo tú, "
    "delégalo; si no puedes delegar, termina explicando qué falta."
)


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


class LoopGuardModel(OpenAIModel):
    _loops = 0

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs: Any):
        if self._loops:
            system_prompt = (system_prompt or "") + _NUDGE
        text, checked = "", 0
        async with aclosing(super().stream(_clean_history(messages), tool_specs, system_prompt, **kwargs)) as chunks:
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


class RetryOnLoop(HookProvider):
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterModelCallEvent, self._after_model)

    @staticmethod
    def _after_model(event: AfterModelCallEvent) -> None:
        if isinstance(event.exception, RepetitionLoopError) and event.exception.attempt <= MAX_RETRIES:
            event.retry = True
