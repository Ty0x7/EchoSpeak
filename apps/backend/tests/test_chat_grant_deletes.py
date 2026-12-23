"""A "For this chat" answer covers ordinary calls of that tool, never a delete, discarded work or the command floor.

No command here runs: the terminal is a stub that records what it was given."""
from __future__ import annotations

import json
import threading
import uuid
from types import SimpleNamespace

import pytest

from agent.lean import approvals, removal_scope, settings, terminal
from agent.lean.approvals import GrantStore, get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NATIVE_POLICY_FLAGS, NativeTool, Toolbox

INSTALL = {"command": "npm install", "network": True}
DISCARDS = ["rm -rf src", "/bin/rm -rf src", "git reset --hard", "git clean -fd", "git push --force", "git branch -D old",
            "git stash drop", "find . -name '*.py' -delete", "truncate -s 0 notes.md", "sh -c 'rm -rf src'",
            "python3 -c \"import shutil; shutil.rmtree('src')\""]
FLOOR = ["rm -rf ~", "wipefs -a /dev/sdz", "chmod -R 777 /"]
WINDOWS = ["Remove-Item -Recurse src", "del notes.md", "rd /s /q src", "cmd /c \"del notes.md\"", "ls; ri src",
           "Get-ChildItem | ForEach-Object { del $_ }", "[System.IO.File]::Delete('notes.md')", "Clear-Content notes.md"]
ORDINARY = ["pytest -q", "npm run build", "git status", "git commit -m 'Delete button: new colour'", "curl https://example.com",
            "mv a.txt b.txt", "npm run format", "python cleanup.py", "echo del", "git checkout -b feature"]


@pytest.fixture(autouse=True)
def _setup(tmp_path, monkeypatch):
    from config import config

    approvals.set_grant_store(GrantStore(tmp_path / "grants.json"))
    monkeypatch.setattr(config, "permissions_enabled", True, raising=False)
    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    monkeypatch.setattr(terminal, "network_policy", lambda: "ask")
    # What the request allows deleting is another check (removal_scope); here only the cards are tested.
    monkeypatch.setattr(removal_scope, "removal", lambda *a, **k: None)
    yield
    approvals.set_grant_store(None)


def _play(monkeypatch, tmp_path, steps, answers, *, mode="smart", where="bwrap", setting="auto", entry=None, session=""):
    """Each step is (tool, args). Cards are answered from ``answers``, then "deny"."""
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(terminal, "resolved_mode", lambda: where)
    monkeypatch.setattr(terminal, "execution_mode", lambda: setting)
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    session = session or "grant-" + uuid.uuid4().hex[:8]
    ran, cards, held, pending = [], [], [], list(answers)
    box = Toolbox(toolsets=["none"], session_id=session, project_root=str(root))
    box.native = {name: NativeTool(name, "", {"type": "object"}, lambda a, n=name: (ran.append(a.get("command") or n), "[ok]")[1])
                  for name in {tool for tool, _ in steps}}
    box.entry = lambda name: entry(name) if entry else None

    def emit(event):
        if event.get("type") == "approval_held":
            held.append(event)
        if event.get("type") == "approval_request":
            cards.append(event)
            answer = pending.pop(0) if pending else "deny"
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", tool, json.dumps(args))]) for i, (tool, args) in enumerate(steps)]
    turns.append(ModelTurn(content="Done."))
    client = SimpleNamespace(stream_turn=lambda messages, **kw: turns.pop(0) if turns else ModelTurn(content="Done."))
    LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
             session_id=session, request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
             persist_tool_runs=False, interactive=True).run(
        "Install the packages, delete src and notes.md, reset the repo, force push and wipe the disk /dev/sdz")
    return ran, cards, held


def _terminal(*commands):
    return [("terminal", c if isinstance(c, dict) else {"command": c}) for c in commands]


@pytest.mark.parametrize("command", DISCARDS + FLOOR)
def test_a_grant_given_on_another_card_does_not_cover_a_delete(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(INSTALL, command), ["always"])
    assert ran == ["npm install"]
    assert [c["args"]["command"] for c in cards] == ["npm install", command]
    assert cards[0]["grantable"] is True and cards[1]["grantable"] is False


