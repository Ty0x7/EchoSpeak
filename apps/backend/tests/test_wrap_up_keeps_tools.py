"""The wrap-up call at a step limit keeps the start of the prompt (session 1b, phase 4 item 2).

A model server reuses the part of the last prompt that is unchanged at the start of the next one. The tool list
sits at the start. The wrap-up call ("your steps are used up, reply now without tools") was sent with no tool list
at all, so the server read the whole conversation again:

- the owner's own use, 12 December 2026: 9,215 of 9,215 tokens, 9.6 s, for the last call of a turn;
- quiet-machine run, 13 December (qwen4-main-2): 3,251 of 3,251 tokens, 42.3 s;
- probe on the test server with a recorded 11,108-token request: no tool list = 7,426 of 7,426 tokens read again
  (55.1 s); same tool list with tool_choice "none" = 30 tokens (1.3 s).

So the call keeps the list and tells the server no tool may be called.
"""
from __future__ import annotations

import json
import threading

import httpx

from agent.lean.provider import ChatClient, Endpoint
from tests.test_lean_runtime import _toolbox, _turn


def _packet(delta, finish=None):
    return ("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}) + "\n\n").encode()


def _call(n: int) -> bytes:
    call = {"index": 0, "id": f"call_{n}", "type": "function",
            "function": {"name": "look_up", "arguments": json.dumps({"q": f"part {n}"})}}
    return _packet({"tool_calls": [call]}) + _packet({}, "tool_calls")


ANSWER = _packet({"content": "Two parts are looked up; the third is left."}, "stop")


def _client(respond, provider: str = "localai") -> ChatClient:
    client = ChatClient(Endpoint("http://127.0.0.1:9/v1", "", "fixture", provider, True))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    return client


def _run(replies: list[bytes], provider: str = "localai"):
    requests, events, looked = [], [], []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, content=replies[min(len(requests), len(replies)) - 1])

    def look_up(args):
        looked.append(args)
        return f"Found {args.get('q')}."

    turn = _turn(_client(respond, provider), _toolbox({"look_up": look_up}), events, threading.Event())
    turn.promise_guard = False
    turn.max_steps_override = 2
    turn.final_grace = True
    return turn.run("Look up the three parts."), requests, events, looked


def test_the_wrap_up_call_sends_the_same_tool_list_and_forbids_tool_use():
    result, requests, _events, looked = _run([_call(1), _call(2), ANSWER])
    assert len(looked) == 2 and len(requests) == 3
    last_step, wrap_up = requests[1], requests[2]
    assert wrap_up.get("tools") == last_step["tools"]              # byte-for-byte the list the turn has been sending
    assert wrap_up.get("tool_choice") == "none" and last_step["tool_choice"] == "auto"
    assert wrap_up["messages"][:len(last_step["messages"])] == last_step["messages"]    # nothing earlier is rewritten
    assert "Two parts are looked up" in result.text


def test_a_tool_call_made_anyway_is_not_run_and_the_answer_still_comes():
    """A server that ignores tool_choice: the call is dropped, and the old call without tools gets the answer."""
    result, requests, _events, looked = _run([_call(1), _call(2), _call(3), ANSWER])
    assert len(looked) == 2                                         # the third call was never run
    assert "tools" not in requests[3] and "Two parts are looked up" in result.text


def test_text_that_comes_with_a_forbidden_call_is_the_answer():
    both = _packet({"content": "Two parts are looked up; the third is left."}) + _call(3)
    result, requests, _events, looked = _run([_call(1), _call(2), both])
    assert len(looked) == 2 and len(requests) == 3 and "Two parts are looked up" in result.text


def test_a_runtime_where_it_was_not_measured_is_unchanged():
    _result, requests, _events, _looked = _run([_call(1), _call(2), ANSWER], provider="ollama")
    assert "tools" not in requests[2] and "tool_choice" not in requests[2]
