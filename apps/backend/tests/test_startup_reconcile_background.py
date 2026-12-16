"""Backend restart and background processes (issue #421).

A background process (a dev server) must not lock the project terminal after a restart:
gone -> ended_unseen (not held, never success, Echo told to re-check); the very same process
still alive -> background; a reused pid -> ended_unseen; an old record with no identity and a
live pid -> unknown (cannot confirm); a write cut off midway (intent) -> unknown.
"""
import json
import time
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
    # an unrelated work doing a write in the project does not clear it
    ledger = store.coordination
    other = ledger.create(objective="Other", agent_id="echo", project_id="proj", tools=["terminal"])
    octx = ledger.claim(other["id"])
    a = ledger.action_intent(octx, "o", "terminal", {"command": "ls"}, read_only=False)
    ledger.action_result(a, ok=True, outcome="ok")
    assert ledger.recheck_notes(work_id) != ""
    # the same work, after reading the note, re-checking on the same resource does
    ledger.finish(octx, status="completed")
    other_notes = ledger.recheck_notes(other["id"], acknowledge=True)
    assert "npm run dev" in other_notes
    # a second action in the acknowledging work, after the restart, clears it
    ledger2 = StateStore(tmp_path).coordination
    ctx2 = ledger2.claim(ledger2.create(objective="Re-check", agent_id="echo", project_id="proj", tools=["terminal"])["id"])
    ledger2.recheck_notes(ctx2.work_id, acknowledge=True)
    b = ledger2.action_intent(ctx2, "chk", "terminal", {"command": "tail log"}, read_only=False)
    ledger2.action_result(b, ok=True, outcome="ok")
    assert ledger2.recheck_notes(work_id) == ""


def test_activity_shows_ended_unseen_in_plain_words(tmp_path, monkeypatch):
    from agent import attention
    child = _child()
    _start_background(tmp_path, pid=child.pid)
    _stop(child)
    store = StateStore(tmp_path)
    monkeypatch.setattr("agent.state.get_state_store", lambda: store)
    titles = [i.title for i in attention._work()]
    assert "A background process ended while Echo was restarting" in titles


# ---- the real terminal launch path (bubblewrap runs as a local process: the backend holds its launcher's pid)
import time
from pathlib import Path
from agent.lean import linux_sandbox
from agent.lean import terminal as term

live = pytest.mark.skipif(not linux_sandbox.available()[0], reason="bubblewrap can't create a sandbox on this machine")


def _launch_real(tmp_path, proc_id, *, sandboxed):
    log, err = tmp_path / f"{proc_id}.log", tmp_path / f"{proc_id}.err"
    popen = term._host_launch("sleep 60", tmp_path, log, err, "",
                              confine=[tmp_path] if sandboxed else None)
    term._PROCESSES[proc_id] = term.BackgroundProcess(id=proc_id, command="sleep 60", cwd=str(tmp_path), mode="host",
                                                      log_path=log, err_path=err, popen=popen)
    return popen


def _record_real(tmp_path, proc_id):
    store = StateStore(tmp_path)
    ledger = store.coordination
    row = ledger.create(objective="Run the dev server", agent_id="echo", project_id="proj", tools=["terminal"])
    ctx = ledger.claim(row["id"])
    action = ledger.action_intent(ctx, "call", "terminal", {"command": "sleep 60"}, read_only=False)
    # no pid in the effect, as the real terminal result: only the process id
    ledger.action_result(action, ok=True, outcome="ok", effects=[{"kind": "process", "running": proc_id, "command": "sleep 60"}])
    ledger.finish(ctx, status="completed", verification="observed")
    return action


@pytest.mark.parametrize("sandboxed", [False, pytest.param(True, marks=live)])
def test_real_terminal_background_gone_after_restart(tmp_path, sandboxed):
    popen = _launch_real(tmp_path, "rp1", sandboxed=sandboxed)
    try:
        action = _record_real(tmp_path, "rp1")
        assert _row(tmp_path, action)[0]["process_identity"]["pid"] == popen.pid
        term._kill_group(popen)
        popen.wait()
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "ended_unseen"
        assert not _blocked_by(tmp_path)
    finally:
        term._PROCESSES.pop("rp1", None)
        if popen.poll() is None:
            term._kill_group(popen)
            popen.wait()


@pytest.mark.parametrize("sandboxed", [False, pytest.param(True, marks=live)])
def test_real_terminal_background_alive_after_restart_stays_background(tmp_path, sandboxed):
    popen = _launch_real(tmp_path, "rp2", sandboxed=sandboxed)
    try:
        action = _record_real(tmp_path, "rp2")
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "background"
        assert "still running" in _blocked_by(tmp_path)
    finally:
        term._PROCESSES.pop("rp2", None)
        term._kill_group(popen)
        popen.wait()


# ---- review r1 (b53fa39) ----
import os
import textwrap


def _another_work_writes(tmp_path, command="touch x", project="proj"):
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Other", agent_id="echo", project_id=project, tools=["terminal", "file_write"])
    ctx = ledger.claim(row["id"])
    ledger.action_intent(ctx, "o1", "terminal", {"command": command}, read_only=False)
    return ledger


