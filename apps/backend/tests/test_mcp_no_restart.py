"""Opening a chat must not restart the MCP servers other chats are using."""

import json
import sys
import textwrap
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import mcp_client, mcp_trust
from agent.mcp_client import get_mcp_manager, reset_mcp_manager
from agent.tool_registry import ToolRegistry
from api import deps
from config import config

SERVER = textwrap.dedent("""
    import json, os, sys, time
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "t", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}}
                                for n in ("slow", "die")]}
        elif method == "tools/call":
            if params["name"] == "die":
                os._exit(1)
            open(sys.argv[1], "w").close()
            time.sleep(1.5)
            result = {"content": [{"type": "text", "text": "FINISHED"}]}
        else:
            result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
""")


@pytest.fixture(autouse=True)
def clean_manager(monkeypatch):
    # A real agent (deps.get_agent below) also registers the bundled skills; later tests get the registry as it was.
    monkeypatch.setattr(ToolRegistry, "_entries", dict(ToolRegistry._entries))
    monkeypatch.setattr(mcp_trust, "check", lambda name, raw: "trusted")
    monkeypatch.setattr(mcp_trust, "tools_ok", lambda name, tools: True)
    reset_mcp_manager()
    yield
    reset_mcp_manager()


@pytest.fixture
def servers(tmp_path):
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    return {name: {"command": sys.executable, "args": [str(script), str(tmp_path / f"{name}-called")],
                   "transport": "stdio", "enabled": True, "timeout_s": 10} for name in ("one", "two")}


def _open_chat(servers):
    """What a new chat's agent does (agent/core.py)."""
    return get_mcp_manager().initialize_servers(json.loads(json.dumps(servers)), force=False)


def test_opening_a_second_chat_keeps_the_servers_and_a_running_call(monkeypatch, servers, tmp_path):
    monkeypatch.setattr(config, "mcp_servers", servers)
    with deps._agent_pool_lock:
        deps._agent_pool.clear()
    try:
        deps.get_agent("mcp-chat-a")
        manager = get_mcp_manager()
        first = dict(manager.sessions)
        assert sorted(first) == ["one", "two"] and all(s.state.running for s in first.values())
        answer = []
        call = threading.Thread(target=lambda: answer.append(manager.call("mcp__one__slow", {})))
        call.start()
        deadline = time.monotonic() + 5
        while not (tmp_path / "one-called").exists() and time.monotonic() < deadline:
            time.sleep(0.02)

        deps.get_agent("mcp-chat-b")

        call.join(10)
        assert "FINISHED" in answer[0]
        assert manager.sessions == first
        assert ToolRegistry.get("mcp__one__slow") is not None and manager.loaded_tool_count == 4
    finally:
        with deps._agent_pool_lock:
            deps._agent_pool.clear()


def test_only_the_server_that_changed_restarts(servers):
    _open_chat(servers)
    manager = get_mcp_manager()
    one, two = manager.sessions["one"], manager.sessions["two"]

    servers["two"]["timeout_s"] = 20
    _open_chat(servers)
    assert manager.sessions["one"] is one and one.state.running
    assert manager.sessions["two"] is not two and not two.state.running
    assert manager.sessions["two"].state.running and manager.loaded_tool_count == 4

    del servers["two"]
    status = _open_chat(servers)
    assert [row["name"] for row in status["servers"]] == ["one"] and manager.sessions["one"] is one
    assert ToolRegistry.get("mcp__two__slow") is None and manager.loaded_tool_count == 2


def test_approving_and_signing_in_still_restart(servers):
    _open_chat(servers)
    manager = get_mcp_manager()
    one = manager.sessions["one"]
    status = manager.initialize_servers(servers)   # what those routes and a privacy change call
    assert manager.sessions["one"] is not one and not one.state.running
    assert status["running_count"] == 2


def test_a_server_that_died_comes_back_and_the_next_chat_leaves_that_alone(monkeypatch, servers):
    monkeypatch.setattr(config, "mcp_servers", servers)
    monkeypatch.setattr(mcp_client, "RECONNECT_WAITS", (0.1,))
    _open_chat(servers)
    manager = get_mcp_manager()
    one, two = manager.sessions["one"], manager.sessions["two"]
    assert json.loads(manager.call("mcp__one__die", {}))["isError"] is True
    _open_chat(servers)
    deadline = time.monotonic() + 10
    while not ToolRegistry.get("mcp__one__slow").available or not one.state.running:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert manager.sessions["one"] is one
    assert manager.sessions["two"] is two and two.state.running   # and only that one
    assert "FINISHED" in manager.call("mcp__one__slow", {})


def test_a_server_that_cannot_start_does_not_hold_up_every_new_chat(monkeypatch, servers):
    starts = []
    real = mcp_client.MCPSession.start
    monkeypatch.setattr(mcp_client.MCPSession, "start",
                        lambda self: starts.append(self.state.name) or (self.state.name == "one" and real(self)))
    servers["off"] = {**servers["two"], "enabled": False}
    _open_chat(servers)
    _open_chat(servers)
    assert starts == ["one", "two"]

    manager = get_mcp_manager()
    manager._tried["two"] -= mcp_client.RETRY_SECONDS   # later, the next new chat tries it again
    _open_chat(servers)
    assert starts == ["one", "two", "two"]


class _OldHostedServer(BaseHTTPRequestHandler):
    """Gives each client a session id, and answers 404 for one it no longer knows (as after its own restart)."""

    known: set = set()

    def log_message(self, *_args):
        pass

    def _reply(self, code, body=None, session=""):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._reply(405)

    def do_DELETE(self):
        self._reply(200)

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method, ident, session = message.get("method"), message.get("id"), self.headers.get("Mcp-Session-Id")
        if method == "initialize":
            new = uuid.uuid4().hex
            self.known.add(new)
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "old", "version": "1"}}
            self._reply(200, {"jsonrpc": "2.0", "id": ident, "result": result}, new)
        elif session is None:
            self._reply(400, {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "no"}})
        elif session not in self.known:
            self._reply(404)
        elif ident is None:
            self._reply(202)
        else:
            result = ({"tools": [{"name": "echo", "description": "Echo", "inputSchema": {"type": "object"}}]}
                      if method == "tools/list" else {"content": [{"type": "text", "text": "HEARD"}]})
            self._reply(200, {"jsonrpc": "2.0", "id": ident, "result": result})


def test_a_hosted_server_that_forgot_its_session_is_connected_again_by_a_new_chat(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_trust, "_path", lambda: tmp_path / "trust.json")
    reset_mcp_manager()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OldHostedServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    servers = {"old": {"url": f"http://127.0.0.1:{server.server_port}/mcp", "transport": "streamable_http", "timeout_s": 5}}
    manager = get_mcp_manager()
    try:
        manager.initialize_servers(servers)
        assert "HEARD" in manager.call("mcp__old__echo", {})
        _OldHostedServer.known.clear()
        assert "HEARD" not in manager.call("mcp__old__echo", {})
        manager.initialize_servers(servers, force=False)
        assert "HEARD" in manager.call("mcp__old__echo", {})
        # And from then on it is left alone again.
        session = manager.sessions["old"]
        manager.initialize_servers(servers, force=False)
        assert manager.sessions["old"] is session
    finally:
        reset_mcp_manager()
        server.shutdown()
