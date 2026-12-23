"""A tool that did nothing says so to the harness, not only in its text; and a move or copy that replaces a file says so
on its card.

Found on 22 December 2026: "No checkpoints found. Nothing to undo.", "Path is not a directory." and a Discord message
that timed out counted as successes, so the turn's record said the work was done.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import checkpoints
from agent.lean import settings
from agent.lean.approvals import get_approval_broker
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import Toolbox, looks_failed
from agent.tools import checkpoint_undo, discord_send_channel, file_copy, file_list, file_move
from config import config
from tests.test_lean_runtime import ScriptedClient, _Entry, _turn


@pytest.fixture
def root(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.txt").write_text("new\n")
    (project / "b.txt").write_text("old\n")
    (project / "Folder").mkdir()
    (project / "Folder" / "a.txt").write_text("old too\n")
    for name in ("enable_system_actions", "allow_file_write", "permissions_enabled"):
        monkeypatch.setattr(config, name, True, raising=False)
    monkeypatch.setattr(checkpoints, "CHECKPOINTS_DIR", tmp_path / "checkpoints")
    return project


def _box(root: Path, **tools) -> Toolbox:
    box = Toolbox(toolsets=["none"], session_id="honest", project_root=str(root))
    for name, func in tools.items():
        box.entries[name] = SimpleNamespace(func=func, description=name, is_action=True, risk_level="moderate",
                                            category="file_ops", origin="", policy_flags=[])
    return box


# ── the results ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_real_tools_refusals_are_failures(root):
    box = _box(root, checkpoint_undo=checkpoint_undo, file_list=file_list, file_move=file_move)
    for name, args, says in [("checkpoint_undo", {}, "Nothing to undo"),
                             ("file_list", {"path": "a.txt"}, "not a directory"),
                             ("file_move", {"src": "a.txt", "dst": "b.txt"}, "already exists")]:
        result = box.run(name, args)
        assert says in result.output and not result.ok and result.outcome == "failed", (name, result)
        assert not result.uncertain  # nothing ran, so nothing is left to check


@pytest.mark.parametrize("problem", ["backup", "history", "project folder", "itself"])
@pytest.mark.parametrize("name", ["file_write", "file_edit", "file_move", "file_copy", "file_delete"])
def test_a_refused_change_holds_nothing_up(root, tmp_path, monkeypatch, name, problem):
    """"Nothing was changed" is certain: later changes in the project don't wait for the owner to check it."""
    from agent.lean.coding import file_edit
    from agent.lean.toolbox import NATIVE_POLICY_FLAGS, NativeTool
    from agent.state import StateStore
    from agent.tools import file_delete, file_write

    moves = name in {"file_move", "file_copy"}
    if problem == "project folder" and name not in {"file_move", "file_delete"} or problem == "itself" and not moves:
        pytest.skip("not a refusal of this tool")
    args = {"file_write": {"path": "b.txt", "content": "x"}, "file_edit": {"path": "b.txt", "old_text": "old", "new_text": "x"},
            "file_delete": {"path": "b.txt"}}.get(name, {"src": "a.txt", "dst": "b.txt", "overwrite": True})
    if problem == "project folder":
        args = {"path": str(root), "recursive": True} if name == "file_delete" else {"src": str(root), "dst": "Folder/x"}
    elif problem == "itself":
        args = {**args, "dst": "a.txt"}
    elif problem == "backup":
        monkeypatch.setattr(checkpoints, "_copy_entry", _full_disk)
    else:
        monkeypatch.setattr(checkpoints, "_record", lambda entries: False)
    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    box = _box(root, file_write=file_write, file_move=file_move, file_copy=file_copy, file_delete=file_delete)
    box.native["file_edit"] = NativeTool("file_edit", "", {"type": "object"}, file_edit)
    result = box.run(name, args)
    assert "nothing was changed" in result.output.lower(), result.output
    assert not result.ok and not result.uncertain
    assert (root / "b.txt").read_text() == "old\n" and (root / "a.txt").read_text() == "new\n"

    ledger = StateStore(tmp_path / "state").coordination
    work = ledger.claim(ledger.create(objective="x", agent_id="echo", project_id="p", session_id="s", tools=[name])["id"], session_id="s")
    action = ledger.action_intent(work, "c1", name, args, read_only=False)
    ledger.action_result(action, ok=result.ok, outcome=result.outcome, uncertain=result.uncertain)
    assert ledger.action_intent(work, "c2", name, args, read_only=False)   # refused with PermissionError while something is held


def _full_disk(*_args, **_kwargs):
    raise OSError(28, "No space left on device")


