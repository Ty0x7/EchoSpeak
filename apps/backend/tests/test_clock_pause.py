"""The work clock stands still while an approval or question card waits for the owner.

Owner decision, 15 December 2026 (tasks-design-1215 SPEC §3.6, PR 1b, the clock part only; the 3-hour extension
stays held): the minutes he takes to answer a card were charged to the job, so a job could reach its time budget
(900 s, renewable up to 3,600 s) while waiting for him, and stop or renew without having worked.
Fake clock, scripted model, no model server.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent.coordination import WorkBudgetExhausted
from agent.lean.approvals import get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from agent.state import StateStore
from tests.test_auto_continue import Model


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=1000.0)
    monkeypatch.setattr("agent.coordination.time", SimpleNamespace(time=lambda: now.t))
    return now


def _done(broker, card):
    """What the real broker.wait does on return: the card is no longer pending (other tests share the broker)."""
    with broker._lock:
        broker._pending.pop(card.id, None)


def _work(tmp_path):
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Do the work", agent_id="echo", tools=["work", "ask_user"], renewable_budget=True)
    return ledger, row, ledger.claim(row["id"])


def test_time_waiting_on_a_card_is_not_charged(tmp_path, clock):
    ledger, row, context = _work(tmp_path)
    clock.t = 1100                       # 100 s of work
    ledger.pause_clock(context)
    clock.t = 1100 + 7200                # two hours before the owner answers
    ledger.check(context)                # still inside the 900 s budget
    ledger.resume_clock(context)
    clock.t += 799
    ledger.check(context)                # 899 s of work
    clock.t += 1
    with pytest.raises(WorkBudgetExhausted):
        ledger.check(context)            # 900 s of work: the budget is spent by work, not by waiting


def test_a_turn_whose_owner_takes_long_to_approve_keeps_working(tmp_path, clock, monkeypatch):
    ledger, row, context = _work(tmp_path)
    ran: list[int] = []
    box = Toolbox(toolsets=["none"], session_id="t")
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    box.native = {"work": NativeTool(name="work", description="do one piece of work", parameters=schema,
                                     func=lambda args: ran.append(args["n"]) or f"done {args['n']}",
                                     consent="Asks every time")}                 # every call shows a card
    broker = get_approval_broker()

    def owner_answers_just_before_the_card_times_out(approval, cancel):
        clock.t += 590                       # a card waits at most 600 s; three of them are 1,770 s, past 900
        _done(broker, approval)
        return "allow"

    monkeypatch.setattr(broker, "wait", owner_answers_just_before_the_card_times_out)
    model = Model([ModelTurn(tool_calls=[ToolCall(f"c{n}", "work", json.dumps({"n": n}))]) for n in range(3)]
                  + [ModelTurn(content="Done.")])
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="t", request_id="r", execution_id="e", emit=lambda e: None,
                    cancel=threading.Event(), persist_tool_runs=False, goal="Do the work")
    turn.work_context = context
    result = turn.run("Do the work")
    assert ran == [0, 1, 2] and result.text == "Done."
    assert ledger.get(row["id"])["budget"]["seconds"] == 900              # no renewal was needed
    attempt = next(a for a in ledger.view("attempts", principal=context.principal) if a["id"] == context.attempt_id)
    assert attempt["paused_s"] == 3 * 590 and not attempt.get("paused_since")


def test_a_question_card_pauses_the_clock_too(tmp_path, clock, monkeypatch):
    from tests.test_ask_and_recover import ScriptedClient, _turn

    ledger, row, context = _work(tmp_path)
    broker = get_approval_broker()
    waited: list[float] = []

    def owner_answers_later(pending, cancel):
        waited.append(clock.t)
        clock.t += 590                                   # just inside the card's 600 s
        broker.resolve(pending.id, "Read a news site")
        _done(broker, pending)
        return "answered"

    monkeypatch.setattr(broker, "wait", owner_answers_later)
    client = ScriptedClient([
        ModelTurn(tool_calls=[ToolCall("q1", "ask_user", '{"question": "How should I get the news?", '
                                                         '"options": ["Read a news site", "Skip it"]}')]),
        ModelTurn(content="Okay, reading a news site.")])
    turn = _turn(client, [])
    turn.work_context = context
    turn.run("latest AI news")
    attempt = next(a for a in ledger.view("attempts", principal=context.principal) if a["id"] == context.attempt_id)
    assert waited and attempt["paused_s"] == 590 and not attempt.get("paused_since")
    from agent.coordination import work_seconds
    assert work_seconds(attempt, clock.t) == 0           # the 590 s were his, not the job's


def test_a_pause_left_open_stops_being_free_after_the_card_could_have_waited(tmp_path, clock):
    ledger, row, context = _work(tmp_path)
    ledger.pause_clock(context, at_most=605)    # the card times out at 600 s; then the backend dies mid-wait
    clock.t += 605 + 894
    ledger.check(context)                       # 894 s of work
    clock.t += 6
    with pytest.raises(WorkBudgetExhausted):
        ledger.check(context)                   # a frozen clock would never get here
