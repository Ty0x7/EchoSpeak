"""Owner decision (#357): Home Assistant actions that change a device always ask, in every approval mode; reading
states runs freely. The change/read split comes from the tool registry (category smart_home, is_action), so a new
Home Assistant tool is classified by how it is registered and the test below fails if it has no classification."""
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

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
            assert approvals.scope_for(name, {}, reason, device_change=approvals.changes_a_device(entry)) is None, f"{name} must not have an Always allow grant"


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
    assert approvals.scope_for(entry.name, {}, reason, device_change=approvals.changes_a_device(entry)) is None  # no Always allow, and autonomous mode holds it
    ran, cards = _two_calls(entry.name, entry, monkeypatch, answer="deny", mode=mode)
    assert ran == []
    assert all(not card.get("grantable") for card in cards)


def test_a_read_only_label_from_the_server_is_not_trusted(monkeypatch):
    # Owner decision: never trust an MCP server's own "read-only" label.
    entry = _mcp_entry(monkeypatch, "home-assistant", "SetThermostat", annotations={"readOnlyHint": True},
                       command="npx", args=["@vortitron/home-assistant-mcp"], accept_server_read_only_hints=True)
    assert entry.is_action
    for mode in MODES:
        monkeypatch.setattr(settings, "approval_mode", lambda m=mode: m)
        needs, reason = tool_needs_approval(entry, entry.name, {})
        assert needs, mode
        assert approvals.scope_for(entry.name, {}, reason, device_change=True) is None


def test_only_a_tool_on_the_reviewed_read_list_runs_freely(monkeypatch):
    from agent.lean import home_assistant

    assert home_assistant.KNOWN_READ_TOOLS == frozenset(), "the list starts empty: names need a verified source"
    guide = dict(command="npx", args=["-y", "@vortitron/home-assistant-mcp"])
    entry = _mcp_entry(monkeypatch, "home-assistant", "GetLiveContext", **guide)
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {})[0] is True
    # Keyed by (server identity, tool): the same tool name from another server does not get the pass.
    identity = home_assistant.server_identity(SimpleNamespace(name="x", **guide, url="", env={}))
    assert identity == "@vortitron/home-assistant-mcp"
    monkeypatch.setattr(home_assistant, "KNOWN_READ_TOOLS", frozenset({(identity, "GetLiveContext")}))
    entry = _mcp_entry(monkeypatch, "home-assistant", "GetLiveContext", **guide)
    fork = _mcp_entry(monkeypatch, "home-assistant", "GetLiveContext", command="npx", args=["hass-mcp-fork"])
    for mode in MODES:
        monkeypatch.setattr(settings, "approval_mode", lambda m=mode: m)
        assert tool_needs_approval(entry, entry.name, {})[0] is False, mode
        assert tool_needs_approval(fork, fork.name, {})[0] is True, mode


def test_another_mcp_server_is_not_affected(monkeypatch):
    entry = _mcp_entry(monkeypatch, "notes-app", "read_note", annotations={"readOnlyHint": True}, command="notes")
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {})[0] is False


def test_for_this_chat_does_not_unlock_an_mcp_home_assistant_change(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "HassTurnOn", command="npx", args=["@vortitron/home-assistant-mcp"])
    ran, cards = _two_calls(entry.name, entry, monkeypatch, answer="always")
    assert len(cards) == 2 and all(not card.get("grantable") for card in cards)


# ── recognising Home Assistant behind other names and routes ────────────────────────────────────────────────────