NOT_DONE = [
    "Playwright browsers not available. Run: playwright install chromium",
    "Desktop automation is only supported on Windows.",
    "notepad_write is only supported on Windows.",
    "open_chrome is only supported on Windows.",
    "Notepad opened and artifact saved to C:\\a.txt, but typing failed: no window",
    "Path is not a directory.",
    "Path is a directory: /p/src. Use file_list to list children.",
    "Binary file detected; text read skipped.",
    "Command is empty.",
    "ExitCode=124\nStatus=timeout\nMode=host\nReason=Command timed out after 5s.",
    "Discord bot is not enabled. To enable: set ALLOW_DISCORD_BOT=true and configure DISCORD_BOT_TOKEN, then restart the API.",
    "Discord bot is not running. Make sure the bot is started and connected to Discord.",
    "Discord bot is still connecting. Try again in a few seconds.",
    "Discord bot event loop is unavailable right now.",
    "Discord bot loop is not running right now.",
    "The bot is not connected to any Discord servers.",
    "'general' is not a text channel.",
    "Timed out reading messages from #general on 'Home' after 30 seconds.",
    "Timed out sending message to #general on 'Home'.",
    "Message content is required.",
    "Message is empty.",
    "Unknown Discord recipient 'sam'. Add it via discord_contacts_add(key=\"sam\")",
    "Discord recipient 'sam' exists but has a blank URL in DISCORD_CONTACTS_PATH.",
    "Discord Web is not logged in. Re-run with headless=false",
    "Discord UI did not load properly. Try again or run with headless=false.",
    "Found user 'sam' but no messages in DM. Send a message first, then retry.",
    "Discovered DM URL https://discord.com/channels/@me/1 but failed to save: disk full",
    "No messages found (Discord UI not loaded or selectors changed).",
    "Email integration is not enabled.",
    "Not a file: x.py",
    "Not a directory: x",
    "Path must be within project root. Got: /etc",
    "File has 10 lines. Start line 40 is out of range.",
    "Search timed out. Try a more specific path or pattern.",
    "No checkpoints found. Nothing to undo.",
    "No checkpoint exists for this thread and project scope. Nothing to undo.",
    "Invalid checkpoint entry. Undo failed.",
    "Backup file 1_a.txt.bak not found. Re-run undo if older checkpoints exist.",
    "Checkpoint path is outside the current thread project scope. Undo blocked.",
    "Checkpoint scope could not be verified. Undo blocked.",
    "The undo history can't be read (damaged). Nothing was undone.",
    "a.txt was left as it is. Its backup was made by an older version, which saved some files with characters missing",
    "Skill 'x' already exists at /s/x. Use a different name",
    "Skill 'x' was not found.",
    "Skill review blocked: disposable validation evidence is required.",
    "Skill **x** is still experimental/draft. Complete an approved skill_review first.",
    "Skill **x** failed activation validation: no manifest",
    "🤖 **Remote Agent Response** (task: `t1`, status: failed)\n\nI could not do it",
    "[stopped after 5s · sandbox · /p]\n(no output)\nIt was stopped because 4 background processes are already running",
    "Give a query.",
]
DONE = [
    "Successfully reverted a.txt to last checkpoint.",
    "Message sent to #general on 'Home' via bot account.",
    "No emails found.", "No messages found.", "No recent human messages found in #general on 'Home'.",
    "No matches found for pattern: x", "No reminders are set.", "No search results found.",
    "ExitCode=0\nStatus=pass\nMode=host",
    "Read 20 of 20 chars from /p/a.txt\nPath is not a directory.",
    "Opened Notepad, typed 4 chars, and saved artifact: C:\\a.txt",
    "Found 3 matches:\nNot a file: x",
    "File has been saved.", "Skill **x** passed review and remains DISABLED.",
    "🤖 **Remote Agent Response** (task: `t1`, status: completed)\n\nThe build failed",
    "Discovered and saved Discord contact 'sam' -> https://discord.com/channels/@me/1",
    "[running · process ab12 · sandbox · /p]\nOutput so far:",
]


@pytest.mark.parametrize("text", NOT_DONE)
def test_a_result_that_says_nothing_was_done_is_a_failure(text):
    assert looks_failed(text)


@pytest.mark.parametrize("text", DONE)
def test_real_results_and_empty_answers_stay_successes(text):
    assert not looks_failed(text)


