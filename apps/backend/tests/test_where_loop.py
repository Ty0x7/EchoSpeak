"""Where commands ran, through the real loop (cs/where-commands-run): tool_end carries `where`; a fallback is announced."""
import json
import threading

import pytest

from agent.lean import linux_sandbox, personas
from agent.lean import terminal as term
from agent.lean import toolbox as tb
from agent.lean.loop import LeanTurn
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import Toolbox


class _Client:
    def __init__(self, steps):
        self.steps = list(steps)

    def stream_turn(self, messages, **_):
        return self.steps.pop(0)

    def close(self):
        pass


def _run(project, args, session, monkeypatch, *, mode, calls=1):
    from config import config

    for flag in {f for flags in tb.NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, str(flag).lower(), True, raising=False)
    monkeypatch.setenv("LEAN_APPROVAL_MODE", "autonomous")   # a command on this PC must not wait for a click here
    monkeypatch.setattr(term, "resolved_mode", mode if callable(mode) else (lambda: mode))
    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(linux_sandbox, "available", lambda: (True, ""))
    monkeypatch.setattr(linux_sandbox, "wrap", lambda argv, **_: argv)   # no real bwrap needed to prove the label
    monkeypatch.setattr(linux_sandbox, "sandbox_env", lambda env: env)
    events = []
    box = Toolbox(toolsets=["terminal"], extra_tools=term.Terminal(str(project)).tools(), session_id=session, project_root=str(project))
    turn = LeanTurn(client=_Client([*[ModelTurn(tool_calls=[ToolCall(f"a{i}", "terminal", json.dumps(args))]) for i in range(calls)],
                                    ModelTurn(content="ok")]),
                    persona=personas.AgentPersona(id="echo", name="Echo"), system_prompt="system", history=[], toolbox=box,
                    session_id=session, request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.run("go")
    return [e for e in events if e["type"] == "tool_end"], events


def _stop_all():
    for p in list(term._PROCESSES.values()):
        if p.popen is not None and p.popen.poll() is None:
            term._stop(p)
            p.popen.wait()
    term._PROCESSES.clear()


@pytest.mark.parametrize("mode, where", [("bwrap", "in sandbox"), ("host", "on this PC")])
def test_real_loop_tool_end_says_where_a_command_ran(tmp_path, monkeypatch, mode, where):
    ends, _ = _run(tmp_path, {"command": "echo hi"}, "w1", monkeypatch, mode=mode)
    assert [e["where"] for e in ends] == [where]


def test_real_loop_background_command_under_bwrap_is_in_sandbox_never_on_this_pc(tmp_path, monkeypatch):
    try:
        ends, _ = _run(tmp_path, {"command": "sleep 5", "background": True, "wait_seconds": 1}, "w2", monkeypatch, mode="bwrap")
        assert "started in the background" in ends[0]["output"] or "still running" in ends[0]["output"]
        assert [e["where"] for e in ends] == ["in sandbox"]
        assert next(iter(term._PROCESSES.values())).mode == "host"   # launcher mode: the label must not come from it
    finally:
        _stop_all()


def test_fallback_seen_mid_run_is_announced_once(tmp_path, monkeypatch):
    seen = {"n": 0}

    def resolved():   # bwrap while the run starts and for its first step, host from then on
        seen["n"] += 1
        return "bwrap" if seen["n"] <= 2 else "host"

    from loguru import logger
    logs = []
    sink = logger.add(lambda m: logs.append(str(m)), level="WARNING")
    try:
        _, events = _run(tmp_path, {"command": "echo hi"}, "w3", monkeypatch, mode=resolved, calls=3)
    finally:
        logger.remove(sink)
    notes = [e for e in events if e["type"] == "answer_note" and e.get("check") == "sandbox_fallback"]
    assert len(notes) == 1 and notes[0]["note"].startswith("The sandbox stopped working during this turn")
    assert "nothing runs on this PC" in notes[0]["note"] and "refused" in notes[0]["note"]
    assert "run on this PC" not in notes[0]["note"].replace("nothing runs on this PC", "")
    stopped = [line for line in logs if "sandbox stopped working" in line]
    assert len(stopped) == 1 and "nothing runs on this PC" in stopped[0]
    first_step = next(i for i, e in enumerate(events) if e["type"] == "step_start")
    assert events.index(notes[0]) > first_step   # said at a later step, not at the start of the run
