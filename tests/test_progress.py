import asyncio
import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from strands import Agent, tool
from strands.models.openai import OpenAIModel

from harness.policies import progress
from harness.policies.progress import MAX_SAME_READ, MAX_STUCK_TURNS, ProgressGuard
from harness.policies.repetition import LoopGuardModel


def run(monkeypatch, plan, with_write=True):
    """Agente real con un modelo de mentira. ``plan(n)`` -> (tool, entrada), texto final o excepción."""
    calls, executed = [], []

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        calls.append(kwargs.get("tool_choice"))
        assert len(calls) < 60, "el agente no se detuvo"
        step = plan(len(calls))
        if isinstance(step, Exception):
            raise step
        if calls[-1]:
            step = ("subagent", {"task": "x"})
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(step, str):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": step}}}
            stop = "end_turn"
        else:
            name, data = step
            yield {"contentBlockStart": {"start": {"toolUse": {"name": name, "toolUseId": f"t{len(calls)}"}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(data)}}}}
            stop = "tool_use"
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": stop}}

    monkeypatch.setattr(OpenAIModel, "stream", stream)

    @tool
    def read(path: str) -> str:
        """Lee."""
        executed.append(("read", path))
        if "falta" in path:
            raise FileNotFoundError(path)
        return "contenido"

    @tool
    def write(path: str, content: str) -> str:
        """Escribe."""
        executed.append(("write", path))
        return "ok"

    @tool
    def subagent(task: str) -> str:
        """Delega."""
        executed.append(("subagent", task))
        return "hecho"

    agent = Agent(
        model=LoopGuardModel(client_args={"api_key": "x"}, model_id="x"),
        tools=[read, write] if with_write else [read, subagent],
        hooks=[ProgressGuard()],
        callback_handler=None,
    )
    return agent, calls, executed


def test_stops_an_agent_that_only_rereads(monkeypatch):
    def plan(n):
        return ("write", {"path": "/p/a.py", "content": "1"}) if n == 1 else ("read", {"path": f"/p/{n % 2}"})

    agent, calls, executed = run(monkeypatch, plan)
    text = str(agent("revisa"))
    assert "Detenido automáticamente" in text and "/p/a.py" in text
    assert executed.count(("read", "/p/0")) == MAX_SAME_READ
    assert len(calls) == 1 + 2 * MAX_SAME_READ + MAX_STUCK_TURNS


def test_searching_for_a_missing_file_also_counts(monkeypatch):
    agent, _, executed = run(monkeypatch, lambda n: ("read", {"path": "/p/falta"}))
    assert "Detenido automáticamente" in str(agent("busca"))
    assert len(executed) == MAX_SAME_READ


def test_new_request_starts_from_zero(monkeypatch):
    agent, calls, executed = run(monkeypatch, lambda n: "fin" if n % 3 == 0 else ("read", {"path": "/p/a"}))
    for _ in range(5):
        assert str(agent("otra")).strip() == "fin"
    assert len(executed) == 10


def test_progress_allows_reading_again(monkeypatch):
    def plan(n):
        if n > 40:
            return "fin"
        return ("write", {"path": "/p/a", "content": str(n)}) if n % 3 == 0 else ("read", {"path": "/p/a"})

    agent, calls, executed = run(monkeypatch, plan)
    assert str(agent("trabaja")).strip() == "fin"
    assert len(executed) == 40


def test_rewriting_the_same_content_is_not_progress(monkeypatch):
    def plan(n):
        return ("write", {"path": "/p/a", "content": "igual"}) if n % 2 else ("read", {"path": "/p/a"})

    agent, _, _ = run(monkeypatch, plan)
    assert "Detenido automáticamente" in str(agent("trabaja"))


def test_stuck_orchestrator_is_forced_to_delegate(monkeypatch):
    done = []

    def plan(n):
        return "fin" if ("subagent", "x") in done else ("read", {"path": "/p/a"})

    agent, calls, done = run(monkeypatch, plan, with_write=False)
    assert str(agent("edita")).strip() == "fin"
    assert [c for c in calls if c] == [{"tool": {"name": "subagent"}}]


def _status(code):
    request = httpx.Request("POST", "http://x")
    return openai.APIStatusError("Overloaded", response=httpx.Response(code, request=request), body=None)


@pytest.mark.parametrize("error", [
    openai.APIConnectionError(request=httpx.Request("POST", "http://x")),
    httpx.RemoteProtocolError("cortada"),
    _status(503),
])
def test_connection_errors_are_retried(monkeypatch, error):
    monkeypatch.setattr(progress, "CONNECTION_DELAYS", (0, 0, 0))  # 3 reintentos
    agent, calls, _ = run(monkeypatch, lambda n: error if n < 4 else "fin")
    assert str(agent("hola")).strip() == "fin"
    agent, calls, _ = run(monkeypatch, lambda n: error)
    with pytest.raises(type(error)):
        agent("hola")
    assert len(calls) == 4


@pytest.mark.parametrize("error", [ValueError("x"), _status(400), _status(401)])
def test_other_errors_are_not_retried(error):
    event = SimpleNamespace(agent=Agent(model=LoopGuardModel(client_args={"api_key": "x"}, model_id="x")),
                            exception=error, retry=False)
    asyncio.run(ProgressGuard()._after_model(event))
    assert event.retry is False
