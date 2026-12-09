"""Resultado de la verificación automática de un proyecto."""

import re
from dataclasses import asdict, dataclass, field
from typing import Literal

Status = Literal["ok", "fail", "skip"]
_ICON = {"ok": "✅", "fail": "❌", "skip": "⚪"}


def _headline(detail: str) -> str:
    """La línea más útil de una salida: el último error, o la última línea si no hay ninguno."""
    lines = [line.strip() for line in detail.splitlines() if line.strip()]
    errors = [line for line in lines if re.match(r"(E\s+)?[\w.]*(Error|Exception)\b|GET /\S* -> ", line)]
    return (errors or lines or [""])[-1][:200]


@dataclass
class Check:
    name: str
    status: Status  # "skip" = no se pudo comprobar: nunca equivale a «funciona»
    detail: str = ""
    command: str = ""


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, status: Status, detail: str = "", command: str = "") -> Check:
        check = Check(name, status, detail.strip(), command)
        self.checks.append(check)
        return check

    def of(self, status: Status) -> list[Check]:
        return [c for c in self.checks if c.status == status]

    @property
    def failed(self) -> bool:
        return bool(self.of("fail"))

    def to_dict(self) -> dict:
        return {"checks": [asdict(c) for c in self.checks]}

    def summary(self) -> str:
        """Para el usuario: una línea por comprobación."""
        lines = []
        for status in ("fail", "ok", "skip"):
            for check in self.of(status):
                detail = _headline(check.detail)
                lines.append(f"- {_ICON[status]} {check.name}" + (f" — {detail}" if detail else ""))
        return "\n".join(lines)

    def for_agent(self, limit: int = 12000) -> str:
        """Para el equipo: los fallos con su comando y su salida."""
        failures = self.of("fail")
        share = max(600, limit // max(1, len(failures)))
        parts = []
        for check in failures[:20]:
            command = f"\nComando: {check.command}" if check.command else ""
            parts.append(f"### ❌ {check.name}{command}\n{check.detail[-share:]}")
        if len(failures) > 20:
            parts.append(f"… y {len(failures) - 20} fallos más.")
        if self.of("ok"):
            parts.append("Correcto: " + "; ".join(c.name for c in self.of("ok")))
        if self.of("skip"):
            parts.append("Sin verificar: " + "; ".join(f"{c.name} ({c.detail[:120]})" for c in self.of("skip")))
        return "\n\n".join(parts)
