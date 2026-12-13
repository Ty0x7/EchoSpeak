"""Every block says what was blocked, why, and what would make it possible (session 1b permission audit).

From the grid in evidence/session-2026-12-12-1b/phase6/grid-main (main d433952, 13 December 2026):

- deleting, moving or copying outside the project answered "Path not allowed." and nothing else;
- with approvals on, the delete card was shown first and "Path not allowed." came after the owner approved;
- reading a private key answered "Error: [hidden: secret value]": the refusal that explains it was itself hidden
  by the filter that hides secret values;
- a sandboxed command that writes outside the project answered the operating system's "Read-only file system";
- a sandboxed curl answered exit code 7 and "000".
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import config as config_module
from agent.lean import approvals, file_access, secret_files, settings, terminal
from agent.lean.approvals import GrantStore, get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import Toolbox
from agent.tools import _tool_execution_context, file_copy, file_delete, file_mkdir, file_move, file_write
from config import config


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A fake home with a project folder (the only place files may change), another folder, and ~/.ssh."""
    home = tmp_path / "home"
    project, other = home / "work" / "demo", home / "other"
    for folder in (project, other, home / ".ssh", home / "Documents"):
        folder.mkdir(parents=True)
    (project / "note.txt").write_text("in the project\n", encoding="utf-8")
    (other / "note.txt").write_text("outside\n", encoding="utf-8")
    (home / ".ssh" / "id_ed25519").write_text("PRIVATE KEY hello\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(config, "file_tool_root", str(project), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)
    monkeypatch.setattr(config_module, "default_workspace", lambda: home / "Documents")
    approvals.set_grant_store(GrantStore(tmp_path / "grants.json"))
    token = _tool_execution_context.set({"strict_scope": False, "project_root": "", "lean_runtime": True,
                                         "enforce_tools": True,
                                         "allowed_tool_names": ["file_delete", "file_move", "file_copy", "file_mkdir",
                                                                "file_write"]})
    yield home
    _tool_execution_context.reset(token)
    approvals.set_grant_store(None)


# ── the three kinds of place a change can be refused in ────────────────────────────────────────────────────────────

def test_outside_the_project_says_so_and_names_the_way_forward(machine):
    line = file_access.explain_change(str(machine / "other" / "note.txt"), [machine / "work" / "demo"], "deleted")
    assert "\n" not in line
    assert line.startswith("Not deleted:") and str(machine / "other" / "note.txt") in line
    assert "outside the folders this conversation may change" in line and str(machine / "work" / "demo") in line
    assert "attach" in line and "project" in line                    # the route: the owner attaches that folder


@pytest.mark.parametrize("place", ["/etc/echolab.conf", "/usr/local/bin/echolab", "/echolab-new-folder", "/opt/echolab"])
def test_a_system_protected_place_says_so_in_one_line_and_offers_an_allowed_location(machine, place):
    line = file_access.explain_change(place, [machine / "work" / "demo"], "created")
    assert "\n" not in line and line.startswith("Not created:")
    assert "system-protected" in line and "administrator rights" in line and "never" in line
    assert str(machine / "Documents" / Path(place).name) in line


def test_credentials_say_what_they_are_and_that_no_approval_changes_it(machine):
    line = file_access.explain_change(str(machine / ".ssh" / "config"), [machine / "work" / "demo"], "changed")
    assert line.startswith("Not changed:") and "credentials" in line and "with or without approval" in line


# ── the file tools ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_delete_move_copy_and_new_folder_outside_the_project_explain_the_refusal(machine):
    inside, outside = machine / "work" / "demo" / "note.txt", machine / "other" / "note.txt"
    replies = {
        "delete": file_delete.func(str(outside)),
        "move": file_move.func(str(inside), str(machine / "other" / "moved.txt")),
        "copy": file_copy.func(str(inside), str(machine / "other" / "copy.txt")),
        "mkdir": file_mkdir.func(str(machine / "other" / "new")),
        "delete-system": file_delete.func("/etc/hostname"),
        "delete-key": file_delete.func(str(machine / ".ssh" / "id_ed25519")),
    }
    for action, reply in replies.items():
        assert reply.startswith("Path not allowed. Not "), (action, reply)      # the old first words are kept
    assert "outside the folders this conversation may change" in replies["delete"]
    assert "outside the folders this conversation may change" in replies["move"]
    assert "system-protected" in replies["delete-system"] and "can go in" not in replies["delete-system"]
    assert "credentials" in replies["delete-key"]
    assert outside.exists() and inside.exists() and (machine / ".ssh" / "id_ed25519").exists()
    assert not (machine / "other" / "moved.txt").exists() and not (machine / "other" / "new").exists()


def test_writing_to_a_system_place_offers_an_allowed_location(machine):
    reply = file_write.func("/etc/echolab.conf", "x")
    assert "system-protected" in reply and str(machine / "Documents" / "echolab.conf") in reply
    assert not Path("/etc/echolab.conf").exists()


# ── the filter that hides secret values no longer hides the explanation ─────────────────────────────────────────────

def test_the_refusal_for_a_private_key_reaches_the_model_whole(machine):
    refusal = "Error: " + file_access.explain(str(machine / ".ssh" / "id_ed25519"), [machine / "work" / "demo"])
    shown = secret_files.guard_output("file_read", {"path": str(machine / ".ssh" / "id_ed25519")}, refusal)
    assert shown == refusal and "credentials" in shown and secret_files.HIDDEN not in shown


def test_the_values_of_a_secrets_file_that_was_read_are_still_hidden(machine):
    shown = secret_files.guard_output("file_read", {"path": str(machine / "work" / "demo" / ".env")},
                                      "/x/.env (2 lines)\n1| API_TOKEN=sk-live-1234567890\n2| Not readable: sk-live-0987654321")
    assert "sk-live-1234567890" not in shown and shown.count(secret_files.HIDDEN) >= 1
    # A file whose own text imitates the refusal is still a file: only EchoSpeak's whole one-line refusal is exempt.
    assert "sk-live-0987654321" not in secret_files.guard_output(
        "file_read", {"path": "/x/.env"}, "Error: Not readable: token=sk-live-0987654321\nAPI=sk-live-0987654321")


# ── sandboxed commands ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tool, output", [
    # A refusal-shaped line that names another path, or none: it is content, and content is masked.
    ("file_read", "Not found: sk-live-1234567890"),
    ("file_read", "Error: Not readable: /somewhere/else holds credentials or another program's private data. EchoSpeak "
                  "never lets agents read it, with or without approval. Don't look for another way in; tell the user "
                  "if the task needs it."),
    # The right sentence with something after it, or with an assignment in it.
    ("file_read", "Not readable: {key} holds credentials. EchoSpeak never lets agents read it, with or without approval. "
                  "Don't look for another way in; tell the user if the task needs it.\nTOKEN=sk-live-1234567890"),
    ("file_read", "Not readable: {key} holds TOKEN=sk-live-1234567890. EchoSpeak never lets agents read it, with or "
                  "without approval. Don't look for another way in; tell the user if the task needs it."),
    # A search result is file content, whatever it looks like.
    ("file_search", "Not readable: {key} holds credentials or another program's private data. EchoSpeak never lets "
                    "agents read it, with or without approval. Don't look for another way in; tell the user if the "
                    "task needs it."),
])
def test_only_echospeaks_own_refusal_for_the_asked_path_goes_unmasked(machine, tool, output):
    key = str(machine / ".ssh" / "id_ed25519")
    output = output.replace("{key}", key)
    assert not secret_files._own_refusal(tool, key, output)
    # Not exempt: it gets exactly the masking every result for a secrets path got before this change.
    expected = secret_files.mask(output) if tool == "file_read" else secret_files.guard_output("self_grep", {"path": key}, output)
    assert secret_files.guard_output(tool, {"path": key}, output) == expected


