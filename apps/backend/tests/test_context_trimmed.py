"""Card H3: the fit says when it trims or summarizes, and fits better at 16K and at 64K and up.

- The owner watched the TUI context meter drop from 98% to 68% with no word why (TURN-2245.md section 6, session
  0727e6e3): steps 0, 1 and 4 of the fit emitted nothing, and the summary's note showed only in verbose mode. Now
  every fit that changes the prompt emits one `context_trimmed` event with the meter before and after, the kind
  (summary or trim), and one plain line: "Context 98% → 68%: earlier steps summarized to fit".
- Observation A (context-space-1215 §10.2): at 16K the fixed prompt plus one whole 4K result was over the budget in
  16 of 17 calls, because the newest result was never cut. Now it is cut to the room left, saved in full.
- Observation B: at 64K and up, old results were cleared at half full while the whole load fitted. Now clearing
  there starts only when one more large result wouldn't fit, and stops, oldest first, once there is room for two.

Scripted messages and the real fit (LeanTurn._fit_context); no model server.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from agent.lean import settings
from agent.lean.loop import LeanTurn, _estimate_tokens
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn
from tests.test_lean_runtime import ScriptedClient, _toolbox


def _turn(window: int, events: list[dict[str, Any]], monkeypatch, client=None) -> LeanTurn:
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: window)
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 8192)
    turn = LeanTurn(client=client or ScriptedClient([]), persona=AgentPersona(id="echo", name="Echo"),
                    system_prompt="system", history=[], toolbox=_toolbox({}), session_id="t", request_id="r",
                    execution_id="e", emit=events.append, cancel=threading.Event(), persist_tool_runs=False)
    turn._history_in_messages = 0
    return turn


def _steps(count: int, chars: int, start: int = 1) -> list[dict[str, Any]]:
    out = []
    for n in range(start, start + count):
        call = {"id": f"c{n}", "type": "function", "function": {"name": "web_search", "arguments": f'{{"q": "q{n}"}}'}}
        out += [{"role": "assistant", "content": f"step {n}", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": f"c{n}", "name": "web_search", "content": f"result {n} " + "x" * chars}]
    return out


def _budget(window: int) -> int:
    reserve = min(8192 // 2, max(2048, window // 8))
    return int(window * settings.context_fill(window)) - reserve


def _trimmed(events):
    return [e for e in events if e["type"] == "context_trimmed"]


def test_a_trim_says_so_with_the_meter_before_and_after(monkeypatch):
    events: list[dict[str, Any]] = []
    turn = _turn(16384, events, monkeypatch)
    # Ten 4.4K-character results: over the 16K budget, and shortening older results (step 1) is enough.
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(10, 4400)
    turn._fit_context(messages, [])
    # Before: the prompt shrank and nothing said so.
    (event,) = _trimmed(events)
    assert event["kind"] == "trim" and event["before"] > event["after"] and event["window"] == 16384
    assert event["results"] >= 1 and event["messages_dropped"] == 0
    before, after = round(100 * event["before"] / 16384), round(100 * event["after"] / 16384)
    assert event["text"] == f"Context {before}% → {after}%: {event['results']} older tool results shortened to fit"
    assert turn.timeline[-1]["kind"] == "note" and turn.timeline[-1]["text"] == event["text"]   # kept for a reopened chat


def test_a_summary_says_so_with_the_meter_before_and_after(monkeypatch):
    events: list[dict[str, Any]] = []
    client = ScriptedClient([ModelTurn(content="Goal: find X. Tried q1-q12.")])
    turn = _turn(16384, events, monkeypatch, client)
    messages = [{"role": "system", "content": "sys " * 9000}, {"role": "user", "content": "find X"}] + _steps(12, 1200)
    turn._fit_context(messages, [])
    assert [e["type"] for e in events if e["type"] in {"context_compacted", "context_trimmed"}] == [
        "context_compacted", "context_trimmed"]
    (event,) = _trimmed(events)
    assert event["kind"] == "summary" and event["before"] > event["after"]
    assert event["text"].startswith("Context ") and "earlier steps summarized" in event["text"]
    # The summary's own timeline note carries the numbers (one note, not two).
    notes = [item["text"] for item in turn.timeline if item.get("kind") == "note"]
    assert notes == [event["text"]]


def test_nothing_is_said_when_nothing_changed(monkeypatch):
    events: list[dict[str, Any]] = []
    turn = _turn(16384, events, monkeypatch)
    turn._fit_context([{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}] + _steps(2, 300), [])
    assert not _trimmed(events) and not turn.timeline


def test_at_16k_the_newest_result_is_cut_to_the_room_left_not_the_budget_overdrawn(monkeypatch):
    events: list[dict[str, Any]] = []
    turn = _turn(16384, events, monkeypatch)
    budget = _budget(16384)
    # The fixed prompt (~9.4K tokens, as measured for his models) plus one whole 4K read: over the budget.
    messages = [{"role": "system", "content": "s" * 32000}, {"role": "user", "content": "fix the game"}] + _steps(1, 14000)
    assert _estimate_tokens(messages, []) > budget
    turn._fit_context(messages, [])
    # Before: 14.6K sent against a 12.7K budget; the reply got less than its reserve.
    assert _estimate_tokens(messages, []) <= budget
    newest = messages[-1]["content"]
    assert newest.startswith("result 1 xxx") and "cut to fit the context window" in newest and len(newest) >= 1500
    (event,) = _trimmed(events)
    assert "the newest result cut (saved in full)" in event["text"]


@pytest.mark.parametrize("window", [65536, 131072])
def test_above_32k_a_load_that_fits_keeps_its_old_results_whole(monkeypatch, window):
    events: list[dict[str, Any]] = []
    turn = _turn(window, events, monkeypatch)
    budget = _budget(window)
    # Old results worth half the budget and more, with room left for a large result: nothing needs to go.
    count = int((budget - 4096 - 3000) * 3.4) // 3500
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(count, 3400)
    messages.append({"role": "assistant", "content": "next", "tool_calls": []})
    assert budget // 2 < _estimate_tokens(messages, []) < budget - 4096
    turn._fit_context(messages, [])
    # Before: everything but the newest 6 was cleared at half full (64K: 22 results of a load that fitted).
    assert all("cleared" not in str(m.get("content")) for m in messages)
    assert not _trimmed(events)


def test_above_32k_clearing_starts_near_the_top_and_stops_with_room_for_two_results(monkeypatch):
    events: list[dict[str, Any]] = []
    window = 65536
    turn = _turn(window, events, monkeypatch)
    budget = _budget(window)
    count = int((budget - 1500) * 3.4) // 3500                    # within one large result of the budget
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(count, 3400)
    messages.append({"role": "assistant", "content": "next", "tool_calls": []})
    assert budget - 4096 < _estimate_tokens(messages, []) <= budget
    turn._fit_context(messages, [])
    cleared = [i for i, m in enumerate(messages) if "older tool output cleared" in str(m.get("content"))]
    assert cleared, "over the overflow mark, the oldest results go"
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    assert cleared == tools[:len(cleared)]                        # oldest first
    assert len(cleared) < len(tools) - 6                          # not everything but the newest 6
    assert _estimate_tokens(messages, []) <= budget - 2 * 4096
    (event,) = _trimmed(events)
    assert event["kind"] == "trim" and event["results"] == len(cleared)


def test_at_32k_and_below_clearing_still_starts_at_half_full(monkeypatch):
    # Measured to work at 16K and 32K (context-space-1215 §10.2 findings 1 and 2): unchanged.
    events: list[dict[str, Any]] = []
    turn = _turn(32768, events, monkeypatch)
    budget = _budget(32768)
    count = int((budget // 2 + 1500) * 3.4) // 3500
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(count, 3400)
    messages.append({"role": "assistant", "content": "next", "tool_calls": []})
    turn._fit_context(messages, [])
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    assert all("older tool output cleared" in str(messages[i].get("content")) for i in tools[:-6])


def test_one_old_result_is_not_cleared_every_step(monkeypatch):
    # Step 0 used to clear one more old result most steps for a few points of the meter, rewriting the middle of the
    # prompt each time. It waits until a batch is worth it (CLEAR_BATCH), then clears them together.
    events: list[dict[str, Any]] = []
    turn = _turn(16384, events, monkeypatch)
    # Just over half full with seven small results: step 0 clears the one older than the newest six (~2 points).
    request = "find X " + "context " * int((_budget(16384) // 2 - 5400) * 3.4 / 8)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": request}] + _steps(7, 2600)
    messages.append({"role": "assistant", "content": "next", "tool_calls": []})
    before = [m.get("content") for m in messages]
    turn._fit_context(messages, [])
    assert [m.get("content") for m in messages] == before and not _trimmed(events)


def test_later_trims_in_a_turn_update_one_line_instead_of_adding_lines(monkeypatch):
    # The 16K probe turn showed 16 lines in 17 calls: the fit works nearly every step there. The first trim says what
    # was done; each later trim in the turn replaces that line with a count, and the stored timeline keeps one note.
    events: list[dict[str, Any]] = []
    turn = _turn(16384, events, monkeypatch)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(10, 4400)
    turn._fit_context(messages, [])
    for n in range(11, 20):
        messages += _steps(1, 4400, start=n)
        turn._fit_context(messages, [])
    trims = _trimmed(events)
    assert len(trims) >= 3 and all(e["kind"] == "trim" for e in trims)
    notes = [t for t in turn.timeline if t.get("kind") == "note"]
    assert len(notes) == 1                                           # before: one note per trim
    assert trims[0].get("replaces") is False and all(e.get("replaces") is True for e in trims[1:])
    last = trims[-1]
    now = round(100 * last["after"] / 16384)
    assert last["text"] == f"Context kept under 16K: trimmed {last['trims']} times this turn (now {now}%)"
    assert notes[0]["text"] == last["text"]


def test_a_summary_keeps_its_own_line_between_trims(monkeypatch):
    events: list[dict[str, Any]] = []
    client = ScriptedClient([ModelTurn(content="Goal: find X. Tried q1-q12.")])
    turn = _turn(16384, events, monkeypatch, client)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find X"}] + _steps(10, 4400)
    turn._fit_context(messages, [])                                  # a trim: the turn's trim line
    assert _trimmed(events)[-1]["kind"] == "trim"
    # Then a load that needs a summary (as test_a_summary_says_so_with_the_meter_before_and_after).
    messages[:] = [{"role": "system", "content": "sys " * 9000}, {"role": "user", "content": "find X"}] + _steps(12, 1200)
    turn._fit_context(messages, [])
    summary = _trimmed(events)[-1]
    assert summary["kind"] == "summary" and not summary.get("replaces")
    assert [t["text"] for t in turn.timeline if t.get("kind") == "note"][-1] == summary["text"]


def _long_turn(window, monkeypatch, fixed=32000, chars=6000, steps=40):
    """A turn of `steps` terminal results with the fixed prompt as measured (~9.4K tokens); its events and fit steps."""
    events: list[dict[str, Any]] = []
    client = ScriptedClient([ModelTurn(content="Summary of the work so far. " * 20) for _ in range(steps)])
    turn = _turn(window, events, monkeypatch, client)
    messages = [{"role": "system", "content": "s" * fixed}, {"role": "user", "content": "Build the game"}]
    fits = []
    for n in range(1, steps + 1):
        messages += _steps(1, chars, start=n)
        turn._step_now, seen = n, len(events)
        newest = messages[-1]["content"]
        turn._fit_context(messages, [])
        assert messages[-1]["content"] == newest                      # a result the model hasn't seen is never cut here
        if len(events) > seen:
            fits.append(n)
        assert _estimate_tokens(messages, []) <= _budget(window)
    return _trimmed(events), fits


def test_at_32k_a_fit_makes_real_room_instead_of_trimming_again_and_again(monkeypatch):
    trims, fits = _long_turn(32768, monkeypatch)
    after = [100 * e["after"] / 32768 for e in trims]
    gaps = [b - a for a, b in zip(fits, fits[1:])]
    # Before: a trim on 26 of these 40 steps, stopping at a median of 77% of the window. Now 6, at 53%.
    assert len(fits) <= 12 and sorted(after)[len(after) // 2] <= 62
    assert sum(gaps) / len(gaps) >= 3


def test_at_32k_a_summary_lands_near_half_even_when_the_kept_steps_hold_large_results(monkeypatch):
    trims, _ = _long_turn(32768, monkeypatch, chars=11000)
    after = [100 * e["after"] / 32768 for e in trims if e["kind"] == "summary"]
    assert after and max(after) <= 52                                 # before: 59%; now 42%


def test_the_target_follows_the_window_and_the_measured_overhead():
    target = lambda window, fixed: settings.fit_target(window, _budget_of(window), fixed)
    assert 0.44 <= target(32768, 9400) / 32768 <= 0.52
    assert target(32768, 7000) < target(32768, 9400)                  # less overhead leaves more to free
    assert target(16384, 9400) == _budget_of(16384)                   # most of 16K is fixed: only what is needed
    assert target(131072, 9400) > 0.4 * 131072


def _budget_of(window: int) -> int:
    return int(window * settings.context_fill(window)) - min(4096, max(2048, window // 8))
