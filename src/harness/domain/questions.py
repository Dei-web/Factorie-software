"""Detecta si una respuesta final le pregunta algo al usuario.

Los modelos deberían usar ``handoff_to_user``, que pausa la tarea, pero a veces escriben las
preguntas como texto y terminan. El panel lo trata igualmente como «espera tu respuesta».
"""

import re

_NOT_PROSE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|https?://\S+", re.DOTALL)
_QUESTION = re.compile(r"\?(?=[\s*_)\"'»”]|$)", re.MULTILINE)


def asks_user(text: str | None) -> bool:
    return bool(_QUESTION.search(_NOT_PROSE.sub(" ", text or "")))