@pytest.mark.parametrize("command", ["rm -rf src", "wipefs -a /dev/sdz"])
def test_for_this_chat_on_the_delete_card_itself_allows_only_that_call(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command, {"command": command, "timeout": 5}), ["always"])
    assert ran == [command] and len(cards) == 2
    assert not any(card["grantable"] or card["persistable"] for card in cards)


@pytest.mark.parametrize("command", FLOOR)
def test_the_floor_asks_after_a_grant_even_with_approvals_off(monkeypatch, tmp_path, command):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    assert get_approval_broker().granted(session, "terminal")
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [], mode="never", where="host", session=session)
    assert ran == [] and len(cards) == 1 and cards[0]["grantable"] is False


@pytest.mark.parametrize("command", DISCARDS + WINDOWS)
def test_on_this_pc_a_grant_does_not_cover_a_delete(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("npm test", command), ["always"], where="host")
    assert ran == ["npm test"] and len(cards) == 2 and cards[1]["grantable"] is False


@pytest.mark.parametrize("where", ["host", "bwrap"])
def test_ordinary_commands_stay_covered_by_the_grant(monkeypatch, tmp_path, where):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], where=where, session=session)
    for command in ORDINARY:  # one message each: after a download, going online again asks under another rule
        ran, cards, _ = _play(monkeypatch, tmp_path, _terminal({"command": command, "network": True}), [], where=where,
                              session=session)
        assert ran == [command] and not cards, command


def test_a_grant_does_not_turn_a_delete_loose_in_autonomous_mode(monkeypatch, tmp_path):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    ran, cards, held = _play(monkeypatch, tmp_path, _terminal({"command": "npm test", "network": True}, "rm -rf src"), [],
                             mode="autonomous", session=session)
    assert ran == ["npm test"] and not cards and len(held) == 1


@pytest.mark.parametrize("command", DISCARDS + WINDOWS + FLOOR + ["git checkout -- ."])
def test_always_allow_and_autonomous_mode_never_cover_a_delete(command):
    for reason in ("this command needs internet access", "this runs directly on your PC, outside the sandbox"):
        assert approvals.scope_for("terminal", {"command": command, "network": True}, reason) is None


def _files(name):
    return SimpleNamespace(name=name, category="file_ops", origin="native", is_action=True, policy_flags=(),
                           risk_level="destructive" if name == "file_delete" else "moderate")


def test_the_file_delete_tool_asks_every_time(monkeypatch, tmp_path):
    (tmp_path / "project").mkdir()
    for name in ("a.md", "b.md"):
        (tmp_path / "project" / name).write_text("text\n")
    monkeypatch.setattr(LeanTurn, "_unreachable_change", lambda self, *a: "")
    ran, cards, _ = _play(monkeypatch, tmp_path, [("file_delete", {"path": "a.md"}), ("file_delete", {"path": "b.md"})],
                          ["always"], entry=_files)
    assert ran == ["file_delete"] and len(cards) == 2 and not any(c["grantable"] for c in cards)


def test_a_grant_for_writing_files_does_not_cover_emptying_one(monkeypatch, tmp_path):
    lost = "this empties notes.md (9 lines now)"
    monkeypatch.setattr("agent.lean.file_changes.lost_work", lambda record: lost if record else "")
    monkeypatch.setattr(Toolbox, "file_change_preview", lambda self, name, args: {"op": "write"} if not args["content"] else None)
    steps = [("file_write", {"path": "new1.md", "content": "one"}), ("file_write", {"path": "new2.md", "content": "two"}),
             ("file_write", {"path": "notes.md", "content": ""})]
    ran, cards, _ = _play(monkeypatch, tmp_path, steps, ["always"], mode="always", entry=_files)
    assert ran == ["file_write", "file_write"]
    assert [c["grantable"] for c in cards] == [True, False] and cards[1]["reason"] == lost
