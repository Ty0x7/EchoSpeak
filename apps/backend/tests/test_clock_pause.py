"""The work clock is credited the time the owner takes to answer an approval or question card.

Owner decision, 15 December 2026 (tasks-design-1215 SPEC §3.6, PR 1b, the clock part only; the 3-hour extension
stays held): the minutes he takes to answer a card were charged to the job, so a job could reach its time budget
(900 s, renewable up to 3,600 s) while waiting for him, and stop or renew without having worked.

Review of #406: only an ANSWER credits the wait (approved, denied or replied), up to the moment he answered. A card
that times out or is cancelled is charged as work, so a loop of unanswered cards can't buy itself time, and one
attempt is credited at most coordination.PAUSE_CAP_S in all.

Every test drives a real LeanTurn with a fake clock and a scripted model; no model server.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent.coordination import WorkBudgetExhausted

from agent.lean import ask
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


def _work(tmp_path, renewable=True):
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Do the work", agent_id="echo", tools=["work", ask.ASK_USER],
                        renewable_budget=renewable)
    return ledger, row, ledger.claim(row["id"])


def _attempt(ledger, context):
    return next(a for a in ledger.view("attempts", principal=context.principal) if a["id"] == context.attempt_id)


def _done(broker, card):
    """What the real broker.wait does on return: the card is no longer pending (other tests share the broker)."""
    with broker._lock:
        broker._pending.pop(card.id, None)


def _owner(clock, broker, monkeypatch, seconds, decision, ledger=None):
    """Every card waits `seconds` on the fake clock, then ends with `decision` (as broker.wait returns it). A reply
    goes through the coordinator as the answer route sends it (ledger.answer), then to the broker."""
    def wait(card, cancel):
        clock.t += seconds
        if decision == "answered":
            if ledger is not None:
                ledger.answer(card.id, (card.options or ["ok"])[0])
            broker.resolve(card.id, (card.options or ["ok"])[0])
        _done(broker, card)
        return decision
    # On the class, not the shared instance: undoing an instance patch leaves the real bound wait on the instance,
    # which then hides every later class patch (test_these_tests_leave_the_shared_broker_as_they_found_it).
    monkeypatch.setattr(type(broker), "wait", lambda self, card, cancel: wait(card, cancel))


def _turn(context, calls, ran):
    box = Toolbox(toolsets=["none"], session_id="t")
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    box.native = {"work": NativeTool(name="work", description="do one piece of work", parameters=schema,
                                     func=lambda args: ran.append(args["n"]) or f"done {args['n']}",
                                     consent="Asks every time"),                  # every call shows a card
                  ask.ASK_USER: ask.ask_user_tool()}
    model = Model([ModelTurn(tool_calls=[call]) for call in calls] + [ModelTurn(content="Done.")])
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="t", request_id="r", execution_id="e", emit=lambda e: None,
                    cancel=threading.Event(), persist_tool_runs=False, goal="Do the work")
    turn.work_context = context
    return turn


def _work_calls(n):
    return [ToolCall(f"c{i}", "work", json.dumps({"n": i})) for i in range(n)]


def test_answered_approval_cards_do_not_use_up_the_budget(tmp_path, clock, monkeypatch):
    ledger, row, context = _work(tmp_path)
    _owner(clock, get_approval_broker(), monkeypatch, 590, "allow")   # three answers at 590 s: 1,770 s, past 900
    ran: list[int] = []
    result = _turn(context, _work_calls(3), ran).run("Do the work")
    # Before: the time budget ran out while the cards waited, and the job stopped after its first action.
    assert ran == [0, 1, 2] and result.text == "Done."
    assert ledger.get(row["id"])["budget"]["seconds"] == 900              # no renewal was needed
    attempt = _attempt(ledger, context)
    assert attempt.get("paused_s") == 3 * 590 and not attempt.get("paused_since")


def test_answered_question_cards_do_not_use_up_the_budget(tmp_path, clock, monkeypatch):
    ledger, row, context = _work(tmp_path, renewable=False)
    _owner(clock, get_approval_broker(), monkeypatch, 590, "answered", ledger)
    calls = [ToolCall(f"q{n}", ask.ASK_USER, json.dumps({"question": f"Which way, {n}?", "options": ["Left", "Right"]}))
             for n in (1, 2)]
    monkeypatch.setattr(type(get_approval_broker()), "wait", _no_card_for(get_approval_broker().wait, "work", clock))
    ran: list[int] = []
    _turn(context, calls + _work_calls(1), ran).run("Do the work")
    assert ran == [0]                                    # before: 1,180 s of waiting ended the job first
    assert work_after(ledger, context, clock) < 900


def _no_card_for(wait, tool, clock):
    """The work tool's own card is approved at once; the question cards keep the owner's 590 s."""
    def inner(self, card, cancel):
        if getattr(card, "tool", "") == tool:
            broker = get_approval_broker()
            _done(broker, card)
            return "allow"
        return wait(card, cancel)
    return inner


def work_after(ledger, context, clock):
    """Seconds charged to the attempt: wall time less what was credited (read from the record, so the test runs on
    any version)."""
    attempt = _attempt(ledger, context)
    return clock.t - float(attempt["started_at"]) - float(attempt.get("paused_s") or 0.0)


@pytest.mark.parametrize("decision", ["timeout", "cancelled"])
def test_a_card_nobody_answered_is_charged_as_work(tmp_path, clock, monkeypatch, decision):
    ledger, row, context = _work(tmp_path, renewable=False)
    _owner(clock, get_approval_broker(), monkeypatch, 600, decision)
    ran: list[int] = []
    _turn(context, _work_calls(3), ran).run("Do the work")
    assert ran == []                                     # nothing was approved
    # 600 s a card, all charged: by the third card the 900 s budget is spent (a credited wait would leave it at 0).
    assert work_after(ledger, context, clock) >= 1200
    assert not _attempt(ledger, context).get("paused_s")


def test_answers_credit_at_most_an_hour_in_all(tmp_path, clock, monkeypatch):
    ledger, row, context = _work(tmp_path, renewable=False)
    _owner(clock, get_approval_broker(), monkeypatch, 590, "allow")    # 8 answers: 4,720 s of waiting
    ran: list[int] = []
    _turn(context, _work_calls(8), ran).run("Do the work")
    attempt = _attempt(ledger, context)
    assert attempt.get("paused_s", 0) <= 3600
    # Past the cap the waits are charged: 4,720 - 3,600 = 1,120 s > 900, so the job is stopped before the 8th action.
    assert 6 <= len(ran) < 8


def test_a_pause_the_backend_never_closed_is_charged(tmp_path, clock, monkeypatch):
    """The backend died during a card: resume_clock never ran. Nothing was answered, so nothing is credited."""
    ledger, row, context = _work(tmp_path, renewable=False)
    _owner(clock, get_approval_broker(), monkeypatch, 590, "allow")
    monkeypatch.setattr(type(ledger), "resume_clock", lambda self, *a, **k: None, raising=False)
    ran: list[int] = []
    _turn(context, _work_calls(1), ran).run("Do the work")
    clock.t += 400
    assert work_after(ledger, context, clock) >= 990     # 590 s waiting + 400 s, all charged
    with pytest.raises(WorkBudgetExhausted):             # and the budget check itself charges them: 990 s > 900
        ledger.check(context)


def test_these_tests_leave_the_shared_broker_as_they_found_it():
    """Runs last in this file. test_secret_files (and others) patch ApprovalBroker.wait on the class. Patching the
    shared broker instance here left, after pytest's undo, the real bound wait on the instance, which shadowed the
    class patch: the next test's card then waited the full approval timeout (the suite hung, 16 Dec 2026)."""
    from agent.lean import approvals

    broker = get_approval_broker()
    patch = pytest.MonkeyPatch()
    patch.setattr(approvals.ApprovalBroker, "wait", lambda self, card, cancel: "deny")   # as test_secret_files does
    card = broker.open(session_id="s", request_id="r", tool="work", summary="work", args={}, reason="")
    cancel, out = threading.Event(), []
    try:
        waiter = threading.Thread(target=lambda: out.append(broker.wait(card, cancel)), daemon=True)
        waiter.start()
        waiter.join(5)
        assert out == ["deny"], "the class patch did not reach the shared broker: its card would wait the full timeout"
    finally:
        cancel.set()
        patch.undo()
        _done(broker, card)