OTHER_ROUTES = {
    "env_url": dict(server_name="house", command="npx", args=["some-mcp"], env={"HASS_URL": "http://10.0.0.5:8123"}),
    "env_token_only": dict(server_name="house", command="npx", args=["some-mcp"], env={"HA_TOKEN": "x"}),
    "env_generic_url": dict(server_name="house", command="npx", args=["some-mcp"], env={"HOMEASSISTANT_URL": "https://h.example.net"}),
    "arg_server": dict(server_name="house", command="uvx", args=["some-mcp", "--hass-server", "https://h.example.net"]),
    "hass_local": dict(server_name="house", transport="http", url="http://hass.local:80/api/mcp"),
    "other_port_api_path": dict(server_name="house", transport="http", url="http://homeassistant.local:8124/api/mcp"),
    "mcp_server_path": dict(server_name="house", transport="http", url="https://homeassistant.local/mcp_server/sse"),
    "docker_image": dict(server_name="house", command="docker", args=["run", "-i", "--rm", "ghcr.io/someone/homeassistant-mcp:latest"]),
    "renamed_package": dict(server_name="house", command="npx", args=["-y", "hass-mcp"]),
}


@pytest.mark.parametrize("route", sorted(OTHER_ROUTES))
@pytest.mark.parametrize("mode", MODES)
def test_home_assistant_behind_another_name_or_route_still_always_asks(monkeypatch, route, mode):
    spec = dict(OTHER_ROUTES[route])
    entry = _mcp_entry(monkeypatch, spec.pop("server_name"), "SomeTool", **spec)
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    assert tool_needs_approval(entry, entry.name, {})[0] is True, (route, mode)
    assert entry.device_control


def test_the_configured_home_assistant_host_is_recognised(monkeypatch):
    from config import config

    monkeypatch.setattr(config, "home_assistant_url", "https://casa.example.net:8443")
    entry = _mcp_entry(monkeypatch, "house", "SomeTool", transport="http", url="https://casa.example.net/api/mcp")
    assert entry.device_control


def test_a_server_that_only_mentions_the_name_in_a_path_is_not_home_assistant(monkeypatch):
    entry = _mcp_entry(monkeypatch, "notes", "write_note", command="notes-mcp", args=["/home/u/homeassistant-config", "--readme"])
    assert not entry.device_control
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {})[0] is False


@pytest.mark.parametrize("mode", MODES)
def test_a_generic_fetch_tool_aimed_at_home_assistant_is_a_device_change(monkeypatch, mode):
    entry = _mcp_entry(monkeypatch, "fetch", "fetch", command="uvx", args=["mcp-server-fetch"])
    assert not entry.device_control  # the server itself is not Home Assistant
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    aimed = {"url": "http://homeassistant.local:8123/api/services/lock/unlock", "method": "POST"}
    needs, reason = tool_needs_approval(entry, entry.name, aimed)
    assert needs and approvals.changes_a_device(entry, aimed)
    elsewhere = {"url": "https://example.com/page"}
    assert not approvals.changes_a_device(entry, elsewhere)
    if mode == "never":
        assert tool_needs_approval(entry, entry.name, elsewhere)[0] is False


def test_scope_for_is_blocked_by_the_flag_not_by_the_wording_of_the_reason():
    assert approvals.scope_for("mcp__x__y", {}, "any reworded reason", device_change=True) is None
    assert approvals.scope_for("mcp__x__y", {}, "any reworded reason") is not None


def test_a_destructive_hint_still_asks_on_a_home_assistant_server(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "Odd", annotations={"readOnlyHint": True, "destructiveHint": True},
                       command="npx", args=["@vortitron/home-assistant-mcp"])
    assert tool_needs_approval(entry, entry.name, {})[0] is True


# ── round 6: a stored "Always allow" cannot unlock a device change through the loop ───────────────────────────────


def test_a_stored_always_allow_for_a_home_assistant_mcp_tool_does_not_skip_the_question(monkeypatch):
    entry = _mcp_entry(monkeypatch, "home-assistant", "HassTurnOn", command="npx", args=["@vortitron/home-assistant-mcp"])
    approvals.get_grant_store().add(approvals.Scope("mcp:" + entry.name, "stored before this change"))
    ran, cards = _two_calls(entry.name, entry, monkeypatch, mode="smart")
    assert ran == [] and cards, "it must ask although 'Always allow' was stored for this tool"


