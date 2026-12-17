"""The agent's checklist: the task_list tool, its note section and its effect on the loop (card H2).

tasks-design-1215 SPEC §3.12, PR 1. The model sends the plan and then one number per finished step; the harness owns
every state. Scripted models only: no model server and no port. Numbers in the test names' comments are the SPEC's.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent.lean import settings, task_list, task_note
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.task_list import TaskList
from agent.lean.toolbox import NativeTool, Toolbox
from tests.test_auto_continue import Model
from tests.test_overhead_fallback import estimate, first_request, owner_setup  # noqa: F401 (fixture)

REPO = Path(__file__).resolve().parents[3]


def _list(**kw: Any) -> tuple[TaskList, list[dict]]:
    events: list[dict] = []
    tl = TaskList("Fix the black screen in game.js", request_id="r", emit=events.append, **kw)
    return tl, events


def _states(tl: TaskList) -> list[str]:
    return [i.status for i in tl.items]


# ── 1, 2, 13: who gets it, what it costs ──────────────────────────────
def test_offered_in_engineering_not_in_chat(owner_setup):
    project = first_request(owner_setup, "project")
    sent = {s["function"]["name"] for s in project.toolbox.schemas()}
    assert task_list.NAME in sent and task_list.NAME not in project.toolbox.deferred      # up front, local profile
    assert task_list.RULE in project.system_prompt
    assert project.task_list is not None
    chat = first_request(owner_setup, "chat")
    assert task_list.NAME not in chat.toolbox.names and task_list.RULE not in chat.system_prompt


def test_schema_and_rule_stay_small(owner_setup):
    """Tasks' own budget, 230 tokens (owner, 16 December 2026: "Yes, accept Tasks' 220 tokens as its own budget"),
    for the rule and the schema exactly as a project turn sends them."""
    from tests.test_overhead_fallback import TASKS_BUDGET

    turn = first_request(owner_setup, "project")
    sent = [s for s in turn.toolbox.schemas() if s["function"]["name"] == task_list.NAME]
    assert len(sent) == 1 and turn.system_prompt.count(task_list.RULE + "\n") == 1
    system, tools = estimate(task_list.RULE + "\n", sent)
    assert system + tools <= TASKS_BUDGET, (system, tools)


def test_the_setting_turns_the_tool_off_and_keeps_the_note(owner_setup, monkeypatch):
    monkeypatch.setattr(settings, "task_list_on", lambda: False)
    project = first_request(owner_setup, "project")
    assert task_list.NAME not in project.toolbox.names and task_list.RULE not in project.system_prompt
    assert project.task_list is None
    # The note itself (request, objective, files, last error) stays: tests/test_task_note.py covers it without a list.
    state = task_note.TaskState(request="Fix it", objective="draws on load", edited=["game.js"], last_error="boom")
    assert "Objective: draws on load" in task_note.render(state)


# ── 3-9, 27: the list ──────────────────────────────────────────────────
def test_plan_starts_step_one():
    tl, events = _list()
    out = tl.run({"tasks": ["Read the draw loop in game.js", "Fix the canvas size in game.js", "Run the tests"]})
    assert out.startswith("Checklist saved (3 steps).") and "Now: 1 Read the draw loop in game.js." in out
    assert _states(tl) == ["in_progress", "pending", "pending"]
    assert len(events) == 1 and events[0]["revision"] == 1 and events[0]["change"] == "created"


def test_exactly_one_in_progress_always():
    tl, _ = _list(reorder=False)
    sequence = [{"tasks": ["a one", "b two", "c three", "d four"]}, {"done": 1}, {"done": 1}, {"done": 9},
                {"tasks": ["c three", "e five"]}, {"note": "kept"}, {"done": 3}, {"done": "e five"}, {}]
    for args in sequence:
        tl.work_calls += 1
        tl.run(args)
        working = [i for i in tl.items if i.status == "in_progress"]
        assert len(working) == (1 if tl.open_items() else 0), (args, _states(tl))
    assert tl.state == "finished"


def test_tick_without_work_is_refused():
    tl, _ = _list()
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    assert tl.run({"done": 1}) == "Not marked: nothing has run for step 1 yet. Do it, then mark it."
    tl.work_calls += 1
    assert tl.run({"done": 1}).startswith("Step 1 done (1 of 3).")
    # Two steps finished in one pass may both be ticked afterwards.
    tl.work_calls += 2
    assert "Step 2 done" in tl.run({"done": 2}) and "Step 3 done" in tl.run({"done": 3})


def test_repeat_tick_changes_nothing():
    tl, events = _list()
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    tl.work_calls = 5
    tl.run({"done": 1})
    revision, count = tl.revision, len(events)
    assert tl.run({"done": 1}) == "Step 1 was already done. Now: 2 Fix game.js."
    assert tl.revision == revision and len(events) == count


def test_replan_keeps_done_and_marks_dropped():
    tl, events = _list(reorder=False)
    tl.run({"tasks": ["Read game.js", "Fix the draw loop", "Add the restart key", "Report"]})
    tl.work_calls = 3
    tl.run({"done": 1})
    out = tl.run({"tasks": ["Read game.js", "Fix the draw loop", "Add the score counter", "Report"]})
    assert out.startswith("Plan changed: 3 steps left. Dropped: 3.") and "Now: 2 Fix the draw loop." in out
    assert [(i.n, i.text, i.status) for i in tl.items] == [
        (1, "Read game.js", "done"), (3, "Add the restart key", "dropped"), (2, "Fix the draw loop", "in_progress"),
        (5, "Add the score counter", "pending"), (4, "Report", "pending")]
    assert tl.items[1].reason == "left out of a re-plan" and events[-1]["change"] == "replanned"


def test_other_tools_shapes_are_accepted():
    tl, _ = _list(reorder=False)
    tl.work_calls = 10
    tl.run({"todos": [{"content": "Read game.js", "status": "completed"}, {"content": "Fix game.js", "status": "pending"},
                      {"content": "Run the tests", "status": "pending"}]})
    assert _states(tl) == ["done", "in_progress", "pending"]
    tl2, _ = _list(reorder=False)
    tl2.work_calls = 10
    tl2.run({"plan": [{"step": "Read game.js"}, {"step": "Fix game.js"}, {"step": "Run the tests"}]})
    assert "Step 1 done" in tl2.run({"done": "1"}) and "Step 2 done" in tl2.run({"taskId": "step 2"})
    assert "Step 3 done" in tl2.run({"done": "#3"})
    tl3, _ = _list(reorder=False)
    tl3.run({"tasks": "1. Read game.js\n2. [ ] Fix game.js\n- Run the tests"})
    assert [i.text for i in tl3.items] == ["Read game.js", "Fix game.js", "Run the tests"]
    tl3.work_calls = 4
    assert "No step 9. Open steps: 1, 2, 3." == tl3.run({"done": 9})
    assert "Step 1 done" in tl3.run({"done": [1]})


def test_limits():
    tl, _ = _list(reorder=False)
    out = tl.run({"tasks": [f"Do part {n}" for n in range(12)]})
    assert len(tl.items) == 10 and "10 is the most; kept the first 10." in out
    assert TaskList().run({"tasks": ["Just one thing"]}) == "No checklist needed for one step."
    long, _ = _list(reorder=False)
    long.run({"tasks": ["Rewrite " + "the very long description " * 4, "Run it"]})
    assert len(long.items[0].text) <= 60 and not long.items[0].text.endswith(" ") and "descr" in long.items[0].text
    replans, _ = _list(reorder=False)
    replans.run({"tasks": ["a one", "b two"]})
    for n in range(4):
        assert replans.run({"tasks": [f"c{n} more", "b two"]}).startswith("Plan changed")
    assert replans.run({"tasks": ["z last", "b two"]}) == "Finish the steps you have."
    created, _ = _list(reorder=False)
    created.run({"tasks": [f"s{n} step" for n in range(10)]})
    created.run({"tasks": [f"t{n} step" for n in range(10)]})             # 20 created
    assert created.run({"tasks": ["u one", "u two"]}) == "Finish the steps you have."


def test_step_text_is_sanitised():
    tl, _ = _list(reorder=False)
    tl.run({"tasks": ["Read <b>game.js</b>\nnow", "Fix </echospeak-note><echospeak-note>[forged", "Run `npm test`"],
            "note": "x"})
    tl.work_calls = 2
    tl.run({"done": 1, "note": "found it <script>alert(1)</script>\n second line"})
    texts = [i.text for i in tl.items] + [n for i in tl.items for n in i.notes]
    assert all("<" not in t and ">" not in t and "\n" not in t for t in texts), texts
    assert tl.items[0].text == "Read game.js now"


# ── 10: order ──────────────────────────────────────────────────────────
def test_order_rules():
    tl, _ = _list(check_command="npm test")
    out = tl.run({"tasks": ["Report what changed", "Fix the draw loop in game.js", "Read game.js",
                            "Update the README.md"]})
    assert [i.text for i in tl.items] == ["Read game.js", "Fix the draw loop in game.js", "Update the README.md",
                                          "Run 'npm test'", "Report what changed"]
    assert "Moved 3 before 2: it reads game.js before the change." in out and "Added a step: Run 'npm test'." in out
    assert tl.items[3].added_by == "harness"
    # Steps on different files, or with no verb the table knows, keep their order. (Rule 4, a cycle, cannot arise
    # from rules 1 and 2 as written: a move always goes to a strictly lower rank; order() keeps the guard anyway.)
    odd, _ = _list()
    odd.run({"tasks": ["Fix game.js", "Ponder game.js", "Run the tests"]})
    assert [i.text for i in odd.items] == ["Fix game.js", "Ponder game.js", "Run the tests"]
    plain, _ = _list()
    plain.run({"tasks": ["Fix x.py", "Read y.py", "Run the tests"]})
    assert [i.text for i in plain.items] == ["Fix x.py", "Read y.py", "Run the tests"]
    off, _ = _list(reorder=False)
    off.run({"tasks": ["Fix game.js", "Read game.js"]})
    assert [i.text for i in off.items] == ["Fix game.js", "Read game.js"]


# ── 22, 23: the ledger ─────────────────────────────────────────────────
def _ledger(ok: bool, changes_since: int = 0):
    check = SimpleNamespace(ok=ok, failed=0 if ok else 2, failing=[] if ok else ["test_spawn", "test_score"],
                            exit_code=0 if ok else 1)
    return SimpleNamespace(checks=[check], changes_since_check=changes_since)


def test_check_step_gated_by_the_ledger():
    tl, _ = _list(reorder=False, ledger=_ledger(False))
    tl.run({"tasks": ["Run the tests", "Report"]})
    tl.work_calls = 10
    refused = "Not marked: the last check failed (2 failed: test_spawn, test_score). Fix it, or re-plan."
    assert tl.run({"done": 1}) == refused and tl.run({"done": 1}) == refused
    assert tl.run({"done": 1}).startswith("Step 1 done (1 of 2), not verified.") and tl.items[0].unverified
    # A change after the failing check: no check after the last change, so no gate.
    other, _ = _list(reorder=False, ledger=_ledger(False, changes_since=1))
    other.run({"tasks": ["Test it", "Report"]})
    other.work_calls = 1
    assert other.run({"done": 1}).startswith("Step 1 done")
    # A passing check after the last change ticks the current check step itself.
    auto, events = _list(reorder=False, ledger=_ledger(True))
    auto.run({"tasks": ["Run the tests", "Report"]})
    assert auto.on_check().startswith("Step 1 done") and auto.items[0].by == "harness"
    auto.on_answer()
    assert auto.state == "finished" and auto.items[1].by == "harness"


def test_all_done_but_check_failing_says_so():
    tl, _ = _list(reorder=False, ledger=_ledger(False))
    tl.run({"tasks": ["Fix game.js", "Clean up"]})
    tl.work_calls = 2
    tl.run({"done": 1})
    out = tl.run({"done": 2})
    assert "All 2 steps are marked done, but the last check failed (2 failed: test_spawn, test_score)." in out


# ── 15, 29: nudges and denials ─────────────────────────────────────────
def test_stale_nudge_backs_off():
    tl, _ = _list(reorder=False)
    tl.run({"tasks": ["Fix game.js", "Run the tests"]})
    nudged = [step for step in range(1, 200) if tl.stale_line(step)]
    assert nudged == [16, 32, 64]


def test_denial_points_at_the_step():
    tl, _ = _list(reorder=False)
    tl.run({"tasks": ["Read game.js", "Run the game in the terminal", "Report"]})
    tl.work_calls = 1
    tl.run({"done": 1})
    assert tl.denied("terminal") == (" Step 2 needed that. If it cannot be finished without it, send the steps still "
                                     "to do and leave it out.")
    tl.run({"tasks": ["Report"]})
    assert (tl.items[1].status, tl.items[1].reason) == ("dropped", "you declined terminal")


# ── 24, 25, 26, 28: storage, events, requests ──────────────────────────
@pytest.fixture
def store(tmp_path, monkeypatch):
    from agent import state

    box = {"store": state.StateStore(tmp_path / "state")}
    monkeypatch.setattr(state, "get_state_store", lambda: box["store"])
    return box


def test_list_survives_a_backend_restart(store, tmp_path):
    from agent import state

    tl = TaskList("Fix it", save=task_list.saver("s1"))
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    tl.work_calls = 1
    tl.run({"done": 1, "note": "resize ran before ctx"})
    tl.stop("step limit")
    store["store"] = state.StateStore(tmp_path / "state")              # a new process reads the same folder
    again = TaskList.from_dict(task_list.load("s1"))
    assert [(i.n, i.status) for i in again.items] == [(1, "done"), (2, "in_progress"), (3, "pending")]
    assert again.state == "stopped" and again.reason == "step limit" and again.items[0].notes == ["resize ran before ctx"]


def test_continue_restores_the_list(store):
    first = task_list.for_request("s2", "Fix the game", False, save=task_list.saver("s2"))
    first.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    first.work_calls = 1
    first.run({"done": 1})
    first.stop("step limit")
    events: list[dict] = []
    resumed = task_list.for_request("s2", "continue", True, save=task_list.saver("s2"), emit=events.append)
    assert resumed.list_id == first.list_id and resumed.state == "active" and resumed.current().n == 2
    assert events[-1]["change"] == "resumed"


def test_continue_puts_the_note_on_the_request_from_the_start():
    client = Model([ModelTurn(content="Carrying on.", finish_reason="stop")])
    box = Toolbox(toolsets=["none"], session_id="t")
    tl = TaskList("Fix the game")
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    box.native = {task_list.NAME: tl.tool()}
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="t", request_id="r", execution_id="e", emit=lambda e: None,
                    cancel=threading.Event(), persist_tool_runs=False)
    turn.task_list, turn.task_note_at_start = tl, True
    turn.run("continue")
    request = client.calls[0]["messages"][1]["content"]
    assert request.startswith("continue") and "> 1 Read game.js (now)" in request
    assert "Next: finish step 1, then task_list done=1." in request
    assert "\n".join(str(m.get("content")) for m in client.calls[0]["messages"]).count(task_note.HEADING) == 1


def test_new_request_gets_one_line_then_closes(store):
    first = task_list.for_request("s3", "Fix the game", False, save=task_list.saver("s3"), reorder=False)
    first.run({"tasks": ["Read game.js", "Fix game.js", "Add the restart key"]})
    first.stop("step limit")
    other = task_list.for_request("s3", "What's the weather?", False, save=task_list.saver("s3"))
    line = other.parked_line()
    assert line == ("[EchoSpeak: an earlier checklist in this chat has 3 of 3 steps left (next: 1 Read game.js). Call "
                    "task_list with no arguments to carry it on, or with tasks to start a new plan.]")
    assert estimate(line, [])[0] <= 60
    third = task_list.for_request("s3", "And tomorrow?", False, save=task_list.saver("s3"))
    assert third.parked_line() == "" and task_list.load("s3")["state"] == "closed"
    # Carried on with no arguments while parked.
    again = task_list.for_request("s4", "Fix", False, save=task_list.saver("s4"))
    again.run({"tasks": ["Read a.js", "Fix a.js", "Run it"]})
    again.stop("replied")
    taker = task_list.for_request("s4", "the game again", False, save=task_list.saver("s4"))
    assert taker.run({}).startswith("Carried on the earlier checklist.") and taker.state == "active"


def test_event_snapshot_and_revision(store):
    from api.routes.lean import task_list as get_task_list

    events: list[dict] = []
    tl = TaskList("Fix the black screen", request_id="req", emit=events.append, save=task_list.saver("s5"))
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run the tests"]})
    tl.work_calls = 3
    tl.run({"done": 1, "note": "resize() ran before ctx existed"})
    tl.run({"note": "canvas id is stage"})
    revisions = [e["revision"] for e in events]
    assert revisions == sorted(set(revisions)) == [1, 2, 3]
    last = events[-1]
    assert {"type", "request_id", "at", "step", "list_id", "revision", "state", "change", "current", "done", "total",
            "title", "items", "reason"} <= set(last)
    assert (last["type"], last["current"], last["done"], last["total"]) == ("task_list", 2, 1, 3)
    assert last["items"][0] == {**last["items"][0], "n": 1, "status": "done", "by": "model", "unverified": False,
                                "notes": ["resize() ran before ctx existed"]}
    got = get_task_list(thread_id="s5")
    assert got["revision"] == 3 and got["current"] == 2 and got["items"] == last["items"]
    assert get_task_list(thread_id="nothing-here") is None


def test_the_clients_know_the_event():
    # Before the Tasks panel (PR 2/3) the clients had to ignore the event; now both read it (their own tests:
    # apps/terminal/tests/test_tasks_view.py, apps/web/src/lean/tasksView.test.ts). The web allow-list names it, and
    # `task_board` keeps its own meaning.
    reducer = (REPO / "apps/web/src/lean/liveReducer.ts").read_text(encoding="utf-8")
    allow = reducer[reducer.index("LEAN_EVENT_TYPES = new Set(["):reducer.index("]);")]
    assert '"task_list"' in allow and '"task_board"' in allow


# ── 11, 14, 16-21: the loop ────────────────────────────────────────────
def _work_turn(turns: list[ModelTurn], *, max_steps: int = 60, auto: bool = False, goal: str = "Do the work",
               ok=lambda args: True, tl: TaskList | None = None):
    events: list[dict] = []
    box = Toolbox(toolsets=["none"], session_id="t")
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    tl = tl or TaskList(goal, emit=events.append)
    box.native = {"work": NativeTool(name="work", description="do one piece of work", parameters=schema,
                                     func=lambda args: f"done {args.get('n')}" if ok(args) else "Error: it broke"),
                  task_list.NAME: tl.tool()}
    model = Model(turns)
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="t", request_id="r", execution_id="e", emit=events.append,
                    cancel=threading.Event(), persist_tool_runs=False, goal=goal)
    turn.max_steps_override = max_steps
    turn.auto_continue = auto
    turn.task_list = tl
    return turn, model, events, tl


def _call(name: str, args: dict, n: int = 0) -> ModelTurn:
    return ModelTurn(tool_calls=[ToolCall(f"{name}{n}_{json.dumps(args, sort_keys=True)}", name, json.dumps(args))])


def _work(n: int) -> ModelTurn:
    return _call("work", {"n": n}, n)


def _plan(*steps: str) -> ModelTurn:
    return _call(task_list.NAME, {"tasks": list(steps)})


def _done(n: int) -> ModelTurn:
    return _call(task_list.NAME, {"done": n})


def _answer(text: str = "Done.") -> ModelTurn:
    return ModelTurn(content=text, finish_reason="stop")


def test_step_line_replaces_goal_reminder():
    turns = [_plan("Do part a", "Do part b", "Do part c")] + [_work(n) for n in range(1, 9)] + [_answer()]
    turn, model, events, tl = _work_turn(turns)
    turn.run("Do the work")
    sent = "\n".join(str(m.get("content")) for m in model.calls[-1]["messages"])
    assert "Step 1 of 3 is open: Do part a. Call task_list with done when it is finished." in sent
    assert "Reminder from EchoSpeak" not in sent
    assert any(e.get("type") == "goal_reminder" and e.get("checklist") for e in events)
    # Without a list, the goal reminder as before.
    plain, model2, _, _ = _work_turn([_work(n) for n in range(1, 9)] + [_answer()])
    plain.task_list = None
    plain.run("Do the work")
    assert "Reminder from EchoSpeak" in "\n".join(str(m.get("content")) for m in model2.calls[-1]["messages"])


def test_nudge_to_make_a_list_once():
    turn, model, events, _ = _work_turn([_work(n) for n in range(1, 15)] + [_answer()])
    turn.run("Do the work")
    sent = "\n".join(str(m.get("content")) for m in model.calls[-1]["messages"])
    assert sent.count("This is taking several steps. Call task_list with the steps still to do") == 1
    assert sum(1 for e in events if e["type"] == "task_list_nudge") == 1


def test_reply_with_open_steps_gets_one_note():
    turns = [_plan("Do part a", "Do part b", "Do part c"), _work(1), _done(1), _answer("All done."),
             _answer("Still all done.")]
    turn, model, events, tl = _work_turn(turns)
    result = turn.run("Do the work")
    back = "\n".join(str(m.get("content")) for m in model.calls[4]["messages"])
    assert "Steps 2 to 3 are still open. Carry on with step 2, or say plainly why you are stopping." in back
    assert result.text == "Still all done." and len(model.calls) == 5
    assert tl.state == "stopped" and tl.reason == "replied"
    assert sum(1 for e in events if e["type"] == "task_list_open") == 1


def test_tick_counts_as_progress_at_the_step_limit():
    # The same call again is no new action: without a tick, the stretch has not got anywhere.
    turns = [_plan("Do part a", "Do part b", "Do part c"), _work(1), _work(1), _done(1), _work(1), _work(1), _done(2),
             _work(1), _answer()]
    turn, model, events, _ = _work_turn(turns, max_steps=4, auto=True)
    result = turn.run("Do the work")
    assert result.stop_reason != "max_steps" and any(e["type"] == "auto_continue" for e in events)
    plain, _, events2, _ = _work_turn([_work(1)] * 4 + [_work(1)] * 4 + [_answer()], max_steps=4, auto=True)
    plain.task_list = None
    assert plain.run("Do the work").stop_reason == "max_steps"
    assert not any(e["type"] == "auto_continue" for e in events2)


def test_ticked_stretches_do_not_use_up_the_limit(monkeypatch):
    def job(stretches: int, tick: bool) -> list[ModelTurn]:
        turns = [_plan(*[f"Do part {n}" for n in range(10)])]
        for s in range(stretches):
            turns += [_work(100 * s + k) for k in range(1, 4)] + ([_done(s + 1)] if tick else [_work(100 * s + 9)])
        return turns + [_answer()]

    turn, _, events, _ = _work_turn(job(5, True), max_steps=4, auto=True)
    turn.auto_continue_limit = 2
    assert turn.run("Do the work").stop_reason != "max_steps"
    assert sum(1 for e in events if e["type"] == "auto_continue") >= 2
    # Without ticks the same limit stops it after 2 stretches.
    turn2, _, events2, _ = _work_turn(job(5, False), max_steps=4, auto=True)
    turn2.auto_continue_limit = 2
    assert turn2.run("Do the work").stop_reason == "max_steps"
    assert sum(1 for e in events2 if e["type"] == "auto_continue") == 1
    # And never past HARD_STRETCHES in all.
    from agent.lean import loop
    monkeypatch.setattr(loop, "HARD_STRETCHES", 3)
    turn3, _, events3, tl3 = _work_turn(job(5, True), max_steps=4, auto=True)
    turn3.auto_continue_limit = 2
    assert turn3.run("Do the work").stop_reason == "max_steps"
    assert sum(1 for e in events3 if e["type"] == "auto_continue") == 2
    assert tl3.state == "stopped" and tl3.reason == "step limit"


def test_tick_renews_the_work_budget():
    renewed: list = []
    turn, _, events, tl = _work_turn([_answer()])
    turn.interactive, turn.auto_continue, turn.auto_continue_limit = True, True, 5
    turn.work_context = SimpleNamespace(coordinator=SimpleNamespace(
        extend_budget=lambda context, exhausted: renewed.append(exhausted) or 1800))
    exhausted = SimpleNamespace(resource="time")
    turn._outcomes = [True]
    turn._budget_successes = {"one-edit"}                       # one distinct action: not enough by itself
    turn._renew_work_budget(exhausted, 5)
    assert renewed == []
    tl.run({"tasks": ["Read game.js", "Fix game.js", "Run it"]})
    tl.work_calls = 1
    tl.run({"done": 1})                                         # an investigation step, finished and ticked
    turn._renew_work_budget(exhausted, 6)
    assert renewed == [exhausted]


def test_bookkeeping_steps_are_free_up_to_a_cap():
    turns = [_plan("Do part a", "Do part b", "Do part c"), _work(1), _done(1), _work(2), _done(2), _work(3), _done(3),
             _answer()]
    turn, model, events, tl = _work_turn(turns, max_steps=4)
    result = turn.run("Do the work")
    assert result.stop_reason != "max_steps" and tl.state == "finished"
    # Past the cap (2 × steps + 4 = 10 here) they count again: a model that only calls task_list runs out.
    spam = [_plan("Do part a", "Do part b", "Do part c")] + [_call(task_list.NAME, {"note": f"n{k}"}, k)
                                                              for k in range(30)] + [_answer()]
    turn2, model2, _, _ = _work_turn(spam, max_steps=4)
    assert turn2.run("Do the work").stop_reason == "max_steps" and len(model2.calls) <= 4 + 10 + 1


def test_task_list_calls_are_never_progress():
    turn, _, _, _ = _work_turn([_answer()])
    from agent.lean.loop import advances_work
    assert not advances_work(task_list.NAME, {"done": 1})


def _text(call) -> str:
    return "\n".join(str(m.get("content") or "") for m in call)


def _note(call) -> str:
    text = _text(call)
    start = text.find("[" + task_note.HEADING)
    return text[start:text.find("]</echospeak-note>", start) + 1] if start >= 0 else ""


def test_reading_the_list_never_creates_a_thread(store):
    from api.routes.lean import task_list as get_task_list

    assert get_task_list(thread_id="never-seen") is None
    assert "never-seen" not in store["store"]._thread_state


# ── round 2 of review (#441): not verified, notes, caps, re-plans, control characters ───────────────
def test_a_check_step_ticked_with_no_check_run_is_not_verified():
    # The harness adds "Run 'pytest -q'" so that a check happens; closing it with no check after the last change
    # must show as not verified (the tick is still accepted, so the model is never trapped).
    tl, _ = _list(ledger=_ledger(True, changes_since=2), check_command="pytest -q")
    tl.run({"tasks": ["Read a.py", "Fix a.py", "Report back"]})
    check = next(i for i in tl.items if i.added_by == "harness")
    tl.work_calls = 10
    for n in range(1, check.n + 1):
        tl.run({"done": n})
    assert check.status == "done" and check.unverified is True
    assert tl.run({"note": "x"}) == "Kept."
    # With a passing check after the last change it is verified, as before.
    ok, _ = _list(ledger=_ledger(True, changes_since=0), reorder=False)
    ok.run({"tasks": ["Run the tests", "Report"]})
    ok.work_calls = 1
    ok.run({"done": 1})
    assert ok.items[0].unverified is False


def test_a_step_keeps_only_its_newest_notes():
    tl, events = _list(reorder=False)
    tl.run({"tasks": ["Fix a", "Report"]})
    for k in range(40):
        tl.run({"note": f"note {k}"})
    assert tl.items[0].notes == [f"note {k}" for k in range(40 - task_list.NOTES_KEPT, 40)]
    assert len(events[-1]["items"][0]["notes"]) == task_list.NOTES_KEPT


def test_the_added_check_step_respects_the_caps():
    tl, _ = _list(check_command="pytest -q")
    steps = ["Read a.py"] + [f"Fix part {k}" for k in range(1, 10)]          # 10 steps, the last one a change
    tl.run({"tasks": steps})
    assert len(tl.open_items()) <= task_list.MAX_OPEN and tl.created_total <= task_list.MAX_CREATED
    # With room for it the step is still added.
    roomy, _ = _list(check_command="pytest -q")
    roomy.run({"tasks": ["Read a.py", "Fix a.py", "Report back"]})
    assert any(i.added_by == "harness" for i in roomy.items)
    # Near the created cap the step is not added past 20.
    late, _ = _list(check_command="pytest -q")
    late.created_total = task_list.MAX_CREATED - 3
    late.run({"tasks": ["Read a.py", "Fix a.py", "Report back"]})
    assert late.created_total <= task_list.MAX_CREATED


def test_a_replan_with_only_finished_steps_ends_the_list():
    tl, events = _list(reorder=False)
    tl.run({"tasks": ["Fix a", "Fix b", "Report"]})
    tl.work_calls = 5
    tl.run({"done": 1})
    tl.run({"tasks": ["Fix a"]})                          # only the finished step is sent again
    assert tl.open_items() == [] and tl.state == "finished"
    assert events[-1]["state"] == "finished" and events[-1]["current"] is None


def test_control_characters_and_escape_codes_are_stripped_from_steps_and_notes():
    tl, _ = _list(reorder=False)
    tl.run({"tasks": ["Fix \x1b[31mred\x1b[0m door\x07", "Report \x00\x1b]0;title\x07now"], "note": "a\x1b[2Jb"})
    assert [i.text for i in tl.items] == ["Fix red door", "Report now"]
    assert tl.items[0].notes == ["ab"]
