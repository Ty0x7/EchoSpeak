"""Arguments sent as text ("false", "30", "discord") reach a tool as the type its own schema declares."""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from agent import notifications, reminders, routines
from agent.lean import coding
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from tests.test_lean_runtime import ScriptedClient

NOW = datetime(2026, 10, 23, 12, 0, tzinfo=timezone(timedelta(hours=-6)))


@pytest.fixture(autouse=True)
def _permissions_on(monkeypatch):
    from config import config

    for name in ("enable_system_actions", "allow_file_write"):
        monkeypatch.setattr(config, name, True)


def _box(*tools: NativeTool, root: str = "") -> Toolbox:
    box = Toolbox(toolsets=["none"], session_id="t", project_root=root)
    box.native = {tool.name: tool for tool in tools}
    return box


def _typed(**properties) -> Toolbox:
    """A toolbox with one tool, `probe`, that declares these parameters."""
    return _box(NativeTool("probe", "probe", {"type": "object", "properties": properties}, func=str))


def _run(box: Toolbox, name: str, args: dict):
    return box.run(*box.normalize_call(name, args))


# ── what went wrong ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("said, left", [("false", 2), ("False", 2), (False, 2), ("true", 0), (True, 0)])
def test_replace_all_as_text_means_what_it_says(tmp_path, said, left):
    target = tmp_path / "a.py"
    target.write_text("x = 1\ny = x\nx = 1\n")
    box = _box(*coding.coding_tools(), root=str(tmp_path))
    result = _run(box, "file_edit", {"path": str(target), "old_text": "x = 1", "new_text": "x = 2", "replace_all": said})
    assert target.read_text().count("x = 1") == left
    assert result.ok is (left == 0)          # two matches and no replace_all: the tool asks for a unique one


@pytest.fixture
def reminder_box(tmp_path, monkeypatch):
    manager = routines.RoutineManager(tmp_path / "routines")
    monkeypatch.setattr(routines, "_routine_manager", manager)
    monkeypatch.setattr(reminders, "_now", lambda: NOW)
    monkeypatch.setattr(reminders, "_available_channels", lambda: {"desktop", "discord"})
    notifications.reset()
    return _box(*reminders.tools("t"))


@pytest.mark.parametrize("said, kept", [("false", 2), ("true", 0)])
def test_all_matches_as_text_means_what_it_says(reminder_box, said, kept):
    for who in ("mum", "dad"):
        assert _run(reminder_box, "set_reminder", {"message": f"call {who}", "in_minutes": "30"}).ok
    _run(reminder_box, "cancel_reminder", {"reminder": "call", "all_matches": said})
    assert len(reminders.upcoming()) == kept


def test_one_channel_as_text_is_that_channel(reminder_box):
    result = _run(reminder_box, "set_reminder", {"message": "call mum", "in_minutes": 30, "channels": "discord"})
    assert result.ok and "Discord" in result.output and "Not sent to" not in result.output


# ── the conversion ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("spec, given, want", [
    ({"type": "boolean"}, " TRUE ", True),
    ({"type": "integer"}, "12", 12),
    ({"type": "integer"}, "-3", -3),
    ({"type": "number"}, "19.99", 19.99),
    ({"type": "number"}, "20", 20),
    ({"type": "array", "items": {"type": "string"}}, "all tests pass, no warnings", ["all tests pass, no warnings"]),
    ({"anyOf": [{"type": "boolean"}, {"type": "null"}]}, "false", False),
    ({"type": ["integer", "null"]}, "7", 7),
])
def test_clear_text_becomes_the_declared_type(spec, given, want):
    _, args = _typed(value=spec).normalize_call("probe", {"value": given})
    assert args["value"] == want and type(args["value"]) is type(want)


@pytest.mark.parametrize("spec, given", [
    ({"type": "string"}, "false"), ({"type": "string"}, "12"), ({"type": "string"}, "discord"),
    ({"type": "string"}, 12), ({"type": "string"}, False),
    ({"anyOf": [{"type": "string"}, {"type": "integer"}]}, "12"),        # text is one of the declared types
    ({"type": ["string", "boolean"]}, "false"),
    ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "false"),
    ({"anyOf": [{"type": "integer"}, {"type": "boolean"}]}, "12"),       # two possible readings: left to the tool
    ({"anyOf": [{"$ref": "#/$defs/Mode"}, {"type": "integer"}]}, "12"),
    ({"description": "untyped"}, "false"),
    ({"type": "boolean"}, True), ({"type": "boolean"}, None), ({"type": "integer"}, 5.0), ({"type": "string"}, "null"), ({"type": "string"}, "yes"), ({"type": "string"}, "30s"),
    ({"type": "array", "items": {"type": "string"}}, ["a", "b"]), ({"type": "array", "items": {"type": "string"}}, None),
    ({"type": "array", "items": {"type": "object"}}, "text"),
])
def test_everything_else_is_left_exactly_as_it_was(spec, given):
    _, args = _typed(value=spec).normalize_call("probe", {"value": given, "extra": "false"})
    assert args == {"value": given, "extra": "false"} and type(args["value"]) is type(given)