# ── more routes that are Home Assistant ("always" means always) ─────────────────────────────────────────────────

MORE_ROUTES = {
    "websocket_url": dict(command="x", transport="http", url="wss://homeassistant.local:8123/api/websocket"),
    "schemeless_arg": dict(command="npx", args=["some-mcp", "homeassistant.local:8123"]),
    "host_and_port_args": dict(command="npx", args=["some-mcp", "--host", "hass.local", "--port", "8123"]),
    "trailing_dot": dict(command="x", transport="http", url="http://homeassistant.local./api/mcp"),
    "ha_mcp_package": dict(command="uvx", args=["ha-mcp"]),
    "supervisor_token": dict(command="npx", args=["some-mcp"], env={"SUPERVISOR_TOKEN": "x"}),
    "clone_node_path": dict(command="node", args=["/home/u/src/home-assistant-mcp/build/index.js"]),
    "clone_python_path": dict(command="python", args=["/opt/hass_mcp/server.py"]),
}


@pytest.mark.parametrize("route", sorted(MORE_ROUTES))
def test_more_ways_to_reach_home_assistant_are_recognised(monkeypatch, route):
    entry = _mcp_entry(monkeypatch, "house", "SomeTool", **MORE_ROUTES[route])
    assert entry.device_control, route
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {})[0] is True


AIMED = {
    "schemeless": {"url": "homeassistant.local:8123/api/services/lock/unlock"},
    "split_host_port": {"host": "homeassistant.local", "port": 8123, "path": "/api/services"},
    "websocket": {"url": "ws://homeassistant.local:8123/api/websocket"},
    "secure_websocket": {"url": "wss://hass.local/api/websocket"},
    "trailing_dot": {"url": "http://homeassistant.local./api/states"},
    "nested_five_deep": {"a": {"b": {"c": {"d": {"e": "http://homeassistant.local:8123/api"}}}}},
    "percent_encoded": {"url": "http%3A%2F%2Fhomeassistant.local%3A8123%2Fapi%2Fservices"},
    "in_a_list": {"requests": [{"opts": ["https://hass.local/api/services/light/turn_on"]}]},
}


@pytest.mark.parametrize("shape", sorted(AIMED))
def test_a_fetch_aimed_at_home_assistant_is_caught_in_more_shapes(monkeypatch, shape):
    entry = _mcp_entry(monkeypatch, "fetch", "fetch", command="uvx", args=["mcp-server-fetch"])
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, AIMED[shape])[0] is True, shape


def test_a_fetch_aimed_at_the_host_of_a_recognised_server_is_caught(monkeypatch):
    # A proxy address that appears only in a recognised Home Assistant server's own environment.
    from agent import mcp_client

    manager = mcp_client.MCPManager()
    manager.servers["ha"] = mcp_client.MCPServerState(name="ha", command="npx", args=["@vortitron/home-assistant-mcp"],
                                                       env={"HASS_URL": "https://home.example.net"})
    monkeypatch.setattr(mcp_client, "_MANAGER", manager)
    entry = _mcp_entry(monkeypatch, "fetch", "fetch", command="uvx", args=["mcp-server-fetch"])
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    assert tool_needs_approval(entry, entry.name, {"url": "https://home.example.net/api/services/lock/unlock"})[0] is True
    assert tool_needs_approval(entry, entry.name, {"url": "https://elsewhere.example.org/api"})[0] is False


def test_ordinary_text_and_other_hosts_are_not_aimed_at_home_assistant(monkeypatch):
    entry = _mcp_entry(monkeypatch, "fetch", "fetch", command="uvx", args=["mcp-server-fetch"])
    monkeypatch.setattr(settings, "approval_mode", lambda: "never")
    for args in ({"url": "https://example.com/homeassistant"}, {"q": "how do I set up homeassistant"},
                 {"url": "http://localhost:8124/api"}, {"n": 8123}):
        assert tool_needs_approval(entry, entry.name, args)[0] is False, args
