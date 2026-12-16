"""Backend restart and background processes (issue #421).

A background process (a dev server) must not lock the project terminal after a restart:
gone -> ended_unseen (not held, never success, Echo told to re-check); the very same process
still alive -> background; a reused pid -> ended_unseen; an old record with no identity and a
live pid -> unknown (cannot confirm); a write cut off midway (intent) -> unknown.
"""
import json
import subprocess
import sys

import pytest

from agent import coordination
from agent.state import StateStore


def _start_background(tmp_path, *, identity=True, pid=None, project="proj"):
    store = StateStore(tmp_path)
    ledger = store.coordination
    row = ledger.create(objective="Run the dev server", agent_id="echo", project_id=project,
                        tools=["terminal", "file_write", "work_status"])
    ctx = ledger.claim(row["id"])
    action = ledger.action_intent(ctx, "call", "terminal", {"command": "npm run dev"}, read_only=False)
    effects = [{"kind": "process", "running": "proc1", "command": "npm run dev"}]
    if pid is not None:
        effects[0]["pid"] = pid
    ledger.action_result(action, ok=True, outcome="ok", effects=effects)
    ledger.finish(ctx, status="completed", verification="observed")
    return ledger, row["id"], action


def _row(tmp_path, action_id):
    data = json.loads((tmp_path / "coordination.json").read_text())
    return data["actions"][action_id], data


def _child():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


def _stop(child):
    child.kill()
    child.wait()


def _blocked_by(tmp_path, project="proj"):
    """Whether a new write in the project is refused."""
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Next", agent_id="echo", project_id=project, tools=["terminal"])
    ctx = ledger.claim(row["id"])
    try:
        ledger.action_intent(ctx, "next", "terminal", {"command": "ls"}, read_only=False)
    except PermissionError as exc:
        return str(exc)
    return ""


def test_gone_background_process_is_ended_unseen_not_held_not_success(tmp_path):
    child = _child()
    _, work_id, action = _start_background(tmp_path, pid=child.pid)
    _stop(child)
    restarted = StateStore(tmp_path).coordination
    stored, _ = _row(tmp_path, action)
    assert stored["status"] == "ended_unseen"
    work = restarted.get(work_id)
    assert work["status"] == "completed"
    assert work["verification"] == "unverified"  # never success because of it
    assert not _blocked_by(tmp_path)
    notes = restarted.recheck_notes(work_id)
    assert "ended while Echo was restarting" in notes and "result was not seen" in notes


def test_same_process_alive_stays_background(tmp_path):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        StateStore(tmp_path)
        stored, _ = _row(tmp_path, action)
        assert stored["status"] == "background"
        assert "still running" in _blocked_by(tmp_path)  # another task's server still holds it
    finally:
        _stop(child)


def test_reused_pid_with_other_start_time_is_ended_unseen(tmp_path, monkeypatch):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        real = coordination._proc_start_time
        monkeypatch.setattr(coordination, "_proc_start_time", lambda pid: (real(pid) or 0) + 12345)
        StateStore(tmp_path)
        stored, _ = _row(tmp_path, action)
        assert stored["status"] == "ended_unseen"
    finally:
        _stop(child)


def test_reused_pid_after_reboot_is_ended_unseen(tmp_path, monkeypatch):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        monkeypatch.setattr(coordination, "_boot_id", lambda: "another-boot")
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "ended_unseen"
    finally:
        _stop(child)


def test_live_check_uses_identity(tmp_path, monkeypatch):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        stored, _ = _row(tmp_path, action)
        assert coordination._process_running(stored)
        real = coordination._proc_start_time
        monkeypatch.setattr(coordination, "_proc_start_time", lambda pid: (real(pid) or 0) + 1)
        assert not coordination._process_running(stored)
    finally:
        _stop(child)


def test_old_record_without_identity_and_live_pid_stays_unknown_and_held(tmp_path):
    child = _child()
    try:
        ledger, work_id, action = _start_background(tmp_path)
        path = tmp_path / "coordination.json"
        data = json.loads(path.read_text())
        data["actions"][action]["effects"][0]["pid"] = child.pid
        data["actions"][action].pop("process_identity", None)
        path.write_text(json.dumps(data))
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "unknown"
        assert "outcome is unknown" in _blocked_by(tmp_path)
    finally:
        _stop(child)


def test_old_record_without_identity_and_gone_pid_is_ended_unseen(tmp_path):
    child = _child()
    pid = child.pid
    _stop(child)
    _, work_id, action = _start_background(tmp_path)
    path = tmp_path / "coordination.json"
    data = json.loads(path.read_text())
    data["actions"][action]["effects"][0]["pid"] = pid
    data["actions"][action].pop("process_identity", None)
    path.write_text(json.dumps(data))
    StateStore(tmp_path)
    assert _row(tmp_path, action)[0]["status"] == "ended_unseen"


def test_intent_write_still_becomes_unknown_and_held(tmp_path):
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Write", agent_id="echo", project_id="proj", tools=["file_write"])
    ctx = ledger.claim(row["id"])
    action = ledger.action_intent(ctx, "call", "file_write", {"path": str(tmp_path / "x")}, read_only=False)
    restarted = StateStore(tmp_path).coordination
    assert _row(tmp_path, action)[0]["status"] == "unknown"
    assert restarted.get(row["id"])["status"] == "unknown"
    assert "outcome is unknown" in _blocked_by(tmp_path)


def test_work_status_tool_tells_echo_to_recheck(tmp_path):
    child = _child()
    _, work_id, action = _start_background(tmp_path, pid=child.pid)
    _stop(child)
    store = StateStore(tmp_path)
    text = store.coordination.recheck_notes(work_id)
    assert "npm run dev" in text and "check" in text.lower()
    # a later successful action on the same work or project clears the note
    ledger = store.coordination
    row = ledger.create(objective="Check", agent_id="echo", project_id="proj", tools=["terminal"])
    ctx = ledger.claim(row["id"])
    a = ledger.action_intent(ctx, "chk", "terminal", {"command": "ls"}, read_only=False)
    ledger.action_result(a, ok=True, outcome="ok")
    assert ledger.recheck_notes(work_id) == ""


def test_activity_shows_ended_unseen_in_plain_words(tmp_path, monkeypatch):
    from agent import attention
    child = _child()
    _start_background(tmp_path, pid=child.pid)
    _stop(child)
    store = StateStore(tmp_path)
    monkeypatch.setattr("agent.state.get_state_store", lambda: store)
    titles = [i.title for i in attention._work()]
    assert "A background process ended while Echo was restarting" in titles
