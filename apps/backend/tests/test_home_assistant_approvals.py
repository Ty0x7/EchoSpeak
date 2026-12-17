"""Owner decision (#357): Home Assistant actions that change a device always ask, in every approval mode; reading
states runs freely. The change/read split comes from the tool registry (category smart_home, is_action), so a new
Home Assistant tool is classified by how it is registered and the test below fails if it has no classification."""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from agent.lean import approvals, settings
from agent.lean.approvals import GrantStore, get_approval_broker, tool_needs_approval
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

BACKEND = Path(__file__).resolve().parents[1]
MODES = ("smart", "never", "autonomous", "always")


@pytest.fixture(scope="module")
def ha_tools():
    from agent.skills_registry import load_skill_tools
    from agent.tool_registry import ToolRegistry

    load_skill_tools(BACKEND / "skills" / "smart_home")
    found = {n: e for n, e in ToolRegistry.get_all().items() if n.startswith("ha_") or str(e.category) == "smart_home"}
    assert found, "the Home Assistant tools did not load"
    return found


@pytest.fixture(autouse=True)
def grants(tmp_path):
    approvals.set_grant_store(GrantStore(tmp_path / "g.json"))
    yield
    approvals.set_grant_store(None)


def test_every_home_assistant_tool_is_classified_as_a_read_or_a_change(ha_tools):
    for name, entry in ha_tools.items():
        assert isinstance(getattr(entry, "is_action", None), bool), f"{name} has no is_action classification"
        # A tool that is not an action must say it is safe; a registered read cannot hide a write.
        if not entry.is_action:
            assert str(entry.risk_level) == "safe", f"{name} is a read but is not marked safe"


@pytest.mark.parametrize("mode", MODES)
def test_a_change_asks_and_a_read_does_not_in_every_mode(ha_tools, monkeypatch, mode):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    for name, entry in ha_tools.items():
        needs, reason = tool_needs_approval(entry, name, {"entity_id": "light.x"})
        assert needs == entry.is_action, (mode, name)
        if needs:
            assert approvals.scope_for(name, {}, reason) is None, f"{name} must not have an Always allow grant"


def _run(name, entry, mode, interactive, monkeypatch):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    ran, kinds = [], set()

    def emit(event):
        kinds.add(event.get("type"))
        if event.get("type") == "approval_request":
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), "deny")).start()

    box = Toolbox(toolsets=["none"], session_id="ha")
    box.native = {name: NativeTool(name, name, {"type": "object", "properties": {}}, lambda a: ran.append(name) or "ok")}
    box.entry = lambda n: entry

    class Client:
        turns = [ModelTurn(tool_calls=[ToolCall("c1", name, "{}")]), ModelTurn(content="done")]

        def stream_turn(self, messages, **kw):
            return self.turns.pop(0)

    turn = LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="ha", request_id="r", execution_id="e", emit=emit,
                    cancel=threading.Event(), persist_tool_runs=False, interactive=interactive)
    result = turn.run("go")
    return ran, kinds, result


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("interactive", (True, False))
def test_a_device_change_never_runs_unasked_and_a_read_always_runs(ha_tools, monkeypatch, mode, interactive):
    for name, entry in ha_tools.items():
        ran, kinds, _ = _run(name, entry, mode, interactive, monkeypatch)
        if entry.is_action:
            assert ran == [], (mode, interactive, name)
            if interactive and mode != "autonomous":
                assert "approval_request" in kinds, (mode, interactive, name)  # the owner is asked
            else:
                assert kinds & {"approval_held"} or not interactive, (mode, interactive, name, kinds)
        else:
            assert ran == [name], (mode, interactive, name)
            assert not kinds & {"approval_request", "approval_held"}, (mode, interactive, name)


# ── a device change can never be granted ahead, in any way ───────────────────────────────────────────────────────


def _two_calls(name, entry, monkeypatch, answer="deny", pre_session_grant=False, mode="smart"):
    """The model calls the tool twice in one chat; returns (ran, approval cards shown)."""
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    ran, cards = [], []

    def emit(event):
        if event.get("type") == "approval_request":
            cards.append(event)
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

    box = Toolbox(toolsets=["none"], session_id="ha-grants")
    box.native = {name: NativeTool(name, name, {"type": "object", "properties": {}}, lambda a: ran.append(name) or "ok")}
    box.entry = lambda n: entry
    if pre_session_grant:
        get_approval_broker()._session_grants.setdefault("ha-grants", set()).add(name)
    turns = [ModelTurn(tool_calls=[ToolCall("c1", name, "{}")]), ModelTurn(tool_calls=[ToolCall("c2", name, "{}")]),
             ModelTurn(content="done")]

    class Client:
        def stream_turn(self, messages, **kw):
            return turns.pop(0)

    LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
             session_id="ha-grants", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
             persist_tool_runs=False, interactive=True).run("go")
    get_approval_broker()._session_grants.pop("ha-grants", None)
    return ran, cards


