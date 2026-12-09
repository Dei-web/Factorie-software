"""Presupuesto de tokens por petición del usuario (suma de todos los agentes de la petición).

Antes de cada llamada al modelo se suman los tokens gastados desde que empezó la petición por el
orquestador y sus especialistas (y la entrada estimada de la llamada que viene). Si se pasa del
presupuesto, la llamada se cancela con un mensaje: el especialista termina, y el orquestador
termina en su siguiente turno, así que la petición se cierra con lo hecho hasta ese momento.
"""

import threading
from typing import Any

from strands.hooks import BeforeModelCallEvent, HookProvider, HookRegistry


def _total(agent: Any) -> int:
    try:
        return int(agent.event_loop_metrics.accumulated_usage.get("totalTokens", 0))
    except Exception:
        return 0


class TokenBudget(HookProvider):
    def __init__(self, budget: int, on_exceeded=None):
        self.budget = budget
        self.on_exceeded = on_exceeded
        self._lock = threading.Lock()
        # id(agent) -> (agente, tokens que ya tenía al empezar la petición)
        self._agents: dict[int, tuple[Any, int]] = {}
        self._exceeded = False

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self._before_model)

    def reset(self) -> None:
        """Nueva petición: lo gastado hasta ahora no cuenta."""
        with self._lock:
            self._agents = {key: (agent, _total(agent)) for key, (agent, _) in self._agents.items()}
            self._exceeded = False

    @property
    def exceeded(self) -> bool:
        return self._exceeded

    def spent(self) -> int:
        with self._lock:
            return sum(max(0, _total(agent) - base) for agent, base in self._agents.values())

    def _before_model(self, event: BeforeModelCallEvent) -> None:
        with self._lock:
            if id(event.agent) not in self._agents:
                self._agents[id(event.agent)] = (event.agent, _total(event.agent))
        if self.budget <= 0:
            return
        spent = self.spent()
        projected = spent + (event.projected_input_tokens or 0)
        if projected <= self.budget:
            return
        event.cancel = (
            f"Presupuesto de tokens agotado ({spent:,} gastados de {self.budget:,} por petición). "
            "Me detengo aquí; resume lo hecho y lo que falta."
        ).replace(",", ".")
        with self._lock:
            first = not self._exceeded
            self._exceeded = True
        if first and self.on_exceeded:
            self.on_exceeded(spent, self.budget)
