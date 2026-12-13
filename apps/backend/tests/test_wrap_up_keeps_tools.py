"""The wrap-up call at a step limit keeps the start of the prompt (session 1b, phase 4 item 2).

A model server reuses the part of the last prompt that is unchanged at the start of the next one. The tool list
sits at the start. The wrap-up call ("your steps are used up, reply now without tools") was sent with no tool list
at all, so the server read the whole conversation again:

- the owner's own use, 12 December 2026: 9,215 of 9,215 tokens, 9.6 s, for the last call of a turn;
- quiet-machine run, 13 December (qwen4-main-2): 3,251 of 3,251 tokens, 42.3 s;
- probe on the test server with a recorded 11,108-token request: no tool list = 7,426 of 7,426 tokens read again
  (55.1 s); same tool list with tool_choice "none" = 30 tokens (1.3 s).

So the call keeps the list and tells the server no tool may be called.

The first live run of that (qwen4-wrapup-1, 13 December) still read all 7,638 tokens again. Qwen4's own chat template
begins every prompt with the line "Reasoning effort is set to high." (or low, or off), and the wrap-up call switched
thinking off: the prompt differed at character 46. Replaying one recorded request on the test server
(tools/think_off_probe.py): thinking level kept + tool_choice "none" = 4 tokens read, 7,010 reused; thinking off +
tool_choice "none" = 7,015 read, 0 reused. So the call keeps the thinking level as well.

And tool_choice "none" stops the server reading a call, not the model writing one: in that run the reply ended
"...Now I need to create the JavaScript file with the game logic.<tool_call>". What the model writes as a call is
cut from the answer and never run.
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

    client = _client(respond, provider)
    client.reasoning_effort = "high"
    turn = _turn(client, _toolbox({"look_up": look_up}), events, threading.Event())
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


def test_the_wrap_up_call_keeps_the_thinking_level_so_the_first_line_of_the_prompt_stays_the_same():
    _result, requests, _events, _looked = _run([_call(1), _call(2), ANSWER])
    assert requests[1]["reasoning_effort"] == "high"
    assert requests[2]["reasoning_effort"] == "high"               # "none" here made Qwen4 read everything again


def test_where_the_list_is_not_kept_the_wrap_up_call_still_has_thinking_off():
    """Ollama: unchanged, including the reason thinking was switched off there (the 9B wrote its answer as reasoning)."""
    _result, requests, _events, _looked = _run([_call(1), _call(2), ANSWER], provider="ollama")
    assert requests[1]["reasoning_effort"] == "high" and requests[2]["reasoning_effort"] == "none"


WRITTEN = "<tool_call>\n<function=look_up>\n<parameter=q>\npart 3\n</parameter>\n</function>\n</tool_call>"


def _visible(events) -> str:
    text = ""
    for event in events:
        if event.get("type") == "agent_token":
            text += str(event.get("data") or "")
        elif event.get("type") == "text_replace":
            text = str(event.get("text") or "")
    return text


def test_a_tool_call_the_model_writes_as_text_is_cut_from_the_answer_and_never_run():
    reply = _packet({"content": "Two parts are looked up; the third is left." + WRITTEN}, "stop")
    result, requests, events, looked = _run([_call(1), _call(2), reply])
    assert len(looked) == 2 and len(requests) == 3
    assert result.text.strip() == "Two parts are looked up; the third is left."
    assert "<tool_call" not in _visible(events) and "<function=" not in _visible(events)


def test_a_written_call_that_the_output_limit_cut_short_is_cut_from_the_answer_too():
    reply = _packet({"content": "Two parts are looked up; the third is left.<tool_call>\n<function=look_up>\n<parameter=q>\npar"}, "length")
    result, _requests, events, looked = _run([_call(1), _call(2), reply])
    assert len(looked) == 2 and result.text.strip() == "Two parts are looked up; the third is left."
    assert "<tool_call" not in _visible(events)


def test_a_reply_that_is_only_a_written_call_gets_the_old_call_without_the_list():
    result, requests, events, looked = _run([_call(1), _call(2), _packet({"content": WRITTEN}, "stop"), ANSWER])
    assert len(looked) == 2 and "tools" not in requests[3]
    assert "Two parts are looked up" in result.text and "<tool_call" not in _visible(events)
