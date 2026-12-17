"""Echo clears its own locks inside the sandbox (owner's rule, 16 December 2026): items 1 and 2.

1. A sandboxed command that ends `unknown` (timeout, tool error) is checked by the harness: the process recorded at
   launch (pid + start time + boot id + pid namespace) must be gone and nothing may be left in its group; what the
   check found is recorded and the project lock is free. Anything it cannot confirm stays held.
2. A dev server Echo started in an earlier message of the same chat no longer blocks that chat's next writes;
   other chats are still blocked.
"""
import json
import os
import subprocess
import sys
import threading

import pytest

from agent import coordination
from agent.state import StateStore


def _ledger(tmp_path):
    return StateStore(tmp_path).coordination


def _child(code="print('building', flush=True); import time; time.sleep(60)"):
    return subprocess.Popen([sys.executable, "-c", code], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _end(child):
    try:
        os.killpg(child.pid, 9)
    except OSError:
        pass
    child.wait()


def _unknown_command(ledger, *, where="bwrap", project="proj", session="chat-a", tool="terminal",
                     kill=True, log_text="", launch=True, network=False):
    """A sandboxed command whose call ended with an error and left its outcome unknown."""
    row = ledger.create(objective="Build", agent_id="echo", project_id=project, session_id=session,
                        tools=["terminal", "file_write", "process_start"])
    ctx = ledger.claim(row["id"], session_id=session)
    from agent.coordination import launch_scope, note_launch
    action = ledger.action_intent(ctx, "call", tool, {"command": "npm run build"}, read_only=False)
    child = _child()
    log = None
    if log_text:
        from agent.lean.terminal import _PROC_DIR
        _PROC_DIR.mkdir(parents=True, exist_ok=True)
        log = _PROC_DIR / "ab12cd34.log"
        log.write_text(log_text)
    launched = []
    with launch_scope(launched):
        if launch:
            note_launch(child.pid, where=where, command="npm run build", log=log or "", err="", network=network)
    if kill:
        _end(child)
    ledger.action_result(action, ok=False, outcome="interrupted", launched=launched)
    ledger.finish(ctx, status="failed")
    return child, action, log


def _next_write(ledger, project="proj", session="chat-a", tool="file_write"):
    row = ledger.create(objective="Next", agent_id="echo", project_id=project, session_id=session, tools=[tool, "terminal"])
    ctx = ledger.claim(row["id"], session_id=session)
    return ledger.action_intent(ctx, "next", tool, {"path": "a.txt"}, read_only=False)


def _action(tmp_path, action_id):
    return json.loads((tmp_path / "coordination.json").read_text())["actions"][action_id]


# ── item 1 ────────────────────────────────────────────────────────────────

def test_a_sandboxed_command_that_ended_unknown_is_checked_and_the_lock_is_freed(tmp_path):
    ledger = _ledger(tmp_path)
    child, action, log = _unknown_command(ledger, log_text="compiling...\nERROR: out of disk\n")
    try:
        assert _action(tmp_path, action)["status"] == "unknown"   # the lock exists until it is checked
        assert _next_write(ledger)                                # before: PermissionError "outcome is unknown"
        stored = _action(tmp_path, action)
        assert stored["status"] == "reconciled" and stored["reconciled_by"] == "harness"
        assert "Echo checked" in stored["reconciliation"] and "has exited" in stored["reconciliation"]
        assert "out of disk" in stored["reconciliation"]          # what it found: the log's end
        shown = ledger.checked_results()                          # visible in Activity, like "Echo checked …"
        assert shown and shown[0]["id"] == action and "Echo checked" in shown[0]["reason"]
        assert shown[0]["command"] == "npm run build"
    finally:
        if log:
            log.unlink(missing_ok=True)


def test_a_command_still_running_stays_held(tmp_path):
    ledger = _ledger(tmp_path)
    child, action, _ = _unknown_command(ledger, kill=False)
    try:
        with pytest.raises(PermissionError, match="outcome is unknown"):
            _next_write(ledger)
        assert _action(tmp_path, action)["status"] == "unknown"
    finally:
        _end(child)


def test_a_child_left_in_the_group_keeps_it_held(tmp_path):
    ledger = _ledger(tmp_path)
    row = ledger.create(objective="Build", agent_id="echo", project_id="proj", session_id="chat-a", tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id="chat-a")
    action = ledger.action_intent(ctx, "call", "terminal", {"command": "x"}, read_only=False)
    from agent.coordination import launch_scope, note_launch
    # The leader exits at once; its child (same group) keeps running.
    leader = subprocess.Popen([sys.executable, "-c",
                               "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "],
                              start_new_session=True)
    launched = []
    with launch_scope(launched):
        note_launch(leader.pid, where="bwrap", command="x", network=False)
    leader.wait()
    try:
        ledger.action_result(action, ok=False, outcome="interrupted", launched=launched)
        with pytest.raises(PermissionError, match="outcome is unknown"):
            _next_write(ledger)
    finally:
        try:
            os.killpg(leader.pid, 9)
        except OSError:
            pass


@pytest.mark.parametrize("where, tool, launch", [
    ("host", "terminal", True),        # on this PC: leaves the sandbox, the owner decides
    ("bwrap", "file_write", True),     # an interrupted file write: never self-cleared
    ("bwrap", "terminal", False),      # nothing was recorded at launch: no proof, the model's say-so is not enough
])
def test_what_it_cannot_confirm_stays_held(tmp_path, where, tool, launch):
    ledger = _ledger(tmp_path)
    child, action, _ = _unknown_command(ledger, where=where, tool=tool, launch=launch)
    with pytest.raises(PermissionError, match="outcome is unknown"):
        _next_write(ledger)
    assert _action(tmp_path, action)["status"] == "unknown"


def test_a_pid_with_another_start_time_is_not_the_command_and_stays_held_while_its_group_lives(tmp_path):
    """Pid reuse: same pid, different start time. The recorded identity is then 'gone' (that process ended), but
    something alive still sits in the group, so nothing is cleared."""
    ledger = _ledger(tmp_path)
    child, action, _ = _unknown_command(ledger, kill=False)
    try:
        data = json.loads((tmp_path / "coordination.json").read_text())
        identity = data["actions"][action]["launched"][0]["identity"]
        assert coordination._identity_state(identity) == "same"
        identity["start"] += 1
        assert coordination._identity_state(identity) == "gone"
        (tmp_path / "coordination.json").write_text(json.dumps(data))
        with pytest.raises(PermissionError, match="outcome is unknown"):
            _next_write(ledger)
    finally:
        _end(child)


def test_another_boot_or_namespace_stays_held(tmp_path):
    ledger = _ledger(tmp_path)
    child, action, _ = _unknown_command(ledger)
    data = json.loads((tmp_path / "coordination.json").read_text())
    data["actions"][action]["launched"][0]["identity"].update(boot="another-boot", ns=-1)
    (tmp_path / "coordination.json").write_text(json.dumps(data))
    with pytest.raises(PermissionError, match="outcome is unknown"):
        _next_write(ledger)


@pytest.mark.parametrize("network", [True, None])
def test_a_command_with_network_or_unknown_network_stays_held(tmp_path, network):
    """It could have sent data out (policy.is_external_action): the owner decides."""
    ledger = _ledger(tmp_path)
    child, action, _ = _unknown_command(ledger, network=network)
    with pytest.raises(PermissionError, match="outcome is unknown"):
        _next_write(ledger)
    assert _action(tmp_path, action)["status"] == "unknown"


def test_the_terminal_records_the_network_state_it_launched_with(tmp_path, monkeypatch):
    from agent.coordination import launch_scope
    from agent.lean import terminal
    seen = []
    for want in (True, False):
        monkeypatch.setattr(terminal, "_host_launch", lambda *a, **k: _child("pass"))
        launched = []
        with launch_scope(launched):
            launch = terminal.Terminal(str(tmp_path))._launch("echo hi", tmp_path, 5, "bwrap", network=want)
        seen.append((want, launched[0]["network"]))
    assert seen == [(True, True), (False, False)]


def test_more_launches_than_fit_stay_held(tmp_path):
    ledger = _ledger(tmp_path)
    row = ledger.create(objective="Build", agent_id="echo", project_id="proj", session_id="chat-a", tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id="chat-a")
    action = ledger.action_intent(ctx, "call", "terminal", {"command": "x"}, read_only=False)
    from agent.coordination import launch_scope, note_launch
    launched = []
    children = [_child() for _ in range(9)]
    with launch_scope(launched):
        for child in children:
            note_launch(child.pid, where="bwrap", command="x", network=False)
    for child in children:
        _end(child)   # all nine are gone, all eight recorded identities say so: only the overflow keeps it held
    assert any(item.get("overflow") for item in launched)
    ledger.action_result(action, ok=False, outcome="interrupted", launched=launched)
    with pytest.raises(PermissionError, match="outcome is unknown"):
        _next_write(ledger)


def test_the_note_says_which_files_may_be_half_written(tmp_path):
    ledger = _ledger(tmp_path)
    row = ledger.create(objective="Build", agent_id="echo", project_id="proj", session_id="chat-a", tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id="chat-a")
    action = ledger.action_intent(ctx, "call", "terminal", {"command": "x"}, read_only=False)
    from agent.coordination import launch_scope, note_launch
    launched = []
    child = _child()
    with launch_scope(launched):
        note_launch(child.pid, where="bwrap", command="cat > notes.txt", network=False)
    _end(child)
    ledger.action_result(action, ok=False, outcome="interrupted", launched=launched)
    assert _next_write(ledger)
    assert "half-written" in _action(tmp_path, action)["reconciliation"] and "notes.txt" in _action(tmp_path, action)["reconciliation"]


def test_the_real_loop_records_the_launch_when_the_tool_errors(tmp_path, monkeypatch):
    """Through LeanTurn: a `terminal` call starts a sandboxed process and the tool then raises; the next message's
    write is not held."""
    from agent.coordination import note_launch
    from agent.lean import loop, personas
    from agent.lean.provider import ModelTurn, ToolCall
    from agent.lean.toolbox import NativeTool, Toolbox
    from tests.test_native_agent_lifecycle import Client
    from config import config
    for switch in ("enable_system_actions", "allow_terminal_commands", "allow_file_write"):
        monkeypatch.setattr(config, switch, True)

    ledger = _ledger(tmp_path)
    row = ledger.create(objective="Build", agent_id="echo", project_id="proj", session_id="chat-a", tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id="chat-a")
    started = []

    def terminal(args):
        child = _child("import time; time.sleep(0.5)")
        started.append(child)
        note_launch(child.pid, where="bwrap", command="npm run build", network=False)
        child.wait()
        raise RuntimeError("the connection to the sandbox was lost")

    box = Toolbox(toolsets=["none"])
    box.native["terminal"] = NativeTool("terminal", "run", {"type": "object", "properties": {}}, terminal)
    client = Client([ModelTurn(tool_calls=[ToolCall("t1", "terminal", "{}")]), ModelTurn(content="It failed.")])
    turn = loop.LeanTurn(client=client, persona=personas.AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                         toolbox=box, session_id="chat-a", request_id="r", execution_id="e", emit=lambda _: None,
                         cancel=threading.Event(), persist_tool_runs=False)
    turn.work_context = ctx
    turn.run("build it")
    assert started
    stored = [a for a in json.loads((tmp_path / "coordination.json").read_text())["actions"].values()]
    assert stored and stored[0]["status"] == "unknown" and stored[0]["launched"][0]["where"] == "bwrap"
    assert _next_write(ledger)
    assert [a["status"] for a in json.loads((tmp_path / "coordination.json").read_text())["actions"].values()
            if a["tool"] == "terminal"] == ["reconciled"]


# ── item 2 ────────────────────────────────────────────────────────────────

def _dev_server(ledger, session, project="proj"):
    row = ledger.create(objective="Serve", agent_id="echo", project_id=project, session_id=session, tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id=session)
    action = ledger.action_intent(ctx, "serve", "terminal", {"command": "npm run dev"}, read_only=False)
    child = _child()
    ledger.action_result(action, ok=True, outcome="ok",
                         effects=[{"kind": "process", "running": "p1", "pid": child.pid, "command": "npm run dev"}])
    ledger.finish(ctx, status="completed", verification="observed")
    return child


def test_a_dev_server_from_an_earlier_message_of_the_same_chat_does_not_block_the_chat(tmp_path):
    ledger = _ledger(tmp_path)
    server = _dev_server(ledger, "chat-a")
    try:
        assert _next_write(ledger, session="chat-a")             # before: "a process another task started is still running"
    finally:
        _end(server)


def test_the_same_dev_server_still_blocks_another_chat(tmp_path):
    ledger = _ledger(tmp_path)
    server = _dev_server(ledger, "chat-a")
    try:
        with pytest.raises(PermissionError, match="still running"):
            _next_write(ledger, session="chat-b")
    finally:
        _end(server)


def test_a_chat_without_an_id_is_not_treated_as_the_same_chat(tmp_path):
    ledger = _ledger(tmp_path)
    server = _dev_server(ledger, "")
    try:
        with pytest.raises(PermissionError, match="still running"):
            _next_write(ledger, session="")
    finally:
        _end(server)


def test_the_chat_that_started_the_process_counts_not_the_chat_that_made_the_work(tmp_path):
    """A work created in chat-a and resumed from chat-b starts the dev server: chat-b is not blocked by it,
    chat-a (which did not start it) is."""
    ledger = _ledger(tmp_path)
    row = ledger.create(objective="Serve", agent_id="echo", project_id="proj", session_id="chat-a", tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id="chat-b")
    action = ledger.action_intent(ctx, "serve", "terminal", {"command": "npm run dev"}, read_only=False)
    child = _child()
    try:
        ledger.action_result(action, ok=True, outcome="ok",
                             effects=[{"kind": "process", "running": "p1", "pid": child.pid, "command": "npm run dev"}])
        ledger.finish(ctx, status="completed", verification="observed")
        assert _next_write(ledger, session="chat-b")
        with pytest.raises(PermissionError, match="still running"):
            _next_write(ledger, session="chat-a")
    finally:
        _end(child)
