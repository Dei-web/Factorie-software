import pytest
from strands import Agent
from strands.models.openai import OpenAIModel

from harness.policies.repetition import (
    MAX_RETRIES, LoopGuardModel, RepetitionLoopError, RetryOnLoop, collapse_loop, loop_period,
)

BLOCK = "Voy a actualizar `SPEC.md`:\n\n" + "\n".join(f"{i}. Actualizar sección {i}" for i in range(30)) + "\n\n"


def test_detects_and_collapses_loops():
    text = "Intro: " + BLOCK * 20 + BLOCK[:50]
    assert loop_period(text) == len(BLOCK)
    assert collapse_loop(text) == "Intro: " + BLOCK


def test_normal_text_is_untouched():
    for text in ("", "corto", BLOCK * 2, "\n".join(f"| fila {i} | valor {i * 7} |" for i in range(400))):
        assert loop_period(text) is None
        assert collapse_loop(text) == text


def fake_stream(monkeypatch, replies, calls):
    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        calls.append({"messages": messages, "system": system_prompt, "sent": 0})
        text = replies[len(calls) - 1]
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"start": {}}}
        for i in range(0, len(text), 20):
            calls[-1]["sent"] = i
            yield {"contentBlockDelta": {"delta": {"text": text[i:i + 20]}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(OpenAIModel, "stream", stream)


def make_agent(messages=None):
    model = LoopGuardModel(client_args={"api_key": "x"}, model_id="x")
    return Agent(model=model, system_prompt="Base", messages=messages, hooks=[RetryOnLoop()], callback_handler=None)


def test_retries_with_a_notice_and_discards_the_loop(monkeypatch):
    calls = []
    fake_stream(monkeypatch, [BLOCK * 90, "Hecho."], calls)
    agent = make_agent()
    assert str(agent("sigue")).strip() == "Hecho."
    assert calls[0]["sent"] < len(BLOCK) * 10  # se corta mucho antes del final
    assert "Aviso" not in calls[0]["system"] and "Aviso" in calls[1]["system"]
    assert [m["role"] for m in agent.messages] == ["user", "assistant"]


def test_gives_up_after_the_retries(monkeypatch):
    calls = []
    fake_stream(monkeypatch, [BLOCK * 90] * 10, calls)
    with pytest.raises(RepetitionLoopError):
        make_agent()("sigue")
    assert len(calls) == MAX_RETRIES + 1


def test_old_loops_are_not_sent_again(monkeypatch):
    calls = []
    fake_stream(monkeypatch, ["Hecho."], calls)
    history = [{"role": "user", "content": [{"text": "a"}]}, {"role": "assistant", "content": [{"text": BLOCK * 90}]}]
    agent = make_agent(history)
    agent("sigue")
    assert calls[0]["messages"][1]["content"][0]["text"] == BLOCK
    assert agent.messages[1]["content"][0]["text"] == BLOCK * 90
