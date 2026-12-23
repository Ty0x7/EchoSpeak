"""Every provider's own word for "the output limit was reached" means the same to the loop, and empty replies are
counted since the last progress.

Claude's API says `max_tokens`; the loop knew only `length`, so half an answer from Claude was delivered as finished, and
a tool call cut in half was a crash. And six empty replies ended a turn however much work lay between them.
Recorded shapes over a mock transport, and a scripted model. Nothing reaches a provider.
"""
from __future__ import annotations

import json

import pytest

from agent.lean import loop, provider, settings
from agent.lean.provider import ModelTurn, ProviderError, ToolCallCutOff
from tests.test_lost_call_usage import DONE, _events, _row, _serve
from tests.test_stuck_not_budget import Model, call, tool, turn_for, word

NOTE = "This reply was cut off before its end. Say “continue” for the rest."
HALF, REST = "Back up the database, then run the mig", "ration and restart the server."


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0.0, 0.0))
    monkeypatch.setattr(provider, "_MARKS_THE_END", set())
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 1_000)
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: 200_000)


# ── what each provider sends ────────────────────────────────────────────
def _claude(text="", stop="end_turn", args=None, thinking="", output=1_000):
    rows = [{"type": "message_start", "message": {"usage": {"input_tokens": 9_000}}}]
    if thinking:
        rows += [{"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
                 {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": thinking}}]
    if text:
        rows += [{"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
                 {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text}}]
    if args is not None:
        rows += [{"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "c1", "name": "work", "input": {}}},
                 {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": args}}]
    return _events(*rows, {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": output}},
                   {"type": "message_stop"})


def _responses(text="", reason="", call_args=None):
    output = [{"type": "message", "content": [{"type": "output_text", "text": text}]}] if text else []
    if call_args is not None:
        output.append({"type": "function_call", "call_id": "c1", "name": "work", "arguments": call_args, "status": "incomplete"})
    final = {"status": "incomplete" if reason else "completed", "output": output, "usage": {"input_tokens": 9_000, "output_tokens": 1_000}}
    if reason:
        final["incomplete_details"] = {"reason": reason}
    rows = [{"type": "response.output_text.delta", "delta": text}] if text else []
    return _events(*rows, {"type": "response.incomplete" if reason else "response.completed", "response": final})


def _chat(text, finish):
    return _row({"content": text}) + _row(finish=finish) + "data: [DONE]\n\n"


CUT = [
    pytest.param("anthropic", "claude-opus-5-5", _claude(HALF, "max_tokens"), _claude(REST), id="claude"),
    pytest.param("anthropic", "claude-opus-5-5", _claude(HALF, "model_context_window_exceeded"), _claude(REST), id="claude-window"),
    pytest.param("openai", "gpt-6-simulated", _responses(HALF, "max_output_tokens"), _responses(REST), id="responses"),
    pytest.param("gemini", "gemini-simulated", _chat(HALF, "length"), _chat(REST, "stop"), id="gemini"),
    pytest.param("gemini", "gemini-simulated", _chat(HALF, "MAX_TOKENS"), _chat(REST, "stop"), id="gemini-own-name"),
    pytest.param("xai", "simulated", _chat(HALF, "length"), _chat(REST, "stop"), id="chat-completions"),
    pytest.param("xai", "simulated", _chat(HALF, "max_tokens"), _chat(REST, "stop"), id="chat-completions-gateway"),
]


@pytest.mark.parametrize("name, model, half, rest", CUT)
def test_an_answer_cut_by_the_output_limit_is_finished(monkeypatch, name, model, half, rest):
    result, _, _, events, asked = _serve(monkeypatch, half, rest, provider=name, model=model)
    assert result.text == HALF + REST and result.success and len(asked) == 2 and not result.stop_reason
    assert [e["cause"] for e in events if e["type"] == "answer_continue"] == ["output_limit"]


@pytest.mark.parametrize("name, model, half, rest", CUT)
def test_an_answer_that_is_never_finished_says_so(monkeypatch, name, model, half, rest):
    result, _, _, events, asked = _serve(monkeypatch, half, provider=name, model=model)
    assert len(asked) == 1 + loop.CONTINUATIONS and result.stop_reason == "cut_off"
    assert NOTE in [e["note"] for e in events if e["type"] == "answer_note"]


@pytest.mark.parametrize("name, model, whole", [
    ("anthropic", "claude-opus-5-5", _claude("All done.")), ("anthropic", "claude-opus-5-5", _claude("All done.", "stop_sequence")),
    ("openai", "gpt-6-simulated", _responses("All done.")), ("gemini", "gemini-simulated", _chat("All done.", "stop"))])
def test_a_whole_answer_is_left_as_it_is(monkeypatch, name, model, whole):
    result, _, _, _, asked = _serve(monkeypatch, whole, provider=name, model=model)
    assert result.text == "All done." and len(asked) == 1 and not result.stop_reason


@pytest.mark.parametrize("args", ['{"n": "aaa', "", '{"n": 1}'], ids=["cut inside", "cut before the first argument", "looks whole"])
@pytest.mark.parametrize("name", ["anthropic", "openai"])
def test_a_tool_call_cut_by_the_output_limit_is_asked_for_again_and_never_run(monkeypatch, name, args):
    if name == "anthropic":
        model, cut, done = "claude-opus-5-5", _claude("On it.", "max_tokens", args=args), _claude("All done.")
    else:
        model, cut, done = "gpt-6-simulated", _responses("On it.", "max_output_tokens", call_args=args), _responses("All done.")
    result, meter, turn, events, asked = _serve(monkeypatch, cut, done, provider=name, model=model)
    assert [e["tool"] for e in events if e["type"] == "tool_call_cut_off"] == ["work"]
    assert not [e for e in events if e["type"] == "tool_start"]             # half a call never runs
    assert result.text == "All done." and result.success and len(asked) == 2
    assert meter.calls == 2 and meter.sent == 18_000                        # and it is still paid for


def test_a_call_lost_for_another_reason_is_still_a_failure(monkeypatch):
    client_reply = _responses("", "content_filter", call_args='{"n": 1}')
    result, _, _, events, _ = _serve(monkeypatch, client_reply, provider="openai", model="gpt-6-simulated")
    assert not result.success and not [e for e in events if e["type"] in {"tool_call_cut_off", "tool_start"}]


def test_a_reply_that_was_all_thinking_says_what_used_it_up(monkeypatch):
    result, _, _, events, _ = _serve(monkeypatch, _claude(stop="max_tokens", thinking="Let me see"), provider="anthropic", model="claude-opus-5-5")
    assert {e["cause"] for e in events if e["type"] == "empty_reply"} == {"output_limit"}
    assert "whole output allowance" in result.text and result.stop_reason == "no_answer"


@pytest.mark.parametrize("name, model, field, half, rest, expected", [
    ("anthropic", "claude-opus-5-5", "output_config", _claude(HALF, "max_tokens"), _claude(REST), "low"),
    ("openai", "gpt-6-simulated", "reasoning", _responses(HALF, "max_output_tokens"), _responses(REST), "low"),
    ("openai", "gpt-6-luna", "reasoning", _responses(HALF, "max_output_tokens"), _responses(REST), "none")])
def test_the_rest_is_asked_for_with_an_effort_the_model_accepts(monkeypatch, name, model, field, half, rest, expected):
    # The loop asks for the rest "without thinking". Claude has no such effort: the request would be refused.
    _, _, _, _, asked = _serve(monkeypatch, half, rest, provider=name, model=model)
    assert json.loads(asked[1].content)[field] == {"effort": expected}


# ── empty replies ───────────────────────────────────────────────────────
def _scattered(output, last, every=3):
    """A working step, another, then an empty reply, and so on; `output(n)` is what the tool brings."""
    model = Model(lambda n: ModelTurn(content="Done.") if n >= last else ModelTurn() if n % every == 0 else call(n, "work", n=n))
    turn, events = turn_for(model, [tool("work", lambda a: output(a["n"]), n=0)])
    return turn.run("Do the work"), model, [e for e in events if e["type"] == "empty_reply"]


def test_a_long_task_with_empty_replies_scattered_through_it_finishes():
    result, model, empties = _scattered(lambda n: f"new {word(n)}", last=61)
    assert result.text.endswith("Done.") and result.success and not result.stop_reason
    assert model.n == 61 and len(empties) == 20


def test_empty_replies_between_steps_that_bring_nothing_stop_after_six_and_say_why():
    result, model, empties = _scattered(lambda n: "the same", last=1_000)
    assert result.stop_reason == "no_answer" and not result.success and len(empties) == 6
    assert "empty" in result.text and model.n < 30


def test_the_count_starts_again_at_the_last_progress():
    # Five empty replies, one new result, then nothing new: six more are allowed, not one.
    result, _, empties = _scattered(lambda n: f"new {word(n)}" if n < 17 else "the same", last=1_000)
    assert result.stop_reason == "no_answer" and 6 < len(empties) <= 12


@pytest.mark.parametrize("reply, why", [(dict(), "empty"), (dict(reasoning="Hmm."), "thinking")])
def test_a_model_that_gives_only_empty_replies_stops_and_says_why(reply, why):
    model = Model(lambda n: ModelTurn(**reply))
    turn, _ = turn_for(model, [tool("work", lambda a: "built", n=0)])
    result = turn.run("Do the work")
    assert result.stop_reason == "no_answer" and not result.success and model.n == 3 and why in result.text


def test_a_helper_keeps_its_cap_of_six():
    model = Model(lambda n: ModelTurn() if n % 2 == 0 else call(n, "work", n=n))
    turn, events = turn_for(model, [tool("work", lambda a: f"new {word(a['n'])}", n=0)], open_ended=False, max_steps_override=60)
    assert turn.run("Do the work").stop_reason == "no_answer"
    assert len([e for e in events if e["type"] == "empty_reply"]) == 6
