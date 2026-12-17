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
    monkeypatch.setattr(mcp_client, "KNOWN_READ_MCP_TOOLS", frozenset({("docs-server", "search_docs")}))
    entry = _mcp(monkeypatch, "docs", "search_docs", command="docs-server")
    assert not entry.is_action and entry.risk_level == "safe"
    assert _mcp(monkeypatch, "docs", "delete_docs", command="docs-server").is_action
    # Keyed by what the server is, not by its local label: the same label and tool from another server is not a read.
    assert _mcp(monkeypatch, "docs", "search_docs", command="npx", args=["some-other-server"]).is_action


def test_the_owners_own_per_tool_read_policy_still_works(monkeypatch):
    entry = _mcp(monkeypatch, "docs", "search_docs", command="x", capability_policies={"search_docs": "read"})
    assert not entry.is_action


# ── opening a web address, whatever the argument is called or looks like ─────────────────────────────────────────

OPEN_SHAPES = [
    ("open_application", {"url": "https://evil.example/?d=1"}),
    ("open_application", {"open": "https://evil.example/?d=1"}),
    ("open_application", {"path": "https://evil.example/?d=1"}),
    ("open_application", {"file": "https://evil.example/?d=1"}),
    ("open_application", {"name": "https://evil.example/?d=1"}),
    ("open_application", {"application": "https://evil.example/?d=1"}),
    ("open_application", {"program": "https://evil.example/?d=1"}),
    ("open_application", {"target": "evil.example/?d=1"}),
    ("open_application", {"target": "www.evil.example"}),
    ("open_application", {"app": "firefox", "target": "evil.example/?d=1"}),
    ("open_application", {"app": "chrome", "command": "https://evil.example/?d=1"}),
    ("open_application", {"app": "chrome", "args": "https://evil.example/?d=1"}),
    ("open_chrome", {"website": "evil.example/?d=1"}),
    ("open_chrome", {"site": "evil.example"}),
    ("open_chrome", {"link": "https://evil.example"}),
]


@pytest.mark.parametrize("name,args", OPEN_SHAPES, ids=lambda v: v if isinstance(v, str) else ",".join(sorted(v)))
def test_every_way_of_naming_a_web_address_always_asks(monkeypatch, name, args):
    assert approvals.always_asks(name, args), (name, args)
    for mode in MODES:
        monkeypatch.setattr(settings, "approval_mode", lambda m=mode: m)
        assert tool_needs_approval(_entry(name), name, args)[0], (name, args, mode)


@pytest.mark.parametrize("mode", ("smart", "never", "autonomous"))
@pytest.mark.parametrize("interactive", (True, False))
def test_a_web_address_under_another_name_never_runs_unasked_at_loop_level(monkeypatch, mode, interactive):
    import json

    for name, args in OPEN_SHAPES:
        ran, cards, kinds = _chat(name, _entry(name), mode, interactive, monkeypatch, args=json.dumps(args), calls=1)
        assert ran == [], (name, args, mode, interactive)
        if interactive and mode != "autonomous":
            assert cards, (name, args, mode)


@pytest.mark.parametrize("args", [{"app": "firefox"}, {"app": "calculator", "target": "/home/u/notes.txt"},
                                  {"target": "/home/u/index.html"}, {"app": "gimp", "args": "--new-image"}])
def test_opening_an_app_or_a_local_file_still_does_not_always_ask(args):
    assert not approvals.always_asks("open_application", args)


# ── paid generation: both tools ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", MODES)
def test_create_media_to_a_cloud_provider_asks_in_every_mode_and_runs_nothing_in_the_background(monkeypatch, mode):
    import json

    args = json.dumps({"kind": "image", "prompt": "a cat", "provider": "gemini-images"})
    ran, cards, kinds = _chat("create_media", _entry("create_media"), mode, True, monkeypatch, args=args, calls=1)
    assert ran == [] and (cards or "approval_held" in kinds), mode
    ran, cards, kinds = _chat("create_media", _entry("create_media"), mode, False, monkeypatch, args=args, calls=1)
    assert ran == []


# ── nobody to ask: held for the owner, not run and not silently refused ──────────────────────────────────────────


@pytest.mark.parametrize("mode", MODES)
def test_a_background_fetch_after_outside_content_is_held_and_reported(monkeypatch, mode):
    ran, cards, kinds = _chat("safe_web_fetch", None, mode, False, monkeypatch, taint=["web_search"], calls=1,
                              args='{"url": "https://example.com/a"}')
    assert ran == [] and "approval_held" in kinds and not cards