@pytest.mark.parametrize("spec, given, says", [
    ({"type": "boolean"}, "yes please", "true or false"),
    ({"type": "integer"}, "20 minutes", "whole number"),
    ({"type": "integer"}, "2.5", "whole number"),
    ({"type": "integer"}, [5], "whole number"),
    ({"type": "number"}, "$20", "a number"),
    ({"type": "array", "items": {"type": "string"}}, '["a", "b"]', "list"),
    ({"type": "array", "items": {"type": "string", "enum": ["desktop", "discord"]}}, "desktop, discord", '"desktop"'),
])
def test_unclear_text_is_an_error_that_says_what_to_send(spec, given, says):
    with pytest.raises(ValueError, match="value must be") as caught:
        _typed(value=spec).normalize_call("probe", {"value": given})
    assert says in str(caught.value)


@pytest.mark.parametrize("name, args", [
    ("ask_user", {"question": "Which?", "options": "Red|Blue"}),
    ("stock_history", {"symbols": "NVDA, AMD"}),
    ("task_list", {"tasks": "read it\nfix it"}),
    ("task_list", {"done": "step 2"}),
])
def test_tools_that_read_text_themselves_still_get_it(name, args):
    from agent.lean import ask, rich_tools, task_list, terminal

    tools = [ask.ask_user_tool(), *rich_tools.rich_tools(), *terminal.Terminal("").tools(),
             NativeTool("task_list", "", task_list.SCHEMA, func=str)]
    _, out = _box(*tools).normalize_call(name, dict(args))
    assert {key: out[key] for key in args} == args


# ── what small models write, and what the tool then does ────────────────────
def _terminal(args):
    from agent.lean.terminal import _timeout

    return (_timeout(args.get("timeout")), bool(args.get("network")),
            str(args.get("background") or "").lower() in {"true", "1", "yes"})


def _read(args):
    first = coding.file_read({"path": args["path"], **{k: v for k, v in args.items() if k in {"offset", "limit"}}})
    return [int(n) for n in re.findall(r"(?m)^\s*(\d+)\| ", first)]


# (tool, argument, what the model wrote, what the tool did with that text before, what it does now)
SPELLINGS = [
    ("terminal", "timeout", "120s", (120, False, False), (120, False, False)),
    ("terminal", "timeout", "30 seconds", (120, False, False), (30, False, False)),   # was read as the default
    ("terminal", "timeout", "30.0", (120, False, False), (30, False, False)),
    ("terminal", "timeout", "none", (120, False, False), (120, False, False)),
    ("terminal", "timeout", "", (120, False, False), (120, False, False)),
    ("terminal", "network", "yes", (120, True, False), (120, True, False)),
    ("terminal", "network", "on", (120, True, False), (120, True, False)),
    ("terminal", "network", "1", (120, True, False), (120, True, False)),
    ("terminal", "network", "no", (120, True, False), (120, False, False)),           # was read as yes
    ("terminal", "network", "off", (120, True, False), (120, False, False)),
    ("terminal", "network", "0", (120, True, False), (120, False, False)),
    ("terminal", "network", "null", (120, True, False), (120, False, False)),
    ("terminal", "background", "yes", (120, False, True), (120, False, True)),
    ("terminal", "background", "no", (120, False, False), (120, False, False)),
    ("file_read", "offset", "null", [1, 2, 3], [1, 2, 3]),
    ("file_read", "offset", "None", [1, 2, 3], [1, 2, 3]),
    ("file_read", "offset", "2", [2, 3], [2, 3]),
    ("file_read", "limit", "", [1, 2, 3], [1, 2, 3]),
    ("file_read", "limit", "null", [1, 2, 3], [1, 2, 3]),
]


@pytest.mark.parametrize("name, key, said, before, now", SPELLINGS)
def test_a_spelling_with_one_meaning_keeps_working(tmp_path, name, key, said, before, now):
    from agent.lean import terminal

    target = tmp_path / "a.txt"
    target.write_text("one\ntwo\nthree\n")
    box = _box(*coding.coding_tools(), root=str(tmp_path))
    schema = {"type": "object", "properties": {
        "command": {"type": "string"}, "network": {"type": "boolean"}, "background": {"type": "boolean"},
        "timeout": next(t for t in terminal.Terminal("").tools() if t.name == "terminal").parameters["properties"]["timeout"]}}
    box.native["terminal"] = NativeTool("terminal", "", schema, func=str)
    does = {"terminal": _terminal, "file_read": lambda args: box._in_tool_context(lambda: _read(args))}[name]
    args = {"command": "ls"} if name == "terminal" else {"path": str(target)}
    assert does({**args, key: said}) == before
    assert does(box.normalize_call(name, {**args, key: said})[1]) == now


