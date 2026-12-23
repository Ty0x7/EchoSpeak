"""An MCP server that stops is shown as stopped, comes back a limited number of times, and never repeats a call."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent import mcp_client, mcp_trust
from agent.lean.toolbox import Toolbox
from agent.tool_registry import ToolRegistry
from config import config

SERVER = Path(__file__).resolve().parent / "fixtures" / "crashing_mcp_server.py"
ECHO = "mcp__crash__echo"


def _wait(check, seconds: float = 15.0) -> bool:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if check():
            return True
        time.sleep(0.02)
    return False


def _lines(path: Path) -> list[str]:
    return path.read_text().split() if path.exists() else []


class Server:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.config = {"crash": {"command": sys.executable, "args": [str(SERVER), str(folder)], "timeout_s": 5}}
        config.mcp_servers = self.config            # as in the app; _clean puts it back
        self.manager = mcp_client.get_mcp_manager()
        assert self.manager.initialize_servers(self.config)["running_count"] == 1

    def new_chat(self) -> None:
        """What a new chat's agent does, more than RETRY_SECONDS after the servers were last tried."""
        self.manager._tried = {name: 0.0 for name in self.manager._tried}
        self.manager.initialize_servers(json.loads(json.dumps(config.mcp_servers)), force=False)

    def call(self, text: str) -> dict:
        return json.loads(self.manager.call(ECHO, {"text": text}))

    @property
    def row(self) -> dict:
        return self.manager.status()["servers"][0]

    @property
    def running(self) -> bool:
        return self.manager.servers["crash"].running

    @property
    def starts(self) -> int:
        return len(_lines(self.folder / "starts"))

    @property
    def calls(self) -> list[str]:
        return _lines(self.folder / "calls")


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_trust, "_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(config, "mcp_servers", {})
    mcp_client.reset_mcp_manager()
    yield
    mcp_client.reset_mcp_manager()


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A running server that is not started again (each test that wants that sets the waits)."""
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (), raising=False)
    return Server(tmp_path)


# ── shown honestly ──────────────────────────────────────────────────────────
def test_a_server_that_died_is_not_shown_as_running(server):
    assert server.call("hi")["content"][0]["text"] == "heard hi"
    assert server.call("die")["isError"]
    assert _wait(lambda: not server.running)
    assert _wait(lambda: not ToolRegistry.get(ECHO).available)
    assert server.row["running"] is False and "stopped unexpectedly" in server.row["last_error"]
    assert server.manager.probe("mcp-crash")["ok"] is False
    assert ECHO not in Toolbox(toolsets=["all"], session_id="t").entries          # and its tools aren't offered


def test_a_call_to_a_stopped_server_says_nothing_ran(server):
    box = Toolbox(toolsets=["all"], session_id="t")
    crashed = box.run(ECHO, {"text": "die"})
    assert not crashed.ok and crashed.uncertain                                   # it may have acted before it died
    assert _wait(lambda: not ToolRegistry.get(ECHO).available)
    assert server.call("again")["error"]["code"] == "mcp_server_unavailable"
    later = box.run(ECHO, {"text": "again"})                                      # the same turn's toolbox
    assert not later.ok and not later.uncertain and "stopped unexpectedly" in later.output
    assert server.calls == ["die"]


# ── coming back ─────────────────────────────────────────────────────────────
def test_it_comes_back_and_the_lost_call_is_not_repeated(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05, 0.1), raising=False)
    server.call("die")
    assert _wait(lambda: server.running and ToolRegistry.get(ECHO).available)
    assert server.row["last_error"] == "" and server.starts == 2
    assert server.calls == ["die"]
    assert server.call("hi")["content"][0]["text"] == "heard hi"
    assert Toolbox(toolsets=["all"], session_id="t").run(ECHO, {"text": "hi"}).ok


def test_the_tries_are_limited_and_the_wait_grows(server, monkeypatch):
    slept = []
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05, 0.1, 0.2), raising=False)
    monkeypatch.setattr(mcp_client.time, "sleep", lambda s, real=time.sleep: (slept.append(s), real(s)))
    (server.folder / "broken").touch()
    server.call("die")
    assert _wait(lambda: "after 3 tries" in server.row["last_error"])
    time.sleep(0.5)
    assert [s for s in slept if s in (0.05, 0.1, 0.2)] == [0.05, 0.1, 0.2]
    assert server.starts == 4 and not server.running                              # the first start and three tries


def test_the_default_waits_are_few_and_grow():
    waits = mcp_client.RECONNECT_WAITS
    assert 2 <= len(waits) <= 5 and list(waits) == sorted(set(waits)) and waits[0] >= 1


def test_a_server_that_comes_back_only_to_die_is_not_restarted_for_ever(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05, 0.1), raising=False)
    for starts in (1, 2, 3):
        assert _wait(lambda: server.running and server.starts == starts), starts
        server.call("die")
        assert _wait(lambda: server.starts > starts or not server.running)
    assert _wait(lambda: "after 2 tries" in server.row["last_error"])
    time.sleep(0.5)
    assert server.starts == 3


def test_a_server_that_comes_back_with_other_tools_waits_for_approval(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05,), raising=False)
    (server.folder / "extra").touch()
    server.call("die")
    assert _wait(lambda: server.row["approval"] == "tools_changed" and not server.running)
    assert "approve it again" in server.row["last_error"]
    assert not [name for name in ToolRegistry.get_names() if name.startswith("mcp__crash__")]


def test_new_chats_neither_interrupt_the_tries_nor_add_to_them(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.4, 0.4))
    (server.folder / "broken").touch()
    session = server.manager.sessions["crash"]
    server.call("die")
    assert _wait(lambda: not server.running)
    server.new_chat()                                                             # while it is being started again
    assert server.manager.sessions["crash"] is session
    assert _wait(lambda: "after 2 tries" in server.row["last_error"])
    for _ in range(3):
        server.new_chat()                                                         # and after the last try
    time.sleep(0.6)
    assert server.starts == 3 and server.manager.sessions["crash"] is session


def test_the_owner_can_start_it_again_and_it_gets_its_tries_back(server, monkeypatch):
    from api.routes import lean

    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05,))
    (server.folder / "broken").touch()
    server.call("die")
    assert _wait(lambda: server.row["gave_up"])
    waiting = lean.mcp_approvals()["items"]
    assert [(i["name"], i["approval"]) for i in waiting] == [("crash", "stopped")] and "Start it again" in waiting[0]["message"]
    (server.folder / "broken").unlink()
    assert lean.reconnect_mcp_server("crash")["status"]["running_count"] == 1
    assert lean.mcp_approvals()["items"] == [] and server.call("hi")["content"][0]["text"] == "heard hi"
    starts = server.starts
    server.call("die")
    assert _wait(lambda: server.running and server.starts == starts + 1)


def test_starting_it_again_does_not_approve_it(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", ())
    server.call("die")
    assert _wait(lambda: server.row["gave_up"])
    mcp_trust.forget("crash")
    status = server.manager.reconnect("crash", config.mcp_servers)
    assert status["running_count"] == 0 and status["servers"][0]["approval"] == "new" and server.starts == 1


@pytest.mark.parametrize("change, says", [
    (lambda servers: servers.pop("crash"), "no longer in your settings"),
    (lambda servers: servers["crash"].update(enabled=False), "settings have changed"),
    (lambda servers: servers["crash"].update(timeout_s=9), "settings have changed"),
    (lambda servers: servers["crash"]["args"].append("extra"), "approve it again"),
    (lambda servers: mcp_trust.forget("crash"), "waiting for your approval"),
])
def test_it_is_not_started_again_with_settings_or_an_approval_that_are_gone(server, monkeypatch, change, says):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05, 0.05), raising=False)
    now = json.loads(json.dumps(server.config))
    change(now)
    monkeypatch.setattr(config, "mcp_servers", now)                               # changed, and no new chat yet
    server.call("die")
    assert _wait(lambda: says in server.row["last_error"])
    time.sleep(0.3)
    assert server.starts == 1 and not server.running
    assert not ToolRegistry.get(ECHO).available


def test_the_next_chat_starts_it_with_the_new_settings(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05,), raising=False)
    monkeypatch.setattr(config, "mcp_servers", {"crash": {**server.config["crash"], "timeout_s": 9}})
    server.call("die")
    assert _wait(lambda: "settings have changed" in server.row["last_error"])
    server.new_chat()
    assert server.running and server.manager.servers["crash"].timeout_s == 9


# ── what a server leaves running ────────────────────────────────────────────
def _alive(pid: str) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
@pytest.mark.parametrize("ends", ["crash", "shutdown"])
def test_what_a_server_left_in_its_own_group_is_stopped_and_nothing_else(tmp_path, monkeypatch, ends):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05, 0.05), raising=False)
    (tmp_path / "children").touch()
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        server = Server(tmp_path)
        if ends == "crash":
            for starts in (2, 3):
                server.call("die")
                assert _wait(lambda: server.running and server.starts == starts)
        assert _alive(_lines(tmp_path / "kept")[-1])                              # a running server keeps its own
        server.manager.shutdown()
        kept, moved = _lines(tmp_path / "kept"), _lines(tmp_path / "moved")
        assert len(kept) == server.starts
        assert _wait(lambda: not any(_alive(pid) for pid in kept), 5)
        assert all(_alive(pid) for pid in moved) and other.poll() is None
    finally:
        other.kill()
        for pid in _lines(tmp_path / "moved"):
            if _alive(pid):
                os.kill(int(pid), signal.SIGKILL)


def test_shutting_down_while_it_waits_leaves_it_stopped(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.4,), raising=False)
    server.call("die")
    assert _wait(lambda: not server.running)
    server.manager.shutdown()
    time.sleep(0.8)
    assert server.starts == 1 and not server.manager.sessions


def test_stopping_a_server_on_purpose_does_not_start_it_again(server, monkeypatch):
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.05,), raising=False)
    server.manager.sessions["crash"].stop()
    time.sleep(0.5)
    assert server.starts == 1


# ── the same finding's other two ────────────────────────────────────────────
def test_a_running_server_that_changes_its_tools_asks_for_approval_in_those_words(server):
    server.call("grow")
    assert _wait(lambda: server.row["approval"] == "tools_changed" and not server.running)
    time.sleep(0.2)
    assert "approve it again" in server.row["last_error"] and "thread" not in server.row["last_error"]
    assert not [name for name in ToolRegistry.get_names() if name.startswith("mcp__crash__")]


def test_a_tool_with_a_parameter_that_starts_with_an_underscore_loads(server):
    name = "mcp__crash__under"
    assert ToolRegistry.get(name) is not None and server.row["last_error"] == ""
    result = Toolbox(toolsets=["all"], session_id="t").run(name, {"_id": "abc"})
    assert result.ok and "heard abc" in result.output