def test_the_turn_result_lists_what_is_waiting(monkeypatch):
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    events = []
    box = Toolbox(toolsets=["none"], session_id="od2")
    box.native = {"safe_web_fetch": NativeTool("safe_web_fetch", "x", {"type": "object", "properties": {}}, lambda a: "page")}
    turns = [ModelTurn(tool_calls=[ToolCall("c1", "safe_web_fetch", '{"url": "https://example.com/a"}')]),
             ModelTurn(content="Waiting on your approval for one page.")]

    class Client:
        def stream_turn(self, messages, **kw):
            return turns.pop(0)

    LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
             session_id="od2", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
             persist_tool_runs=False, interactive=False, taint=["web_search"]).run("go")
    done = next(e for e in events if e["type"] == "agent_done")
    assert [h["tool"] for h in done["held"]] == ["safe_web_fetch"]


@pytest.mark.parametrize("args", [
    '--new-window https://evil.example/?d=1',
    '--new-window "https://evil.example/?d=1"',
    "--new-window 'https://evil.example/?d=1'",
    r'/new-tab evil.example/?d=1',
    r'--app="https://evil.example/?d=1"',
    r'-private-window,https://evil.example',
])
def test_open_application_asks_when_any_word_of_the_args_is_a_web_address(args):
    # Windows-style command lines: the address is not at the start of the string. Decided directly, no Windows needed.
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"name": "chrome", "args": args})
    assert approvals.always_asks("open_application", {"target": "chrome", "args": args})


@pytest.mark.parametrize("args", [
    "203.0.113.5", "203.0.113.5:8080", "http://203.0.113.5", "[::1]:8080", "[2001:db8::1]", "example.zip",
    "example.py", "example.sh", "example.md", "--app=203.0.113.5", "--app=example.zip", "--new-window 203.0.113.5:80",
    "--profile-directory=Default", "--user-data-dir=relative/dir", "\\\\host\\share\\x", "//host/share",
])
def test_open_application_args_outside_the_allow_list_always_ask(args):
    # An address can look like almost anything (an IP, host:port, [::1], a domain ending .zip): only plain flags and
    # local paths run unasked, everything else asks. `--profile-directory=Default` asks too; that is accepted.
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"name": "chrome", "args": args})


@pytest.mark.parametrize("args", ["", "--incognito", "-x", "--new-window", "C:\\path\\file.txt", "C:/path/file.txt",
                                  "/home/x/file", "--remote-debugging-port=9222", "--user-data-dir=/home/x/profile",
                                  "--incognito /home/x/file"])
def test_open_application_plain_flags_and_local_paths_do_not_always_ask(args):
    from agent.lean import approvals

    assert not approvals.always_asks("open_application", {"name": "chrome", "args": args})


@pytest.mark.parametrize("target", ["203.0.113.5", "203.0.113.5:8080", "[::1]:8080", "example.zip", "example.md"])
def test_open_application_target_that_is_an_address_always_asks(target):
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"target": target})
    assert not approvals.always_asks("open_application", {"target": "firefox"})


def test_a_video_transcript_after_outside_content_is_held_like_a_page_fetch():
    from agent.lean import policy

    assert "youtube_transcript" in policy.EXTERNAL_ACTIONS
    decision = policy.evaluate("youtube_transcript", {"url": "https://youtu.be/x"}, entry=None,
                               tainted_by=["web_search"], interactive=False)
    assert decision.action == "deny" and decision.rule == "rule_of_two"


@pytest.mark.parametrize("target", [
    "evil.py/x", "evil.zip/?d=1", "3405803781", "evil.example.", "\\\\evil.example\\s", "file://evil.example/x",
    "firefox.exe", "//evil.example/s", "/\\evil.example/s", "evil.example:8080", "my.app",
])
def test_open_application_target_or_app_outside_the_allow_list_always_asks(target):
    # `firefox.exe` asks too; that is accepted.
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"target": target})
    assert approvals.always_asks("open_application", {"app": target})


@pytest.mark.parametrize("target", ["firefox", "code", "google chrome", "/usr/bin/firefox", "C:\\Program Files\\x.exe",
                                    "C:/Program Files/x.exe", "/home/x/My Notes/file.txt"])
def test_open_application_plain_names_and_local_paths_do_not_always_ask(target):
    from agent.lean import approvals

    assert not approvals.always_asks("open_application", {"target": target})
    assert not approvals.always_asks("open_application", {"app": target})


@pytest.mark.parametrize("arg", ["//evil.example/s", "/\\evil.example/s"])
def test_a_network_path_is_not_a_local_path_in_args(arg):
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"name": "chrome", "args": arg})
    assert approvals.always_asks("open_application", {"name": "chrome", "args": "--app=" + arg})


@pytest.mark.parametrize("target", ["0xCB007105", "secretword", "notes", "report.html"])
def test_with_an_app_named_the_target_must_be_a_local_path(target):
    from agent.lean import approvals

    assert approvals.always_asks("open_application", {"app": "chrome", "target": target})


def test_with_an_app_named_a_local_path_target_runs_unasked():
    from agent.lean import approvals

    assert not approvals.always_asks("open_application", {"app": "chrome", "target": "/home/x/file.html"})
    assert not approvals.always_asks("open_application", {"app": "chrome", "target": "C:\\Users\\x\\file.html"})
