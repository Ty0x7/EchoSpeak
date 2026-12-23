"""Work-together groups keep going until the goal is verified done.

Discuss -> Decide (assign_tasks) -> Execute -> Observe -> Verify -> Continue.
Completion comes from evidence (tool calls that worked, tasks closed), not from
an agent saying it is done. Scripted model turns; no model server needed.
"""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

import pytest

from agent.lean import runtime as lean_runtime
from agent.lean.job import Job, needs_action
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.rooms import Room
from agent.lean.toolbox import NativeTool
from tests.test_lean_runtime import ScriptedClient


@pytest.fixture(autouse=True)
def _permissions_on(monkeypatch):
    """Group coding work: the owner has allowed file edits and the terminal."""
    from config import config
    from agent.lean import terminal
    monkeypatch.setattr(terminal, "resolved_mode", lambda: "host")
    monkeypatch.setattr(terminal, "execution_mode", lambda: "host")

    for name in ("enable_system_actions", "allow_file_write", "allow_terminal_commands"):
        monkeypatch.setattr(config, name, True)
    # The fake project's file tools don't touch disk; the on-disk check has its own tests (test_execution_evidence.py).
    from agent.lean import evidence

    monkeypatch.setattr(evidence, "_resolve", lambda raw: None)


class Project:
    """A tiny fake project: one file, and tests that pass once the bug is fixed."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.test_runs = 0

    def tools(self) -> list[NativeTool]:
        def write_file(args: dict[str, Any]) -> str:
            self.files[str(args.get("path"))] = str(args.get("content"))
            return f"Wrote {args.get('path')}"

        def run_tests(_args: dict[str, Any]) -> str:
            self.test_runs += 1
            body = self.files.get("counter.py", "")
            if not body:
                return "[exit code 1] counter.py not found"
            if "+ 1" not in body:
                return "[exit code 1] FAILED test_increment: expected 1, got 0"
            return "2 passed"

        def read_file(args: dict[str, Any]) -> str:
            return self.files.get(str(args.get("path")), "Error: no such file")

        schema = {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}}
        return [
            NativeTool(name="file_write", description="write a file", parameters=schema, func=write_file),
            NativeTool(name="file_read", description="read a file", parameters=schema, func=read_file, parallel_safe=True),
            NativeTool(name="terminal", description="run the tests", parameters={"type": "object", "properties": {}}, func=run_tests),
        ]


def _call(call_id: str, name: str, args: dict[str, Any] | None = None) -> ToolCall:
    return ToolCall(call_id, name, json.dumps(args or {}))


def _tools(call_id: str, *calls: tuple[str, dict[str, Any]]) -> ModelTurn:
    return ModelTurn(content="", tool_calls=[_call(f"{call_id}{i}", name, args) for i, (name, args) in enumerate(calls)])


def _done(call_id: str, summary: str) -> ModelTurn:
    return _tools(call_id, ("complete_task", {"summary": summary}))


def _check(call_id: str, path: str, ok: bool, summary: str) -> list[ModelTurn]:
    """A checker that opens the file itself, then reports."""
    return [_tools(call_id, ("file_read", {"path": path})), _tools(f"{call_id}r", ("report_check", {"ok": ok, "summary": summary}))]


class Reviewer:
    """The completion check, scripted verdict by verdict. Records what it was shown."""

    def __init__(self, verdicts: list[Any]) -> None:
        self.verdicts = list(verdicts)
        self.prompts: list[str] = []

    def stream_turn(self, messages, **kwargs):
        self.prompts.append(str(messages[-1]["content"]))
        verdict = self.verdicts.pop(0)
        return ModelTurn(content=verdict if isinstance(verdict, str) else json.dumps(verdict))


class _NoTerminal:
    """The real terminal tool would replace the fake one; these tests use Project's."""

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    def tools(self) -> list[NativeTool]:
        return []

    def describe(self) -> str:
        return ""


def _work_room(session_id: str, cap: int = 8) -> Room:
    # cap 8: an old "stop after 8 messages" room; it now gets the default turn budget.
    return Room(id=f"room_{session_id}", name="Team", kind="group", agent_ids=["echo", "scout", "forge"],
                thread_id=session_id, mode="discussion", max_messages=cap)