@pytest.mark.parametrize("said, left", [("no", 2), ("off", 2), ("none", 2), ("yes", 0), ("on", 0)])
def test_replace_all_reads_the_same_words(tmp_path, said, left):
    target = tmp_path / "a.py"
    target.write_text("x = 1\ny = x\nx = 1\n")
    _run(_box(*coding.coding_tools(), root=str(tmp_path)), "file_edit",
         {"path": str(target), "old_text": "x = 1", "new_text": "x = 2", "replace_all": said})
    assert target.read_text().count("x = 1") == left


def test_a_seconds_suffix_only_counts_where_the_argument_is_in_seconds():
    with pytest.raises(ValueError, match="whole number"):
        _typed(limit={"type": "integer", "description": "Number of lines"}).normalize_call("probe", {"limit": "120s"})
    for said in ("2 minutes", "soon", "1.5s"):
        with pytest.raises(ValueError, match="whole number"):
            _typed(wait_seconds={"type": "integer"}).normalize_call("probe", {"wait_seconds": said})


def test_not_given_is_only_for_an_optional_argument():
    box = _box(NativeTool("probe", "", {"type": "object", "required": ["at"], "properties": {"at": {"type": "integer"}}}, str))
    with pytest.raises(ValueError, match="at must be a whole number"):
        box.normalize_call("probe", {"at": "null"})


@pytest.mark.parametrize("name, args, key", [
    ("terminal", {"command": "curl https://example.com"}, "network"),
    ("file_move", {"src": "a", "dst": "b"}, "overwrite"), ("file_copy", {"src": "a", "dst": "b"}, "overwrite"),
    ("file_delete", {"path": "a"}, "recursive"),
])
@pytest.mark.parametrize("mode", ["smart", "always"])
def test_a_word_is_approved_exactly_like_the_value_it_means(monkeypatch, name, args, key, mode):
    from agent.lean import approvals, policy, settings, terminal
    from agent.tools import TOOL_METADATA, get_available_tools
    from agent.tool_registry import ToolRegistry

    ToolRegistry.register_from_metadata(get_available_tools(), TOOL_METADATA)
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(terminal, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(terminal, "network_policy", lambda: "ask")
    box = Toolbox(toolsets=["core"], session_id="t")
    box.native = {"terminal": NativeTool("terminal", "", {"type": "object", "properties": {
        "command": {"type": "string"}, "where": {"type": "string"}, "network": {"type": "boolean"}}}, str)}

    def verdict(value):
        _, call = box.normalize_call(name, {**args, key: value})
        entry = box.entry(name)
        decision = policy.evaluate(name, call, entry=entry, tainted_by="web_search", interactive=True, project_root="")
        return (call[key], approvals.tool_needs_approval(entry, name, call), decision.action, decision.rule,
                policy.is_external_action(name, entry, call))

    for words, value in ((("yes", "on", "true", "1"), True), (("no", "off", "false", "0"), False)):
        assert {verdict(word) for word in words} == {verdict(value)}
    if name == "terminal":
        assert verdict("yes")[1][0] is True and verdict("no")[1][0] is (mode == "always")


# ── registry tools, and tools that aren't ours ──────────────────────────────
def _registry_box(origin: str) -> Toolbox:
    class Args(BaseModel):
        content: str
        overwrite: bool = False
        note: str | None = None

    box = _box()
    box.entries = {"probe": SimpleNamespace(origin=origin, input_schema={}, func=SimpleNamespace(args_schema=Args))}
    return box


def test_a_registry_tool_of_ours_is_converted_too():
    _, args = _registry_box("native").normalize_call("probe", {"content": "false", "overwrite": "false", "note": "12"})
    assert args == {"content": "false", "overwrite": False, "note": "12"}
    # Its own validation explains what it can't read, so nothing is refused here.
    assert _registry_box("native").normalize_call("probe", {"overwrite": "maybe"})[1] == {"overwrite": "maybe"}


@pytest.mark.parametrize("origin", ["mcp", "connection", "skill"])
def test_an_external_tool_gets_exactly_what_was_sent(origin):
    sent = {"content": "12", "overwrite": "false", "note": "false"}
    assert _registry_box(origin).normalize_call("probe", dict(sent))[1] == sent


# ── the approval card and the loop ──────────────────────────────────────────
def test_the_call_that_is_shown_is_the_call_that_runs_and_errors_reach_the_model():
    ran = []
    tool = NativeTool("probe", "probe", {"type": "object", "properties": {"all": {"type": "boolean"}}},
                      func=lambda args: ran.append(args) or "ok")
    client = ScriptedClient([
        ModelTurn(tool_calls=[ToolCall("c1", "probe", '{"all": "maybe"}')]),
        ModelTurn(tool_calls=[ToolCall("c2", "probe", '{"all": "false"}')]),
        ModelTurn(content="Done."),
    ])
    events: list[dict] = []
    LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
             toolbox=_box(tool), session_id="t", request_id="r", execution_id="e", emit=events.append,
             cancel=threading.Event(), persist_tool_runs=False).run("go")
    refused = next(m for m in client.calls[1] if m.get("role") == "tool")["content"]
    assert "all must be true or false" in refused
    assert ran == [{"all": False}]
    assert [e["input"] for e in events if e["type"] == "tool_start"][-1] == '{"all": false}'