def test_process_alive_at_restart_that_dies_later_is_ended_unseen_never_completed(tmp_path):
    child = _child()
    _, work_id, action = _start_background(tmp_path, pid=child.pid)
    StateStore(tmp_path)  # restart: same process, stays background
    assert _row(tmp_path, action)[0]["status"] == "background"
    _stop(child)
    ledger = _another_work_writes(tmp_path)  # its death is noticed by the next write
    stored, _ = _row(tmp_path, action)
    assert stored["status"] == "ended_unseen" and stored["recheck_pending"]
    assert not stored.get("process_receipt")
    ctx = coordination.WorkContext(ledger, work_id, "a-later-attempt", "owner", "echo")
    assert ledger.previous_effect(ctx, "terminal", {"command": "npm run dev"}) is None
    assert "result was not seen" in ledger.recheck_notes(work_id)


def test_ended_unseen_never_blocks_a_rerun_via_previous_effect(tmp_path):
    child = _child()
    _, work_id, action = _start_background(tmp_path, pid=child.pid)
    _stop(child)
    ledger = StateStore(tmp_path).coordination
    ctx = coordination.WorkContext(ledger, work_id, "a-later-attempt", "owner", "echo")
    assert ledger.previous_effect(ctx, "terminal", {"command": "npm run dev"}) is None


def test_identity_records_the_pid_namespace(tmp_path):
    child = _child()
    try:
        assert coordination.process_identity(child.pid)["ns"] == os.stat("/proc/self/ns/pid").st_ino
    finally:
        _stop(child)


def test_unreadable_proc_or_other_namespace_is_unsure_not_gone(tmp_path, monkeypatch):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        monkeypatch.setattr(coordination, "_pid_namespace", lambda: 424242)
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "unknown"
        assert "outcome is unknown" in _blocked_by(tmp_path)
    finally:
        _stop(child)


def test_proc_unreadable_is_unsure_not_gone(tmp_path, monkeypatch):
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        monkeypatch.setattr(coordination, "_proc_start_time", lambda pid: None)
        StateStore(tmp_path)
        assert _row(tmp_path, action)[0]["status"] == "unknown"
        assert coordination._process_running({"process_identity": _row(tmp_path, action)[0]["process_identity"]})  # live check: cannot confirm, assume running
    finally:
        _stop(child)


def test_real_other_pid_namespace_is_unsure(tmp_path):
    """The reviewer's probe: the same ledger opened inside `unshare -p --mount-proc`."""
    child = _child()
    try:
        _, work_id, action = _start_background(tmp_path, pid=child.pid)
        script = textwrap.dedent("""
            import sys, json
            sys.path.insert(0, ".")
            from agent.state import StateStore
            StateStore(sys.argv[1])
            print(json.load(open(sys.argv[1] + "/coordination.json"))["actions"][sys.argv[2]]["status"])
        """)
        result = subprocess.run(["unshare", "-r", "-p", "-f", "--mount-proc", sys.executable, "-c", script, str(tmp_path), action],
                                capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            pytest.skip("cannot create a pid namespace here: " + result.stderr[:100])
        assert result.stdout.strip() == "unknown"
    finally:
        _stop(child)


def test_pidless_background_record_stays_unknown(tmp_path):
    _, work_id, action = _start_background(tmp_path)  # no pid known (docker or old record)
    StateStore(tmp_path)
    assert _row(tmp_path, action)[0]["status"] == "unknown"


def test_zombie_is_not_a_live_process():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        for _ in range(100):
            if open(f"/proc/{child.pid}/stat").read().rsplit(")", 1)[-1].split()[0] == "Z":
                break
            import time as _t
            _t.sleep(0.05)
        assert coordination._proc_start_time(child.pid) is None
    finally:
        child.wait()


def _gone_background(tmp_path, project="proj"):
    child = _child()
    _, work_id, action = _start_background(tmp_path, pid=child.pid, project=project)
    _stop(child)
    return StateStore(tmp_path).coordination, work_id, action


def test_every_new_chat_in_the_project_gets_the_note_naming_the_command(tmp_path):
    ledger, work_id, action = _gone_background(tmp_path)
    notes = ledger.recheck_notes_for_project("proj", session_id="brand-new-chat")
    assert "npm run dev" in notes and "result was not seen" in notes
    assert "may be incomplete" in notes
    assert ledger.recheck_notes_for_project("another-project", session_id="x") == ""


def test_unrelated_write_does_not_clear_the_note_but_a_terminal_recheck_does(tmp_path):
    ledger, work_id, action = _gone_background(tmp_path)
    row = ledger.create(objective="Edit", agent_id="echo", project_id="proj", session_id="s1", tools=["terminal", "file_write"])
    ctx = ledger.claim(row["id"])
    ledger.recheck_notes(row["id"], acknowledge=True)
    w = ledger.action_intent(ctx, "w", "file_write", {"path": "README.md"}, read_only=False)
    ledger.action_result(w, ok=True, outcome="ok")
    assert _row(tmp_path, action)[0]["recheck_pending"]  # P3: README.md must not clear it
    t = ledger.action_intent(ctx, "t", "terminal", {"command": "tail dev.log"}, read_only=False)
    ledger.action_result(t, ok=True, outcome="ok")
    assert not _row(tmp_path, action)[0]["recheck_pending"]


def test_owner_can_dismiss_the_note(tmp_path):
    ledger, work_id, action = _gone_background(tmp_path)
    ledger.dismiss_recheck(action)
    assert not _row(tmp_path, action)[0]["recheck_pending"]
    assert ledger.recheck_notes_for_project("proj", session_id="x") == ""


def test_prune_keeps_work_with_a_pending_note(tmp_path):
    ledger, work_id, action = _gone_background(tmp_path)
    ledger.prune(keep_days=30, now=time.time() + 90 * 86400)
    assert ledger.get(work_id)["id"] == work_id
