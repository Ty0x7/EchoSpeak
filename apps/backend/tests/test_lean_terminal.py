"""Terminal: commands are never killed at their timeout, servers don't block the
agent, nothing waits for a keyboard, and results say what happened.

Runs real commands with the host backend (bash on Linux/macOS) and the sandbox
launch script under local bash: the same script `docker exec` runs.
"""

from __future__ import annotations

import os
import subprocess
import time
import uuid

import pytest

from agent.lean import terminal as term
from agent.lean.terminal import LAUNCH_SCRIPT, Terminal, failure_hint, interactive_problem, is_long_running, parse_launch, redirect_targets

bash_only = pytest.mark.skipif(os.name == "nt", reason="uses bash; the PowerShell host path has its own tests")


@pytest.fixture
def project(tmp_path, monkeypatch):
    from config import config

    if os.name == "nt":
        pytest.skip("uses bash; the PowerShell host path has its own tests")
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.setattr(config, "terminal_execution_mode", "host", raising=False)
    monkeypatch.setattr(config, "file_tool_root", str(root), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "_PROC_DIR", tmp_path / "procs")
    yield root
    term.stop_all_processes()
    term._PROCESSES.clear()


def _run(root, command: str, **extra) -> str:
    return Terminal(str(root)).run({"command": command, **extra})


def test_output_exit_code_and_stderr_come_back_separately(project):
    out = _run(project, "echo hello; echo careful >&2")
    assert out.startswith("[ok ·") and "hello" in out and "[stderr]\ncareful" in out
    failed = _run(project, "echo partial; exit 3")
    assert failed.startswith("[exit code 3 ·") and "partial" in failed


def test_missing_program_gets_a_hint(project):
    out = _run(project, "definitely-not-a-real-program-xyz --version")
    assert out.startswith("[exit code 127") and "Hint: that program isn't installed on this PC" in out


def test_a_slow_command_moves_to_the_background_instead_of_being_killed(project):
    started = time.perf_counter()
    out = _run(project, "echo started; sleep 2; echo finished > done.txt; echo all done", timeout=1)
    assert time.perf_counter() - started < 1.9
    assert "still running after 1s, so it keeps going in the background" in out and "started" in out
    process_id = out.split("process ", 1)[1].split(" ", 1)[0]
    time.sleep(2.3)
    status = Terminal(str(project)).process_output({"process_id": process_id})
    assert "finished (ok)" in status and "all done" in status
    assert (project / "done.txt").read_text().strip() == "finished"  # the work was not lost


def test_servers_start_in_the_background_without_blocking(project, monkeypatch):
    monkeypatch.setattr(term, "SERVER_WAIT", 1)
    (project / "app.log").write_text("ready\n")
    started = time.perf_counter()
    out = _run(project, "tail -f app.log")
    assert time.perf_counter() - started < 3
    assert "started in the background (it keeps running)" in out and "ready" in out
    process_id = out.split("process ", 1)[1].split(" ", 1)[0]
    assert "still running" in Terminal(str(project)).process_output({"process_id": process_id})
    assert Terminal(str(project)).process_stop({"process_id": process_id}) == f"Stopped process {process_id}."
    assert "finished" in Terminal(str(project)).process_output({"process_id": process_id})


def test_nothing_waits_for_a_keyboard(project):
    started = time.perf_counter()
    out = _run(project, 'read answer; echo "got:[$answer]"', timeout=30)
    assert time.perf_counter() - started < 5 and "got:[]" in out  # stdin is closed, not inherited
    assert _run(project, "vim notes.txt").startswith("Error: not run, because it is a full-screen program")
    assert "npm init -y" in _run(project, "npm init")
    assert "opens an interactive session" in _run(project, "python3")


def test_git_never_opens_an_editor(project):
    git = "git -c user.name=t -c user.email=t@example.com"
    _run(project, f"git init -q . && echo x > a.txt && git add a.txt")
    out = _run(project, f"{git} commit", timeout=20)
    assert out.startswith("[exit code") and "Hint: git commit needs the message" in out


def test_files_overwritten_by_redirection_can_be_undone(project):
    from agent.checkpoints import undo_last_change
    from agent.tools import bind_tool_execution_context, reset_tool_execution_context

    (project / "notes.txt").write_text("original\n")
    token = bind_tool_execution_context({"thread_id": "term-undo", "project_root": str(project)})
    try:
        _run(project, "echo replaced > notes.txt")
    finally:
        reset_tool_execution_context(token)
    assert (project / "notes.txt").read_text() == "replaced\n"
    assert "Successfully reverted" in undo_last_change("term-undo", str(project))
    assert (project / "notes.txt").read_text() == "original\n"