def _session(monkeypatch, scripts: dict[str, Any], reviewer: Reviewer, project: Project, *, cap: int = 8):
    monkeypatch.setattr(lean_runtime.LeanSession, "_client_for", lambda self, persona, routing=False: scripts[persona.id])
    monkeypatch.setattr(lean_runtime.LeanSession, "_recall", lambda self, query, limit=8, **_k: [])
    monkeypatch.setattr(lean_runtime.LeanSession, "_review_client", lambda self, persona: reviewer)
    monkeypatch.setattr(lean_runtime, "coding_tools", project.tools)
    monkeypatch.setattr(lean_runtime, "rich_tools", lambda: [])
    monkeypatch.setattr(lean_runtime, "artifact_tools", lambda: [])
    monkeypatch.setattr(lean_runtime, "Terminal", _NoTerminal)
    session_id = f"work-{uuid.uuid4().hex[:8]}"
    events: list[dict[str, Any]] = []
    session = lean_runtime.LeanSession(
        agent=type("Agent", (), {"memory": None})(), session_id=session_id, request_id=f"req-{uuid.uuid4().hex[:6]}",
        emit=events.append, cancel=threading.Event(), source="web", room=_work_room(session_id, cap),
    )
    return session, events


def test_group_runs_well_past_eight_turns_with_corrections_and_finishes_verified(monkeypatch):
    project = Project()
    buggy = "def inc(n):\n    return n\n"
    fixed = "def inc(n):\n    return n + 1\n"
    scripts = {
        # Echo opens the discussion, decides, runs the tests (it has the terminal), and wraps up.
        "echo": ScriptedClient([
            # A plan in the discussion is not a broken promise: no nudge here.
            ModelTurn(content="Glados should write counter.py; I'll run the tests once it exists."),
            _tools("e1", ("assign_tasks", {"tasks": [
                {"owner": "Glados", "task": "write counter.py with inc(n)"},
                {"owner": "Echo", "task": "run the tests for counter.py"},
            ]})),
            ModelTurn(content="Glados writes it, I test it."),
            # t2: tests fail (the file has a bug). A real attempt, reported honestly.
            _tools("e2", ("terminal", {})), ModelTurn(content="Tests fail: inc returns n, expected n + 1."),
            # t4: still failing after the first fix.
            _tools("e3", ("terminal", {})), ModelTurn(content="Still failing."),
            # t6: passes.
            _tools("e4", ("terminal", {})), _done("e5", "Ran the tests: 2 passed."),
            # Echo didn't write the file, so it is the one who looks at it before the group says done.
            *_check("e6", "counter.py", True, "inc returns n + 1."),
            ModelTurn(content="Done: counter.py is written and both tests pass. Want anything else?"),
        ]),
        # Jarvis (research only) weighs in on the plan; it has no terminal, so it gets no build tasks.
        "scout": ScriptedClient([ModelTurn(content="Agreed. Glados builds, Echo tests.")]),
        "forge": ScriptedClient([
            ModelTurn(content="Sounds good."),
            _tools("f1", ("file_write", {"path": "counter.py", "content": buggy})), _done("f2", "Wrote counter.py."),
            # t3: a fix that doesn't fix it.
            _tools("f3", ("file_write", {"path": "counter.py", "content": buggy + "# fixed?\n"})), _done("f4", "Fixed it."),
            # t5: the real fix.
            _tools("f5", ("file_write", {"path": "counter.py", "content": fixed})), _done("f6", "inc now returns n + 1."),
        ]),
    }
    reviewer = Reviewer([
        # The check may copy the roster line instead of just the name.
        {"done": False, "reason": "the tests fail", "next": "Glados (Builder; can: read and write files)",
         "instruction": "fix inc so it returns n + 1"},
        {"done": False, "reason": "the fix hasn't been tested", "next": "Echo", "instruction": "run the tests again"},
        {"done": False, "reason": "the tests still fail", "next": "Glados", "instruction": "fix inc properly"},
        {"done": False, "reason": "the new fix hasn't been tested", "next": "Echo", "instruction": "run the tests again"},
        {"done": True, "summary": "counter.py written; tests pass."},
    ])
    session, events = _session(monkeypatch, scripts, reviewer, project)
    out = session.run("@Echo build counter.py with an inc function and make its tests pass")

    speakers = [m["agent_id"] for m in out["messages"]]
    assert len(speakers) >= 11, speakers  # well past the old 8-message cap
    assert out["outcome"] == {"status": "done", "summary": "counter.py written; tests pass. Checked by Echo: read counter.py."}
    assert project.files["counter.py"] == fixed and project.test_runs == 3
    assert out["response"].endswith("Want anything else?")  # Echo's wrap-up
    # Decisions became owned tasks on a board everyone saw.
    assert any(e["type"] == "task_board" for e in events)
    assert "Task board:" in str(scripts["forge"].calls[1][-1]["content"])
    # The completion check judged from what actually ran, failures included.
    assert "terminal" in reviewer.prompts[0] and "FAILED" in reviewer.prompts[0]
    assert sum(1 for e in events if e["type"] == "job_continue") == 4
    assert not any(e["type"] == "promise_nudge" for e in events)
    # The lead was told who can do what, and the planning turns couldn't change anything.
    lead_tools = {t["function"]["name"]: t["function"]["description"] for t in scripts["echo"].tools[1]}
    assert ("Jarvis (Researcher; can: search the web, look up live data (weather, sports, stocks, shopping), "
            "recall memory; can't: read and write files, run terminal commands)") in lead_tools["assign_tasks"]
    assert "Glados (Builder; can: read and write files, run terminal commands, search the web, recall memory)" \
        in lead_tools["assign_tasks"]
    assert "file_write" not in {t["function"]["name"] for t in scripts["forge"].tools[0]}