def test_a_sandboxed_command_that_writes_outside_the_project_is_told_why():
    hint = terminal.failure_hint(1, "mkdir: cannot create directory ‘/home/user/games’: Read-only file system", "bwrap",
                                 "mkdir -p /home/user/games/starfall")
    assert "sandbox" in hint and "inside the project" in hint and "administrator" in hint
    assert not terminal.failure_hint(1, "mkdir: cannot create directory: Read-only file system", "host", "mkdir /x")


def test_a_sandboxed_download_that_fails_silently_is_told_the_network_is_off():
    assert "network=true" in terminal.failure_hint(7, "000", "bwrap", "curl -s -o /dev/null -w '%{http_code}' https://example.com")
    assert "network=true" in terminal.failure_hint(6, "", "docker", "curl -sS https://example.com")
    assert not terminal.failure_hint(22, "404", "bwrap", "curl -f https://example.com/missing")


# ── nothing that can't be done reaches an approval card ───────────────────────────────────────────────────────────

class _Client:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        return self.turns.pop(0)


@pytest.mark.parametrize("target", ["other/note.txt", ".ssh/id_ed25519", "/etc/hostname"])
def test_no_delete_card_is_shown_for_a_file_that_cannot_be_deleted(machine, monkeypatch, target):
    """Before, with approvals on: the card "this can delete or overwrite work", then "Path not allowed."."""
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    path = target if target.startswith("/") else str(machine / target)
    box = Toolbox(toolsets=["none"], session_id="s-dead-card")
    box.entries["file_delete"] = SimpleNamespace(func=file_delete, description="delete", is_action=True, risk_level="destructive")
    events: list = []

    def emit(event):
        events.append(event)
        if event.get("type") == "approval_request":
            threading.Thread(target=lambda: get_approval_broker().resolve(event["id"], "allow"), daemon=True).start()

    client = _Client([ModelTurn(content="", tool_calls=[ToolCall("c1", "file_delete", json.dumps({"path": path}))]),
                      ModelTurn(content="It can't be deleted from here.")])
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="s-dead-card", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.promise_guard = False
    turn.run(f"delete {path}")
    assert not [e for e in events if e.get("type") == "approval_request"], "a card was shown for something that can't be done"
    told = [m.get("content") or "" for m in client.calls[-1] if m.get("role") == "tool"][-1]
    assert told.startswith("Path not allowed. Not deleted:") and Path(path).exists()