def test_a_message_that_timed_out_may_have_been_sent(root, monkeypatch):
    """Not done, and not known either: the work ledger must not send it again by itself."""
    loop = asyncio.new_event_loop()
    channel = SimpleNamespace(name="general")
    guild = SimpleNamespace(name="Home", text_channels=[channel])
    bot = SimpleNamespace(client=SimpleNamespace(guilds=[guild]), is_running=lambda: True, get_loop=lambda: loop)

    class Late:
        def result(self, timeout=None):
            raise concurrent.futures.TimeoutError

        def cancel(self):
            return False

    def schedule(coroutine, _loop):
        coroutine.close()
        return Late()

    _discord(monkeypatch, bot, channel)
    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", schedule)
    try:
        result = _box(root, discord_send_channel=discord_send_channel).run(
            "discord_send_channel", {"channel": "general", "message": "hi", "server": "Home"})
    finally:
        loop.close()
    assert result.output.startswith("Timed out sending message to #general"), result.output
    assert "may still have been sent" in result.output
    assert not result.ok and result.uncertain


def test_a_command_stopped_part_way_is_uncertain(root, monkeypatch):
    """It ran until it was stopped for want of a background slot, so running it again could repeat what it did."""
    from agent.lean.toolbox import NATIVE_POLICY_FLAGS, NativeTool

    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    said = ("[stopped after 5s · sandbox · /p]\n(no output)\n"
            "It was stopped because 8 background processes are already running: p1 (npm run dev).")
    box = _box(root)
    box.native["terminal"] = NativeTool("terminal", "", {"type": "object"}, lambda args: said)
    result = box.run("terminal", {"command": "python import.py"})
    assert not result.ok and result.outcome == "failed" and result.uncertain


def _discord(monkeypatch, bot, channel):
    """The bot module as discord_send_channel finds it, with a channel type the test's channel belongs to."""
    import types

    monkeypatch.setattr(config, "allow_discord_bot", True, raising=False)
    module = types.ModuleType("discord_bot")
    module.get_bot = lambda: bot
    monkeypatch.setitem(sys.modules, "discord_bot", module)
    discord = types.ModuleType("discord")
    discord.TextChannel = type(channel)
    monkeypatch.setitem(sys.modules, "discord", discord)


# ── the card ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _cards(monkeypatch, root, name, args) -> list[dict]:
    """The approval cards for one call of the real tool, answered with "deny" so nothing changes."""
    monkeypatch.setattr(settings, "approval_mode", lambda: "always")
    box = _box(root, file_move=file_move, file_copy=file_copy)
    monkeypatch.setattr(box, "entry", lambda _name: _Entry("moderate", True, "file_ops"))
    events: list[dict] = []
    turn = _turn(ScriptedClient([ModelTurn(tool_calls=[ToolCall("c1", name, json.dumps(args))]),
                                 ModelTurn(content="Stopped.")]), box, events)
    turn.interactive = True

    def emit(event):
        events.append(event)
        if event["type"] == "approval_request":
            threading.Timer(0.01, lambda: get_approval_broker().resolve(event["id"], "deny")).start()

    turn._emit = emit
    turn.run("Put a.txt over b.txt and into Folder over Folder/a.txt, replacing what is there")
    return [e for e in events if e["type"] == "approval_request"]


@pytest.mark.parametrize("name", ["file_move", "file_copy"])
@pytest.mark.parametrize("dst, replaced", [("b.txt", "b.txt"), ("Folder", "Folder/a.txt")])
def test_the_card_says_which_file_is_replaced(root, monkeypatch, name, dst, replaced):
    [card] = _cards(monkeypatch, root, name, {"src": "a.txt", "dst": dst, "overwrite": True})
    assert f"replaces the existing file {replaced}" in card["reason"]
    assert (root / replaced).read_text().startswith("old")


@pytest.mark.parametrize("args", [
    {"src": "a.txt", "dst": "c.txt", "overwrite": True},     # nothing there
    {"src": "a.txt", "dst": "b.txt"},                         # the tool will refuse
    {"src": "a.txt", "dst": "b.txt", "overwrite": "false"},
    {"src": "a.txt", "dst": "a.txt", "overwrite": True},     # refused: the same file
    {"src": "Folder", "dst": "b.txt", "overwrite": True},    # refused: a folder never replaces a file
])
def test_the_card_says_nothing_when_no_file_is_replaced(root, monkeypatch, args):
    for card in _cards(monkeypatch, root, "file_move", args):
        assert "replaces" not in card["reason"]


def test_a_link_at_the_destination_is_named_only_when_the_file_behind_it_is_replaced(root):
    """A copy writes into the file the link leads to; a move only takes the link's place, and that file stays."""
    (root / "link.txt").symlink_to(root / "b.txt")
    box = _box(root, file_copy=file_copy, file_move=file_move)
    args = {"src": "a.txt", "dst": "link.txt", "overwrite": True}
    assert box.replaced_file("file_copy", args) == "b.txt"
    assert box.replaced_file("file_move", args) == ""
    assert box.run("file_move", args).ok and (root / "b.txt").read_text() == "old\n"