def test_agents_that_only_agree_are_made_to_do_the_work(monkeypatch):
    """The reported bug: they discuss, agree, and stop without doing anything."""
    project = Project()
    scripts = {
        "echo": ScriptedClient([
            ModelTurn(content="Let's have Glados write counter.py."),
            # Decide: no assign_tasks, just agreement.
            ModelTurn(content="We all agree the plan is good."),
            *_check("e1", "counter.py", True, "inc is there and returns n + 1."),
            ModelTurn(content="counter.py is written. Need anything else?"),
        ]),
        "scout": ScriptedClient([ModelTurn(content="Agreed.")]),
        "forge": ScriptedClient([
            ModelTurn(content="Agreed, good plan."),
            _tools("f1", ("file_write", {"path": "counter.py", "content": "def inc(n):\n    return n + 1\n"})),
            _done("f2", "Wrote counter.py."),
        ]),
    }
    # The check can't produce a verdict: the evidence decides (nothing done yet -> not done).
    reviewer = Reviewer(["hmm", "not sure", "hmm", "still unsure"])
    session, events = _session(monkeypatch, scripts, reviewer, project)
    monkeypatch.setattr(lean_runtime.LeanSession, "_continuation_agent", lambda self, name, default: self.personas.get("forge"))
    out = session.run("@Echo write counter.py with an inc function")

    assert project.files.get("counter.py"), "the work was never done"
    assert out["outcome"]["status"] == "done"
    assert out["response"] == "counter.py is written. Need anything else?"
    assert any(e["type"] == "job_continue" and "only discussed" in e["reason"] for e in events)