def test_too_many_background_processes_stops_the_new_one(project, monkeypatch):
    monkeypatch.setattr(term, "MAX_BACKGROUND", 0)
    out = _run(project, "sleep 5", timeout=1)
    assert out.startswith("[stopped after 1s") and "already running" in out
    assert "check what it did" in out  # it ran part way: starting it again could repeat that
    assert term._PROCESSES == {}


# ── the sandbox launch script, run by local bash ────────────────────────

def _launch(command: str, wait: int) -> tuple[bool, int, str, str]:
    proc = subprocess.run(["bash", "-c", LAUNCH_SCRIPT, "_", uuid.uuid4().hex[:8], str(wait), command],
                          capture_output=True, text=True, timeout=wait + 10)
    return parse_launch(proc.stdout, proc.stderr)


@bash_only
def test_sandbox_launch_returns_output_exit_code_and_stderr():
    assert _launch("echo hi; echo oops >&2; exit 3", 5) == (True, 3, "hi", "oops")
    assert _launch("read x; echo got:$x", 5) == (True, 0, "got:", "")


@bash_only
def test_sandbox_launch_leaves_slow_commands_running():
    finished, pid, _, _ = _launch("sleep 3", 1)
    assert finished is False and pid > 0
    os.killpg(pid, 15)


# ── classification ──────────────────────────────────────────────────────

@pytest.mark.parametrize("command, expected", [
    ("npm run dev", True), ("pnpm dev", True), ("npx vite", True), ("vite --port 3000", True), ("npx vite build", False),
    ("python -m http.server 8000", True), ("uvicorn app:app --reload", True), ("docker compose up", True),
    ("docker compose up -d", False), ("tsc --watch", True), ("npm run build", False), ("npm test", False),
    ("pytest -q", False), ("Get-Content log.txt -Wait", True),
])
def test_long_running_commands(command, expected):
    assert is_long_running(command) is expected


@pytest.mark.parametrize("command, refused", [
    ("vim a.txt", True), ("less log.txt", True), ("python", True), ("python script.py", False), ("node", True),
    ("npm init", True), ("npm init -y", False), ("git add -p", True), ("git add .", False),
    ("$name = Read-Host 'Name'", True), ("git commit -m 'msg'", False),
])
def test_interactive_commands(command, refused):
    assert bool(interactive_problem(command)) is refused


def test_redirect_targets_and_hints():
    assert redirect_targets('echo hi > out.txt 2> err.log; cat a >> "my notes.md"') == ["out.txt", "my notes.md"]
    assert redirect_targets("Set-Content -Path config.json -Value $x; Get-Date | Out-File today.txt") == ["config.json", "today.txt"]
    assert redirect_targets("make > /dev/null 2>&1; dir > $null") == []
    assert "no &&" in failure_hint(1, "The token '&&' is not a valid statement separator in this version.", "host")
    assert "network=true" in failure_hint(1, "fatal: unable to access: Could not resolve host: github.com", "docker")


@pytest.mark.parametrize("command", [
    'where="host" click 26.2', "where=host; click 26.2", "where='sandbox' npm test",
    "network=true npm install", "network=false npm test", 'network="1" pip install example',
])
def test_routing_options_in_shell_command_are_rejected_before_launch(command, monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "docker")
    terminal = Terminal()
    monkeypatch.setattr(terminal, "_cwd", lambda *_args: pytest.fail("looked up workspace for malformed routing"))
    monkeypatch.setattr(terminal, "_launch", lambda *_args, **_kwargs: pytest.fail("launched malformed routing"))
    out = terminal.run({"command": command})
    assert out.startswith("Error:") and "separate JSON arguments" in out and "Nothing was run" in out
    assert "computer_action" in out


def test_routing_guard_preserves_unrelated_shell_environment_assignments():
    assert term.routing_argument_problem("NETWORK=production npm test") == ""
    assert term.routing_argument_problem("where=build npm test") == ""
    assert term.routing_argument_problem("echo 'where=host'") == ""


def test_gui_command_not_found_points_to_desktop_tools_instead_of_installing():
    hint = failure_hint(127, "bash: line 1: click: command not found", "docker", "click 26.2")
    assert "computer_action" in hint and "Desktop tools" in hint
    assert "network=true" not in hint and "install it" not in hint
    assert "network=true" in failure_hint(127, "foo: command not found", "docker", "foo --version")