def test_for_this_chat_does_not_unlock_a_device_change(ha_tools, monkeypatch):
    entry = ha_tools["ha_call_service"]
    ran, cards = _two_calls("ha_call_service", entry, monkeypatch, answer="always")
    assert len(cards) == 2, "the second device change must ask again after 'for this chat'"
    assert all(not card.get("grantable") for card in cards)


def test_an_existing_chat_grant_or_stored_always_allow_does_not_skip_the_question(ha_tools, monkeypatch):
    entry = ha_tools["ha_turn_on"]
    approvals.get_grant_store().add(approvals.Scope("ha_turn_on", "x"))
    ran, cards = _two_calls("ha_turn_on", entry, monkeypatch, pre_session_grant=True)
    assert ran == [] and len(cards) >= 1, "it must ask despite the grants"


# ── Home Assistant through MCP (the route the integration guide recommends) ─────────────────────────────────────


def _mcp_entry(monkeypatch, server_name, tool, annotations=None, **state):
    from agent.mcp_client import MCPManager, MCPServerState, MCPSession
    from agent.tool_registry import ToolRegistry

    monkeypatch.setattr(ToolRegistry, "_entries", {})
    manager = MCPManager()
    session = MCPSession(MCPServerState(name=server_name, **state))
    definition = {"name": tool, "description": "x", "inputSchema": {"type": "object"}}
    if annotations is not None:
        definition["annotations"] = annotations
    manager._register_tool(server_name, definition, session)
    return ToolRegistry.get(f"mcp__{server_name.replace('-', '_')}__{tool}") or next(iter(ToolRegistry.get_all().values()))


HA_SERVERS = [
    {"server_name": "home-assistant", "command": "npx", "args": ["-y", "@vortitron/home-assistant-mcp"]},
    {"server_name": "ha", "command": "npx", "args": ["-y", "@vortitron/home-assistant-mcp"]},  # named by its package
    {"server_name": "Home_Assistant", "command": "x"},
    {"server_name": "house", "transport": "http", "url": "http://homeassistant.local:8123/mcp_server/sse"},
]


@pytest.mark.parametrize("server", HA_SERVERS, ids=lambda s: s["server_name"] + ":" + (s.get("url") or "stdio"))
@pytest.mark.parametrize("mode", MODES)
def test_a_device_change_through_an_mcp_home_assistant_server_always_asks(monkeypatch, server, mode):
    entry = _mcp_entry(monkeypatch, server["server_name"], "HassTurnOn",
                       **{k: v for k, v in server.items() if k != "server_name"})
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    needs, reason = tool_needs_approval(entry, entry.name, {"name": "front door"})
    assert needs, (mode, entry.name)
    assert approvals.scope_for(entry.name, {}, reason) is None  # no Always allow, and autonomous mode holds it
    ran, cards = _two_calls(entry.name, entry, monkeypatch, answer="deny", mode=mode)
    assert ran == []
    assert all(not card.get("grantable") for card in cards)


def test_an_mcp_home_assistant_read_only_tool_runs_freely(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "GetLiveContext", annotations={"readOnlyHint": True},
                       command="npx", args=["@vortitron/home-assistant-mcp"])
    for mode in MODES:
        monkeypatch.setattr(settings, "approval_mode", lambda m=mode: m)
        assert tool_needs_approval(entry, entry.name, {})[0] is False, mode


def test_a_destructive_hint_wins_over_a_read_only_hint(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "Odd", annotations={"readOnlyHint": True, "destructiveHint": True},
                       command="npx", args=["@vortitron/home-assistant-mcp"])
    assert tool_needs_approval(entry, entry.name, {})[0] is True


def test_another_mcp_server_is_not_affected(monkeypatch):
    entry = _mcp_entry(monkeypatch, "notes-app", "read_note", annotations={"readOnlyHint": True}, command="notes")
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {})[0] is False


def test_for_this_chat_does_not_unlock_an_mcp_home_assistant_change(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "HassTurnOn", command="npx", args=["@vortitron/home-assistant-mcp"])
    ran, cards = _two_calls(entry.name, entry, monkeypatch, answer="always")
    assert len(cards) == 2 and all(not card.get("grantable") for card in cards)
