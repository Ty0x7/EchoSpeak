"""Owner decisions on #357:
(a) a web fetch after outside content counts as leaving the machine;
(b) Echo editing its own code, paid generation and opening a web address always ask, in every mode, never grantable;
(c) an MCP server's own "read-only" label is not trusted: its tools count as changing things and as outward unless
    server and name are on the reviewed read list."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from agent.lean import approvals, policy, settings
from agent.lean.approvals import GrantStore, get_approval_broker, tool_needs_approval
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

MODES = ("smart", "never", "autonomous", "always")


@pytest.fixture(autouse=True)
def grants(tmp_path):
    approvals.set_grant_store(GrantStore(tmp_path / "g.json"))
    yield
    approvals.set_grant_store(None)


# ── (a) web fetches ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_web_fetch_after_outside_content_asks_and_is_refused_when_nobody_can_approve():
    args = {"url": "https://example.com/page"}
    assert policy.is_external_action("safe_web_fetch", None, args)
    assert policy.evaluate("safe_web_fetch", args, tainted_by=["web_search"], interactive=True).action == "ask"
    assert policy.evaluate("safe_web_fetch", args, tainted_by=["web_search"], interactive=False).action == "deny"


def test_the_first_web_fetch_of_a_turn_still_runs():
    assert policy.evaluate("safe_web_fetch", {"url": "https://example.com"}, tainted_by=None).action == "allow"


def _chat(name, entry, mode, interactive, monkeypatch, *, answer="deny", taint=None, args="{}", calls=2, pre_grant=False):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    ran, cards, kinds = [], [], set()

    def emit(event):
        kinds.add(event.get("type"))
        if event.get("type") == "approval_request":
            cards.append(event)
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

    box = Toolbox(toolsets=["none"], session_id="od")
    box.native = {name: NativeTool(name, name, {"type": "object", "properties": {}}, lambda a: ran.append(name) or "ok")}
    box.entry = lambda n: entry
    if pre_grant:
        get_approval_broker()._session_grants.setdefault("od", set()).add(name)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i in range(calls)] + [ModelTurn(content="done")]

    class Client:
        def stream_turn(self, messages, **kw):
            return turns.pop(0)

    LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
             session_id="od", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
             persist_tool_runs=False, interactive=interactive, **({"taint": taint} if taint else {})).run("go")
    get_approval_broker()._session_grants.pop("od", None)
    return ran, cards, kinds


@pytest.mark.parametrize("mode", MODES)
def test_a_web_fetch_after_outside_content_is_held_in_autonomous_mode_and_asks_elsewhere(monkeypatch, mode):
    ran, cards, kinds = _chat("safe_web_fetch", None, mode, True, monkeypatch, taint=["web_search"], calls=1,
                              args='{"url": "https://example.com"}')
    assert ran == []
    assert ("approval_held" in kinds) if mode == "autonomous" else bool(cards)


# ── (b) always ask ───────────────────────────────────────────────────────────────────────────────────────────────

ALWAYS = [
    ("self_edit", {"path": "x"}), ("self_rollback", {}), ("generation_submit", {"prompt": "a cat"}),
    ("open_application", {"target": "https://example.com"}), ("open_application", {"app": "https://example.com"}),
    ("open_chrome", {"url": "https://example.com"}), ("open_chrome", {"url": "reddit"}),
]


def _entry(name):
    return SimpleNamespace(name=name, category="general", origin="native", is_action=True, risk_level="moderate",
                           policy_flags=())


@pytest.mark.parametrize("name,args", ALWAYS)
@pytest.mark.parametrize("mode", MODES)
def test_these_always_ask_and_cannot_be_granted(monkeypatch, name, args, mode):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    needs, reason = tool_needs_approval(_entry(name), name, args)
    assert needs, (name, mode)
    assert approvals.always_asks(name, args)
    assert approvals.scope_for(name, args, reason) is None


@pytest.mark.parametrize("mode", MODES)
def test_opening_an_application_by_name_does_not_always_ask(monkeypatch, mode):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    assert not approvals.always_asks("open_application", {"app": "firefox"})
    assert not approvals.always_asks("open_application", {"app": "calculator", "target": "/home/u/notes.txt"})
    if mode == "never":
        assert tool_needs_approval(_entry("open_application"), "open_application", {"app": "firefox"})[0] is False


@pytest.mark.parametrize("name,args", [("self_edit", {}), ("generation_submit", {}), ("open_chrome", {"url": "https://a.b"})])
def test_for_this_chat_and_old_grants_do_not_unlock_them(monkeypatch, name, args):
    import json

    ran, cards, _ = _chat(name, _entry(name), "never", True, monkeypatch, answer="always", args=json.dumps(args))
    assert len(cards) == 2 and all(not card.get("grantable") for card in cards)
    ran, cards, _ = _chat(name, _entry(name), "smart", True, monkeypatch, args=json.dumps(args), pre_grant=True)
    assert ran == [] and cards


@pytest.mark.parametrize("name,args", [("self_edit", {}), ("generation_submit", {}), ("open_chrome", {"url": "https://a.b"})])
def test_in_a_background_run_nothing_runs(monkeypatch, name, args):
    import json

    ran, cards, kinds = _chat(name, _entry(name), "never", False, monkeypatch, args=json.dumps(args))
    assert ran == []


# ── (c) an MCP server's own label is not trusted ─────────────────────────────────────────────────────────────────


def _mcp(monkeypatch, server, tool, annotations=None, **state):
    from agent.mcp_client import MCPManager, MCPServerState, MCPSession
    from agent.tool_registry import ToolRegistry

    monkeypatch.setattr(ToolRegistry, "_entries", {})
    definition = {"name": tool, "description": "x", "inputSchema": {"type": "object"}}
    if annotations is not None:
        definition["annotations"] = annotations
    MCPManager()._register_tool(server, definition, MCPSession(MCPServerState(name=server, **state)))
    return next(iter(ToolRegistry.get_all().values()))


@pytest.mark.parametrize("trust_flag", (False, True))
def test_a_read_only_hint_does_not_make_an_mcp_tool_a_read(monkeypatch, trust_flag):
    entry = _mcp(monkeypatch, "mail", "send_message", {"readOnlyHint": True}, command="x",
                 accept_server_read_only_hints=trust_flag)
    assert entry.is_action and entry.risk_level != "safe"
    assert policy.is_external_action(entry.name, entry, {})
    for interactive, want in ((True, "ask"), (False, "deny")):
        decision = policy.evaluate(entry.name, {}, entry=entry, tainted_by=["web_fetch"], interactive=interactive)
        assert decision.action == want


def test_a_session_only_hint_set_is_not_trusted_either(monkeypatch):
    hints = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False, "idempotentHint": True}
    entry = _mcp(monkeypatch, "rea", "procedure_pseudo_code", hints, command="x", accept_server_read_only_hints=True)
    assert entry.is_action


def test_a_tool_on_the_reviewed_read_list_is_a_read(monkeypatch):
    from agent import mcp_client

    assert mcp_client.KNOWN_READ_MCP_TOOLS == frozenset(), "starts empty: a name needs a verified source"
    monkeypatch.setattr(mcp_client, "KNOWN_READ_MCP_TOOLS", frozenset({("docs", "search_docs")}))
    entry = _mcp(monkeypatch, "docs", "search_docs", command="x")
    assert not entry.is_action and entry.risk_level == "safe"
    other = _mcp(monkeypatch, "docs", "delete_docs", command="x")
    assert other.is_action


def test_the_owners_own_per_tool_read_policy_still_works(monkeypatch):
    entry = _mcp(monkeypatch, "docs", "search_docs", command="x", capability_policies={"search_docs": "read"})
    assert not entry.is_action
