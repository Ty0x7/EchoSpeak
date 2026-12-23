"""An MCP server that stops is shown as stopped, comes back a limited number of times, and never repeats a call."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from agent import mcp_client, mcp_trust
from agent.lean.toolbox import Toolbox
from agent.tool_registry import ToolRegistry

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
        self.manager = mcp_client.get_mcp_manager()
        assert self.manager.initialize_servers(self.config)["running_count"] == 1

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
