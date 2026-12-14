"""#336: a llama-server that refuses a request longer than its window (HTTP 400, "request (8203 tokens) exceeds the
available context size (8192 tokens)") is a window signal: trim and retry, and if it still doesn't fit, say so in
plain words instead of "Request rejected. Check the selected model…"."""
from __future__ import annotations

import threading
from typing import Any

from agent.lean import window
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import Endpoint, ModelTurn, ProviderError
from agent.lean.toolbox import Toolbox

REFUSAL = ('{"error":{"code":400,"message":"request (8203 tokens) exceeds the available context size (8192 tokens), '
           'try increasing it","type":"exceed_context_size_error","n_prompt_tokens":8203,"n_ctx":8192}}')


class Refusing:
    """Refuses the first `refusals` calls the way llama-server does, then answers."""

    # A local llama-server endpoint. The address is a documentation one (TEST-NET-1), not loopback, so the window
    # module never asks a server for its size: only the refusal tells it.
    endpoint = Endpoint("http://192.0.2.10:8099/v1", "", "small-model", "localai", True)

    def __init__(self, refusals: int) -> None:
        self.refusals = refusals
        self.calls = 0
        self.sizes: list[int] = []

    def stream_turn(self, messages, **kwargs):
        self.calls += 1
        self.sizes.append(sum(len(str(m.get("content") or "")) for m in messages))
        if self.calls <= self.refusals:
            raise ProviderError(400, REFUSAL, provider="localai")
        if kwargs.get("on_content"):
            kwargs["on_content"]("Done.")
        return ModelTurn(content="Done.")


def _turn(client, events: list[dict[str, Any]]) -> LeanTurn:
    history = [{"role": "user", "content": "earlier " * 1500}, {"role": "assistant", "content": "ok " * 3000}] * 4  # ~12K tokens
    return LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="system",  # type: ignore[arg-type]
                    history=history, toolbox=Toolbox(toolsets=["none"], session_id="w"), session_id="w",
                    request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False)


def test_the_refusal_is_read_as_a_window_overflow():
    exc = ProviderError(400, REFUSAL, provider="localai")
    assert exc.context_overflow
    assert exc.window == 8192
    assert "Request rejected" not in str(exc)


def test_one_refusal_is_trimmed_and_retried():
    window.reset()
    client = Refusing(refusals=1)
    result = _turn(client, []).run("Summarise.")
    assert result.success and result.text == "Done."
    assert client.calls == 2
    assert client.sizes[1] < client.sizes[0]  # trimmed, not the same request sent again


def test_a_request_that_never_fits_ends_with_a_plain_message():
    window.reset()
    client = Refusing(refusals=99)
    result = _turn(client, []).run("Summarise.")
    assert not result.success
    assert "Request rejected" not in (result.error or "")
    assert "8,192" in result.error and "16K" in result.error
    assert client.calls == 3  # the first try and two trimmed retries
    # What the user reads: the chat reply and an agent's error line (PR #346 review: _friendly_error replaced it with
    # "Start a new chat", which drops the window size and the advice).
    assert "8,192" in result.text and "16K" in result.text and "Start a new chat" not in result.text
    from agent.lean.runtime import _plain_error
    assert "8,192" in _plain_error(result.error) and "16K window" in _plain_error(result.error)


class _NarratesThenRefused(Refusing):
    """Writes a line and calls a tool in its first step, then every later request is refused."""

    def stream_turn(self, messages, **kwargs):
        self.calls += 1
        if self.calls == 1:
            if kwargs.get("on_content"):
                kwargs["on_content"]("Let me look at the files first.")
            from agent.lean.provider import ToolCall
            return ModelTurn(content="Let me look at the files first.",
                             tool_calls=[ToolCall("c1", "no_such_tool", "{}")], finish_reason="tool_calls")
        raise ProviderError(400, REFUSAL, provider="localai")


def test_the_window_message_follows_text_an_earlier_step_wrote():
    """PR #346 review r2: with text from an earlier step, that text stood as the whole answer and the window
    message reached only the error field, which the web chat doesn't show."""
    events: list[dict[str, Any]] = []
    result = _turn(_NarratesThenRefused(refusals=99), events).run("Build it.")
    assert not result.success
    assert result.text.startswith("Let me look at the files first.")
    assert "8,192" in result.text and "16K window" in result.text


def test_a_cloud_model_gets_no_local_server_advice():
    client = Refusing(refusals=99)
    client.endpoint = Endpoint("https://api.example.com/v1", "", "big-model", "openai", False)
    result = _turn(client, []).run("Do it.")
    assert "too small" in result.error and "16K" not in result.error and "larger window" in result.error