def test_rounds_without_progress_stop_with_a_visible_reason(monkeypatch):
    project = Project()
    scripts = {
        "echo": ScriptedClient([
            ModelTurn(content="Glados, write it."),
            _tools("e1", ("assign_tasks", {"tasks": [{"owner": "Glados", "task": "write counter.py"}]})),
            ModelTurn(content="Glados has it."),
        ]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        # Glados never touches a tool: talk only, every time.
        "forge": ScriptedClient([ModelTurn(content="OK.")] + [ModelTurn(content="It's a tricky one, still thinking.")] * 6),
    }
    reviewer = Reviewer([{"done": False, "reason": "counter.py doesn't exist", "next": "Glados", "instruction": "write it"}] * 6)
    session, _ = _session(monkeypatch, scripts, reviewer, project, cap=60)
    out = session.run("@Echo write counter.py")

    assert out["outcome"]["status"] == "stopped"
    assert "made no progress" in out["outcome"]["reason"]
    assert len(reviewer.prompts) <= 3  # stopped early, long before the 60-turn budget


def _record(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The saved work record as the run left it."""
    return [e["work"] for e in events if e["type"] == "work_state"][-1]


def test_the_work_record_shows_every_finished_task_as_done(monkeypatch):
    scripts = {
        "echo": ScriptedClient([
            ModelTurn(content="Jarvis looks it up, I compare."),
            _tools("e1", ("assign_tasks", {"tasks": [{"owner": "Jarvis", "task": "list two shade plants"},
                                                     {"owner": "Echo", "task": "compare the two plants"}]})),
            ModelTurn(content="Jarvis lists, I compare."),
            _done("e2", "Compared fern and hosta."),
            ModelTurn(content="Fern needs more water than hosta. Anything else?"),
        ]),
        "scout": ScriptedClient([ModelTurn(content="Fern and hosta come to mind."), _done("s1", "Fern and hosta.")]),
        "forge": ScriptedClient([ModelTurn(content="Nothing to build here.")]),
    }
    session, events = _session(monkeypatch, scripts, Reviewer([{"done": True, "summary": "Compared."}]), Project())
    out = session.run("@Echo compare two shade plants")

    work = _record(events)
    assert out["outcome"]["status"] == "done" and work["status"] == "completed"
    assert [(step["owner"], step["status"]) for step in work["plan"]] == [("Jarvis", "done"), ("Echo", "done")]


def test_a_group_that_stopped_is_not_recorded_as_completed(monkeypatch):
    scripts = {
        "echo": ScriptedClient([ModelTurn(content="Glados, look at it."), ModelTurn(content="Glados has it.")]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK.")] + [ModelTurn(content="It's a tricky one, still thinking.")] * 6),
    }
    reviewer = Reviewer([{"done": False, "reason": "the counter still fails", "next": "Glados", "instruction": "fix it"}] * 6)
    session, events = _session(monkeypatch, scripts, reviewer, Project(), cap=60)
    out = session.run("@Echo fix the counter")

    assert out["outcome"]["status"] == "stopped"
    assert _record(events)["status"] == "failed"


def test_done_without_any_tool_call_is_reopened():
    job = Job(goal="write counter.py")
    item = job.open_subtask(owner="Glados", task="write counter.py", assigned_by="Echo")
    job.close_subtask(item, done=True, summary="Done!")
    assert job.unbacked_tasks() == [item]
    item.actions = 1
    assert job.unbacked_tasks() == []
    answer = job.open_subtask(owner="Jarvis", task="explain what counter.py does", assigned_by="Echo")
    job.close_subtask(answer, done=True, summary="It counts.")
    assert answer not in job.unbacked_tasks()  # an answer needs no tool call


def test_progress_means_work_not_new_tasks():
    job = Job(goal="g", max_stalls=2)
    assert job.note_progress() is False and job.stalls == 1  # nothing yet
    job.open_subtask(owner="A", task="t", assigned_by="B")
    assert job.note_progress() is False and job.stalls == 2  # a new task is not progress
    assert "made no progress" in job.backstop()
    job.record_tool("A", "run_tests", "run tests", True)
    assert job.note_progress() is True and job.stalls == 0 and job.backstop() == ""


def test_action_words():
    assert needs_action("write hello.py and run it") and needs_action("Fix the failing test")
    assert not needs_action("which option is better?") and not needs_action("explain the tradeoffs")


# ── one owner per task, and a second agent looks before "done" ──────────
GOOD = "def inc(n):\n    return n + 1\n"
BAD = "def inc(n):\n    return n\n"


def _plan(*tasks: tuple[str, str]) -> list[ModelTurn]:
    return [ModelTurn(content="Let's do it."),
            _tools("p", ("assign_tasks", {"tasks": [{"owner": owner, "task": task} for owner, task in tasks]})),
            ModelTurn(content="Glados has it.")]


def _write(call_id: str, body: str) -> list[ModelTurn]:
    return [_tools(call_id, ("file_write", {"path": "counter.py", "content": body})), _done(f"{call_id}d", "Wrote counter.py; it works.")]


def test_the_checker_opens_the_file_itself_and_what_it_finds_goes_back_to_the_owner(monkeypatch):
    """The maker says it works and the completion check believes it. The second agent reads the file."""
    project = Project()
    wrap_up = ModelTurn(content="counter.py is done.")
    scripts = {
        "echo": ScriptedClient([
            *_plan(("Glados", "write counter.py")),
            # Says fine without opening anything: refused, in the same turn.
            _tools("c0", ("report_check", {"ok": True, "summary": "Glados said it works."})),
            *_check("c1", "counter.py", False, "inc returns n, not n + 1"),
            *_check("c2", "counter.py", True, "inc returns n + 1 now."),
            wrap_up,
        ]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK."), *_write("f1", BAD), *_write("f2", GOOD)]),
    }
    session, events = _session(monkeypatch, scripts, Reviewer([{"done": True, "summary": "counter.py written."}] * 2), project)
    out = session.run("@Echo write counter.py with an inc function")

    assert project.files["counter.py"] == GOOD
    assert out["outcome"] == {"status": "done", "summary": "counter.py written. Checked by Echo: read counter.py."}
    refused = [m["content"] for m in scripts["echo"].calls[4] if m.get("role") == "tool"][-1]
    assert "haven't opened the work" in refused and "counter.py" in refused
    # It could look, not change; and it was shown what changed, not told it works.
    tools = _tool_names(scripts["echo"].tools[3])
    assert {"file_read", "report_check"} <= tools and not tools & {"file_write", "terminal", "assign_tasks"}
    assert "Glados made these changes" in str(scripts["echo"].calls[3][-1]["content"])
    fix = session.job.subtasks[-1]
    assert (fix.owner, fix.assigned_by) == ("Glados", "Echo") and "inc returns n, not n + 1" in fix.task
    assert any(e["type"] == "job_continue" and "Echo checked the work" in e["reason"] for e in events)


def _tool_names(tools: list[dict[str, Any]]) -> set[str]:
    return {t["function"]["name"] for t in tools}


def test_nothing_changed_means_no_check(monkeypatch):
    """Looking something up costs no extra turn, and the closing line doesn't mention a check."""
    project = Project()
    project.files["counter.py"] = GOOD
    scripts = {
        "echo": ScriptedClient([*_plan(("Glados", "read counter.py and run its tests")), ModelTurn(content="It's fine.")]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK."), _tools("f1", ("file_read", {"path": "counter.py"}), ("terminal", {})),
                                 _done("f2", "The tests pass.")]),
    }
    session, _ = _session(monkeypatch, scripts, Reviewer([{"done": True, "summary": "The tests pass."}]), project)
    out = session.run("@Echo does counter.py pass its tests?")
    assert out["outcome"]["summary"] == "The tests pass." and len(out["messages"]) == 6


def test_a_group_where_nobody_else_can_open_files_says_it_was_not_checked(monkeypatch):
    scripts = {
        "forge": ScriptedClient([*_plan(("Glados", "write counter.py")), *_write("f1", GOOD), ModelTurn(content="Done.")]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),   # Jarvis only searches the web
    }
    session, _ = _session(monkeypatch, scripts, Reviewer([{"done": True, "summary": "counter.py written."}]), Project())
    session.room = session.room.model_copy(update={"agent_ids": ["forge", "scout"]})
    out = session.run("@Glados write counter.py")
    assert out["outcome"]["summary"] == ("counter.py written. Not checked by a second agent: "
                                         "nobody else in the group can open files.")


@pytest.mark.parametrize("command, changes", [
    ("pytest -q", False), ("cat a.py | head -5", False), ("git status 2>/dev/null", False), ("npm run build > /dev/null 2>&1", False),
    ("sed -i s/a/b/ a.py && pytest -q", True), ("echo hi > a.txt", True), ("python make_page.py", True), ("npm install", True),
])
def test_which_commands_count_as_a_change(command, changes):
    from agent.lean.group_check import changed

    row = {"kind": "tool", "name": "terminal", "status": "done", "outcome": "ok", "args": {"command": command}}
    assert changed(row) is changes and not changed({**row, "status": "failed"})


def test_a_task_has_one_owner(monkeypatch):
    task = "write counter.py"
    scripts = {
        "echo": ScriptedClient([*_plan(("Glados", task), ("Echo", "Write  counter.py")),
                                *_check("c1", "counter.py", True, "It's right."), ModelTurn(content="Done.")]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK."), *_write("f1", GOOD)]),
    }
    session, _ = _session(monkeypatch, scripts, Reviewer([{"done": True, "summary": "Written."}]), Project())
    session.run("@Echo write counter.py")
    assert [(s.owner, s.task) for s in session.job.subtasks] == [("Glados", task)]
    assert "t1 is Glados's, not also Echo's" in str(scripts["echo"].calls[2])


# ── when it stops ───────────────────────────────────────────────────────
def test_new_words_and_the_same_look_again_are_two_empty_rounds(monkeypatch):
    """A question the group can't settle: every round has new words and a task "done", and nothing new was found."""
    project = Project()
    project.files["counter.py"] = GOOD
    look = [turn for n in range(8) for turn in (
        _tools(f"f{n}", ("file_read", {"path": "counter.py"})), _done(f"d{n}", f"Thought number {n}: {'abcdefgh'[n] * 9}."))]
    scripts = {
        "echo": ScriptedClient(_plan(("Glados", "find out why users say it is slow"))),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK."), *look]),
    }
    reviewer = Reviewer([{"done": False, "reason": "the cause isn't known", "next": "Glados", "instruction": f"look again, {n}"}
                         for n in range(8)])
    session, _ = _session(monkeypatch, scripts, reviewer, project)
    out = session.run("@Echo why do users say the counter is slow?")

    assert out["outcome"]["status"] == "stopped" and len(reviewer.prompts) == 3  # one round of work, then two empty ones
    assert out["outcome"]["reason"] == ("2 rounds in a row made no progress: no task moved and no tool did anything new. "
                                        "Still missing: the cause isn't known")


def _paid(monkeypatch, *ids: str) -> None:
    """Members on a paid model, simulated: the client stays the scripted one."""
    from dataclasses import replace

    real = lean_runtime.LeanSession._endpoint_for
    monkeypatch.setattr(lean_runtime.LeanSession, "_endpoint_for", lambda self, persona: (
        replace(real(self, persona), provider="anthropic", local=False) if persona.id in ids else real(self, persona)))


def _long_job(rounds: int) -> tuple[dict[str, Any], Reviewer]:
    scripts = {
        "echo": ScriptedClient([*_plan(("Glados", "write part 1")), *_check("c", "counter.py", True, "All there."),
                                ModelTurn(content="All parts are written.")]),
        "scout": ScriptedClient([ModelTurn(content="Fine.")]),
        "forge": ScriptedClient([ModelTurn(content="OK."), *[t for n in range(rounds) for t in _write(f"f{n}", GOOD + f"# {n}\n")]]),
    }
    more = {"done": False, "reason": "more parts are needed", "next": "Glados", "instruction": "write the next part"}
    return scripts, Reviewer([more] * (rounds - 1) + [{"done": True, "summary": "All parts written."}])


def test_groups_from_before_start_at_15_and_a_choice_stays(tmp_path):
    """Every room used to be saved with 30, chosen or not. 15 and 60 were choices, and so is a 30 from now on."""
    from agent.lean.rooms import RoomStore

    path = tmp_path / "rooms.json"
    rows = [{"id": f"r{n}", "name": "Team", "agent_ids": ["echo", "forge"], "thread_id": f"t{n}", "max_messages": n} for n in (8, 15, 30, 60)]
    path.write_text(json.dumps({"version": 1, "rooms": rows}))
    store = RoomStore(path)
    assert {r.id: r.max_messages for r in store.list()} == {"r8": 8, "r15": 15, "r30": 15, "r60": 60}
    assert store.update("r30", max_messages=30).max_messages == 30
    assert RoomStore(path).get("r30").max_messages == 30
    assert store.update("r8", max_messages=8).max_messages == 15


def test_local_members_have_no_turn_limit(monkeypatch):
    scripts, reviewer = _long_job(40)
    session, _ = _session(monkeypatch, scripts, reviewer, Project(), cap=15)
    out = session.run("@Echo write the whole thing")
    assert out["outcome"]["summary"] == "All parts written. Checked by Echo: read counter.py." and len(out["messages"]) > 40


def test_paid_members_stop_exactly_at_their_limit_and_local_turns_do_not_count(monkeypatch):
    scripts, reviewer = _long_job(40)
    _paid(monkeypatch, "forge")
    session, _ = _session(monkeypatch, scripts, reviewer, Project(), cap=15)
    out = session.run("@Echo write the whole thing")
    assert out["outcome"]["status"] == "stopped"
    assert out["outcome"]["reason"] == (
        "this group's paid-model limit is used up (15 turns per message). You can change it under Members at the top of the "
        "chat. Continue goes on with the open tasks. Still open: write the next part")
    assert sum(m["agent_id"] == "forge" for m in out["messages"]) == 15 and len(out["messages"]) == 18


@pytest.mark.parametrize("cap, line", [
    (16, "Checked by Echo: read counter.py."),
    (15, "Not checked by a second agent: the turn limit for paid members was used up.")])
def test_a_paid_check_counts_toward_the_limit(monkeypatch, cap, line):
    """13 turns of work, a view and the decision; the look at the work is the 16th paid turn. The local member makes the
    short checks after each round and writes the closing message, so neither costs anything."""
    scripts, reviewer = _long_job(12)
    scripts["scout"].turns.append(ModelTurn(content="All parts are written."))
    _paid(monkeypatch, "echo", "forge")
    session, _ = _session(monkeypatch, scripts, reviewer, Project(), cap=cap)
    asked = []
    monkeypatch.setattr(lean_runtime.LeanSession, "_review_client", lambda self, persona: asked.append(persona.id) or reviewer)
    out = session.run("@Echo write the whole thing")
    assert out["outcome"]["summary"] == f"All parts written. {line}"
    assert sum(m["agent_id"] != "scout" for m in out["messages"]) == cap and out["messages"][-1]["agent_id"] == "scout"
    assert set(asked) == {"scout"}


def test_with_only_paid_members_every_paid_call_counts_and_continue_keeps_the_open_task(monkeypatch):
    """3 views and the decision, then a turn and a short check per round: 16 is used up after round 6. "Continue", as the
    button sends it, goes straight on with the same goal and task: no new discussion, no new plan."""
    scripts, reviewer = _long_job(8)
    _paid(monkeypatch, "echo", "scout", "forge")
    project = Project()
    session, _ = _session(monkeypatch, scripts, reviewer, project, cap=16)
    out = session.run("@Echo write the whole thing")
    assert out["outcome"]["status"] == "stopped" and "paid-model limit" in out["outcome"]["reason"]
    assert len(out["messages"]) + len(reviewer.prompts) == 16
    left = session.job.open_subtasks()
    assert [(t.owner, t.task) for t in left] == [("Glados", "write the next part")]

    again, _ = _session(monkeypatch, scripts, reviewer, project, cap=16)
    again.session_id, again.room = session.session_id, session.room
    before = len(scripts["forge"].calls)
    done = again.run("@Glados continue where you left off.")
    assert done["messages"][0]["agent_id"] == "forge" and again.job.goal == "@Echo write the whole thing"
    first = str(scripts["forge"].calls[before][-1]["content"])
    assert f"your task ({left[0].id}): write the next part" in first and "@Echo write the whole thing" in first
    assert done["outcome"] == {"status": "done", "summary": "All parts written. Checked by Echo: read counter.py."}
    assert not scripts["forge"].turns and not reviewer.verdicts  # the work done before was not done again