def test_explicit_host_argument_preserves_routing_and_requires_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "docker")
    terminal = Terminal()
    args = {"command": "Get-Process", "where": "host"}
    assert terminal.effective_where(args) == "host"
    assert term.approval_for(args) == (True, "this runs directly on your PC, outside the sandbox")
    launched = []
    monkeypatch.setattr(terminal, "_cwd", lambda _raw: (tmp_path, ""))
    monkeypatch.setattr(terminal, "_launch", lambda command, cwd, wait, where, **_kw:
                        launched.append((command, where)) or term.Launch(True, 0, "mock output"))
    assert "this PC" in terminal.run(args)
    assert launched == [("Get-Process", "host")]  # Simulated launch only; no desktop or process access.


def test_host_routing_after_screenshot_cannot_bypass_governed_authorization(monkeypatch):
    import json
    import threading

    from agent.lean import policy
    from agent.lean.loop import LeanTurn
    from agent.lean.personas import AgentPersona
    from agent.lean.provider import ToolCall
    from agent.lean.toolbox import Toolbox

    monkeypatch.setattr(term, "resolved_mode", lambda: "docker")
    monkeypatch.setattr(policy, "_secret_values", lambda: [])
    monkeypatch.setattr(policy, "audit", lambda *_args, **_kwargs: None)
    terminal = Terminal()
    monkeypatch.setattr(terminal, "_launch", lambda *_args, **_kwargs: pytest.fail("host launched without approval"))
    box = Toolbox(toolsets=["none"], session_id="terminal-auth-test")
    box.native = {tool.name: tool for tool in terminal.tools()}
    events, messages = [], []
    turn = LeanTurn(
        client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="test", history=[],
        toolbox=box, session_id="terminal-auth-test", request_id="test", execution_id="test",
        emit=events.append, cancel=threading.Event(), persist_tool_runs=False, interactive=False,
        taint=["take_screenshot"],
    )
    turn._run_tools([ToolCall("host-test", "terminal", json.dumps({"command": "Get-Process", "where": "host"}))],
                    messages, 1, {})
    assert "Blocked by EchoSpeak's safety policy" in messages[-1]["content"]
    assert any(event["type"] == "tool_end" and not event["ok"] for event in events)


def test_docker_destinations_separate_projects_and_network(tmp_path):
    from agent.lean.terminal import DockerSandbox
    a = [(tmp_path / "a", "/work/a")]
    b = [(tmp_path / "b", "/work/b")]
    sandbox = DockerSandbox()
    offline = sandbox.for_workspace(a, network=False)
    assert offline.name == sandbox.for_workspace(a, network=False).name
    assert len({offline.name, sandbox.for_workspace(b, network=False).name,
                sandbox.for_workspace(a, network=True).name}) == 3
    assert offline.network == "none"


def test_process_tools_hide_foreign_session_processes(monkeypatch, tmp_path):
    from agent.lean import terminal as t
    process = t.BackgroundProcess("other-id", "private task", str(tmp_path), "host", tmp_path / "log",
                                  session_id="other-session")
    monkeypatch.setattr(t, "_PROCESSES", {process.id: process})
    monkeypatch.setattr(t, "_owner", lambda: (None, "my-session"))
    terminal = t.Terminal(str(tmp_path))
    for tool in (terminal.process_output, terminal.process_stop):
        for process_id in ("unknown", process.id):
            result = tool({"process_id": process_id})
            assert "no process" in result and "private task" not in result


def test_docker_launch_and_poll_address_the_selected_container(monkeypatch, tmp_path):
    import subprocess
    from agent.lean import terminal as t
    calls = []

    def record(self, args, **kwargs):
        calls.append(args)
        code = 1 if args[0] == "inspect" else 0
        return subprocess.CompletedProcess(args, code, "", "")

    monkeypatch.setattr(t.DockerSandbox, "_run", record)
    monkeypatch.setattr(t.DockerSandbox, "ensure_daemon", lambda self: (True, "ready"))
    monkeypatch.setattr(t.DockerSandbox, "ensure_image", lambda self: "fixture:1")
    manager = t.DockerSandbox()
    plans = [[(tmp_path / key, "/work/" + key)] for key in ("a", "b")]
    sandboxes = [manager.for_workspace(plan, network=False) for plan in plans]
    for sandbox, plan in zip(sandboxes, plans):
        assert sandbox.ensure_container(plan)[0]
        created = calls[-1]
        assert created[created.index("--network") + 1] == "none"
        assert created[created.index("-v") + 1] == f"{plan[0][0]}:{plan[0][1]}"
        assert created[created.index("--name") + 1] == sandbox.name
    for sandbox in reversed(sandboxes):
        sandbox.launch("pwd", "/work", 2, "probe")
        assert calls[-1][3] == sandbox.name
    assert all(c[0] != "rm" for c in calls)
    assert manager.for_workspace(plans[0], network=True, temporary=True).name != manager.for_workspace(
        plans[0], network=True, temporary=True).name


