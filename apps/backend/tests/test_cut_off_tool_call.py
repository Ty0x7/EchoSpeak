"""A tool call cut off by the output limit is made again; it is not a provider outage (session 1b).

Reproduced on a quiet machine, 13 December 2026, Qwen4-35B-A3B with thinking at "high" and the 8,192-token output
limit: the model thought, wrote "Let me build them.", began a tool call that writes a whole file, and reached the
limit inside the call's arguments. The server ended the stream normally with finish_reason "length". EchoSpeak
reported "Provider temporarily unavailable or overloaded. Try again shortly. (HTTP 502)", did not retry because text
had already been shown, and ended the turn: the owner had to type "continue". 2 of the first 3 turns of that run
ended this way (evidence/session-2026-12-12-1b/phase3/runs/qwen4-main-1.json).
"""
from __future__ import annotations

import json
import threading

import httpx
import pytest

from agent.lean.provider import ChatClient, Endpoint, ProviderError, ToolCallCutOff
from tests.test_lean_runtime import _toolbox, _turn


def _packet(delta, finish=None):
    return ("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}) + "\n\n").encode()


def _cut_off(text: str = "Let me build them.", reasoning: str = "The user wants three files. " * 20) -> bytes:
    """Reasoning, a sentence, then a tool call whose arguments stop mid-string at the output limit."""
    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "note_write", "arguments": ""}}
    half = '{"path": "game.js", "content": "const canvas = document.getElementById(\'game\');\\nlet score = 0;\\nfunction'
    return (_packet({"reasoning_content": reasoning}) + _packet({"content": text}) + _packet({"tool_calls": [call]})
            + _packet({"tool_calls": [{"index": 0, "function": {"arguments": half}}]}) + _packet({}, "length"))


def _whole(arguments: dict) -> bytes:
    call = {"index": 0, "id": "call_2", "type": "function",
            "function": {"name": "note_write", "arguments": json.dumps(arguments)}}
    return _packet({"tool_calls": [call]}) + _packet({}, "tool_calls")


def _client(respond) -> ChatClient:
    client = ChatClient(Endpoint("http://127.0.0.1:9/v1", "", "fixture", "localai", True))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    return client


def test_the_provider_reports_the_cut_as_a_cut_not_as_an_outage():
    """Still an error for a caller that knows nothing of it (no half call is ever returned), but one that says what
    happened: the existing rule in tests/test_cloud_models.py ("no tool calls") holds unchanged."""
    with pytest.raises(ToolCallCutOff, match="no tool calls") as caught:
        _client(lambda _: httpx.Response(200, content=_cut_off())).stream_turn(
            [{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "note_write", "parameters": {}}}],
            on_content=lambda _: None, cancel=threading.Event())
    assert isinstance(caught.value, ProviderError) and caught.value.tools == ["note_write"]
    assert "output limit" in str(caught.value) and "overloaded" not in str(caught.value) and "HTTP 502" not in str(caught.value)


def _run(replies: list[bytes]):
    requests, events, written = [], [], []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, content=replies[min(len(requests), len(replies)) - 1])

    def note_write(args):
        written.append(args)
        return f"Wrote {args.get('path')}."

    turn = _turn(_client(respond), _toolbox({"note_write": note_write}), events, threading.Event())
    turn.promise_guard = False
    return turn.run("Build the game: write game.js."), requests, events, written


def test_the_call_is_made_again_and_the_turn_finishes_without_the_owner():
    done = _packet({"content": "game.js is written."}, "stop")
    result, requests, events, written = _run([_cut_off(), _whole({"path": "game.js", "content": "let score = 0;"}), done])
    assert written == [{"path": "game.js", "content": "let score = 0;"}]
    assert result.success and result.text.endswith("game.js is written.") and not result.error
    assert [e["tool"] for e in events if e.get("type") == "tool_call_cut_off"] == ["note_write"]
    retry = requests[1]
    assert "cut off by the output limit" in json.dumps(retry["messages"])       # the model is told what happened
    assert "getElementById" not in json.dumps(retry["messages"])                # half a call is not replayed to it
    assert not any(e.get("type") == "model_retry" for e in events)              # it is not treated as an outage


def test_nothing_about_an_overloaded_provider_reaches_the_owner_or_the_next_turn():
    result, _requests, events, _written = _run([_cut_off(), _cut_off(), _cut_off(), _cut_off()])
    text = json.dumps([result.text, result.error, events])
    assert "overloaded" not in text and "HTTP 502" not in text and "unavailable" not in text   # (a bare "502" can occur in a timestamp)
    assert result.stop_reason == "output_limit" and not result.success
    assert "output limit" in (result.error or "") and "note_write" in (result.error or "")
    assert sum(e.get("type") == "tool_call_cut_off" for e in events) == 3       # the first cut and two retries


def test_a_stream_that_breaks_for_another_reason_is_still_an_error():
    """A dropped connection mid-call is not the output limit: that stays the 502 it was."""
    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "note_write", "arguments": '{"path": "a'}}
    broken = _packet({"tool_calls": [call]})                                    # no finish_reason at all
    with pytest.raises(ProviderError) as caught:
        _client(lambda _: httpx.Response(200, content=broken)).stream_turn(
            [{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "note_write", "parameters": {}}}],
            on_content=lambda _: None, cancel=threading.Event())
    assert not isinstance(caught.value, ToolCallCutOff)


def test_stop_pressed_during_the_cut_ends_the_turn_as_stopped_with_no_retry():
    """The owner's Stop wins at once: no second call, and the turn ends as cancelled, not as an output-limit failure."""
    requests, events = [], []
    cancel = threading.Event()

    def respond(request):
        requests.append(json.loads(request.content))
        cancel.set()                                            # Stop arrives while the cut-off reply is streaming
        return httpx.Response(200, content=_cut_off())

    turn = _turn(_client(respond), _toolbox({"note_write": lambda args: "Wrote."}), events, cancel)
    turn.promise_guard = False
    result = turn.run("Build the game: write game.js.")
    assert len(requests) == 1
    assert result.error == "cancelled" and result.stop_reason != "output_limit"
    assert "output limit" not in (result.text or "")