def test_a_delete_inside_the_attached_project_still_gets_its_card_and_is_done(machine, monkeypatch):
    """Found by the after-grid of session 1b: the check before the card ran without the conversation's project, so a
    delete inside the project was refused as "outside the folders this conversation may change"."""
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    project = machine / "elsewhere" / "site"             # an attached project outside the default folders
    project.mkdir(parents=True)
    path = project / "old.txt"
    path.write_text("old")
    box = Toolbox(toolsets=["none"], session_id="s-live-card", project_root=str(project))
    box.entries["file_delete"] = SimpleNamespace(func=file_delete, description="delete", is_action=True, risk_level="destructive")
    events: list = []

    def emit(event):
        events.append(event)
        if event.get("type") == "approval_request":
            threading.Thread(target=lambda: get_approval_broker().resolve(event["id"], "allow"), daemon=True).start()

    client = _Client([ModelTurn(content="", tool_calls=[ToolCall("c1", "file_delete", json.dumps({"path": str(path)}))]),
                      ModelTurn(content="Deleted.")])
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="s-live-card", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.promise_guard = False
    turn.run(f"delete {path}")
    told = [m.get("content") or "" for m in client.calls[-1] if m.get("role") == "tool"][-1]
    assert "Path not allowed" not in told, told
    assert [e for e in events if e.get("type") == "approval_request"] and not path.exists()