def test_a_background_read_of_a_secrets_file_stays_masked_in_process_output(project, monkeypatch):
    """#327: `tail -f .env` was masked in its first result, but process_output (which takes only a process_id) showed
    the value in clear. The mask is applied as the toolbox applies it, through guard_output."""
    from agent.lean.secret_files import guard_output
    monkeypatch.setattr(term, "SERVER_WAIT", 1)
    token = "sk-live-" + "7f3a9c2e1b4d6f8a0c2e4b6d8f1a3c5e"
    (project / ".env").write_text(f"SECRET_TOKEN={token}\n")
    command = "tail -f .env"
    first = guard_output("terminal", {"command": command}, _run(project, command))
    assert "started in the background" in first and token not in first
    process_id = first.split("process ", 1)[1].split(" ", 1)[0]
    try:
        for _ in range(2):
            later = guard_output("process_output", {"process_id": process_id},
                                 Terminal(str(project)).process_output({"process_id": process_id}))
            assert "still running" in later and "SECRET_TOKEN" in later
            assert token not in later
    finally:
        Terminal(str(project)).process_stop({"process_id": process_id})
    # A process that reads no secrets file is shown as it is.
    (project / "app.log").write_text("ready 42\n")
    out = _run(project, "tail -f app.log")
    pid = out.split("process ", 1)[1].split(" ", 1)[0]
    try:
        assert "ready 42" in guard_output("process_output", {"process_id": pid},
                                          Terminal(str(project)).process_output({"process_id": pid}))
    finally:
        Terminal(str(project)).process_stop({"process_id": pid})


def test_a_command_argument_added_to_process_output_does_not_choose_the_mask(project, monkeypatch):
    """PR #343 review: process_output ignores a `command` argument, but the guard read it, so adding
    {"command": "ls"} showed the secrets file in clear. Through Toolbox.run, as the model's call arrives."""
    from agent.lean.toolbox import Toolbox

    monkeypatch.setattr(term, "SERVER_WAIT", 1)
    token = "sk-live-" + "0d9c8b7a6f5e4d3c2b1a0f9e8d7c6b5a"
    (project / ".env").write_text(f"SECRET_TOKEN={token}\n")
    from agent.lean import toolbox as tb
    from config import config

    for flag in {f for flags in tb.NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, str(flag).lower(), True, raising=False)  # the owner's "run commands" switches
    box = Toolbox(toolsets=["terminal"], extra_tools=Terminal(str(project)).tools(), session_id="t",
                  project_root=str(project))
    first = box.run("terminal", {"command": "tail -f .env"})
    assert "started in the background" in first.output, first.output
    assert token not in first.output
    pid = first.output.split("process ", 1)[1].split(" ", 1)[0]
    try:
        for extra in ({}, {"command": "ls"}, {"cmd": "echo"}):
            out = box.run("process_output", {"process_id": pid, **extra}).output
            assert "still running" in out and token not in out, extra
        missing = box.run("process_output", {"process_id": "nope"}).output
        assert missing == "Error: no process with that process_id in this session."
    finally:
        Terminal(str(project)).process_stop({"process_id": pid})


@pytest.mark.parametrize("setting,resolved,label", [
    ("auto", "bwrap", "Auto → Sandbox (bubblewrap)"),
    ("auto", "docker", "Auto → Sandbox (Docker)"),
    ("auto", "host", "Auto → This PC"),
    ("bwrap", "bwrap", "Sandbox (bubblewrap)"),
    ("docker", "host", "Sandbox (unavailable)"),
    ("host", "host", "This PC"),
])
def test_where_label_is_one_wording(setting, resolved, label):
    assert term.where_label(setting, resolved) == label


def test_terminal_status_carries_the_label(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    assert term.terminal_status()["label"] == "Auto → Sandbox (bubblewrap)"


def test_auto_fallback_to_this_pc_is_loud(monkeypatch):
    from types import SimpleNamespace

    from agent.lean import linux_sandbox
    from agent.lean.loop import LeanTurn as Loop

    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(linux_sandbox, "available", lambda: (False, "user namespaces are blocked"))
    events, logs = [], []
    from loguru import logger
    sink = logger.add(lambda m: logs.append(str(m)), level="WARNING")
    try:
        fake = SimpleNamespace(toolbox=SimpleNamespace(names={"terminal"}), emit=events.append)
        Loop._say_sandbox_fallback(fake)
    finally:
        logger.remove(sink)
    assert [e["type"] for e in events] == ["answer_note"]
    assert "run on this PC" in events[0]["note"] and "user namespaces are blocked" in events[0]["note"]
    assert any("sandbox unavailable" in line for line in logs)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    events.clear()
    Loop._say_sandbox_fallback(fake)
    assert events == []
