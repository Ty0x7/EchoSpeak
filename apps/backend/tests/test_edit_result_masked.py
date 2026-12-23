"""Changing a secrets file shows it as reading it does: no tool result, change record, card or saved line carries a
value from the file (made-up values throughout)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.lean.coding import coding_tools
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.secret_files import HIDDEN
from agent.lean.toolbox import NativeTool, Toolbox
from tests.test_harness_eval_findings import Client, _owner_setup, _turn  # noqa: F401 (autouse)
from tests.test_repeat_read_guard import compacted  # noqa: F401 (autouse)

FAKE = ("abcd1234efgh", "zyxw9876vuts", "madeupword77", "c2VjcmV0c2VjcmV0c2VjcmV0")
ENV = ("API_TOKEN=abcd1234efgh\nDEBUG=true\nexport DB_PASSWORD='zyxw9876vuts'\n# OLD_KEY=madeupword77\n"
       "c2VjcmV0c2VjcmV0c2VjcmV0\n")


def _write(args):
    from agent.tools import _tool_execution_context, file_write

    token = _tool_execution_context.set({**(_tool_execution_context.get() or {}), "allowed_tool_names": ["file_write"]})
    try:
        return file_write.invoke(args)
    finally:
        _tool_execution_context.reset(token)


def _clean(*shown) -> None:
    text = "\n".join(s if isinstance(s, str) else json.dumps(s, ensure_ascii=False, default=str) for s in shown)
    assert not [value for value in FAKE if value in text], text


@pytest.fixture()
def box(tmp_path):
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    (tmp_path / "settings.txt").symlink_to(".env")
    (tmp_path / "plain.txt").write_text(ENV, encoding="utf-8")
    (tmp_path / ".env.linked").symlink_to("plain.txt")
    made = Toolbox(extra_tools=coding_tools(), session_id="t", project_root=str(tmp_path))
    made.native = {**made.native, "file_write": NativeTool("file_write", "w", {"type": "object", "properties": {}}, _write)}
    return made


SECRET = [".env", "settings.txt", ".env.linked"]  # the file, a link to it, and a link with a secrets name

# ── file_edit ──


@pytest.mark.parametrize("path", SECRET)
@pytest.mark.parametrize("old", ["DEBUG=true", "  DEBUG=true  "])  # an exact match and a loose one
def test_an_edit_shows_the_lines_around_it_without_values(box, tmp_path, path, old):
    result = box.run("file_edit", {"path": path, "old_text": old, "new_text": "DEBUG=false"})
    assert result.ok and "DEBUG=false" in (tmp_path / path).read_text(encoding="utf-8")
    _clean(result.output, result.meta)
    assert "(1 replacement)" in result.output and "-DEBUG=true\n+DEBUG=false" in result.output
    assert f" API_TOKEN={HIDDEN}" in result.output and "@@ -1," in result.output


def test_an_edit_of_the_value_itself_shows_neither_value(box):
    result = box.run("file_edit", {"path": ".env", "old_text": "abcd1234efgh", "new_text": "zyxw9876vuts"})
    _clean(result.output, result.meta)
    assert f"-API_TOKEN={HIDDEN}\n+API_TOKEN={HIDDEN}" in result.output
    rows = [row for hunk in result.meta["file_change"]["hunks"] for row in hunk["lines"]]
    assert ["-", f"API_TOKEN={HIDDEN}"] in rows and ["+", f"API_TOKEN={HIDDEN}"] in rows
    assert (result.meta["file_change"]["added"], result.meta["file_change"]["removed"]) == (1, 1)


@pytest.mark.parametrize("path", SECRET)
@pytest.mark.parametrize("old", ["DEBUG=true\nexport DB_PASSWORD='guess'", "API_TOKEN=abcd1234efgx"])
def test_a_missed_edit_names_the_place_without_its_value(box, path, old):
    result = box.run("file_edit", {"path": path, "old_text": old, "new_text": "x"})
    assert not result.ok and "closest match" in result.output and HIDDEN in result.output
    _clean(result.output, result.meta)
    assert "can't be part of old_text" in result.output


def test_key_material_in_a_diff_is_hidden(box, tmp_path):
    (tmp_path / "server.pem").write_text("-----BEGIN PRIVATE KEY-----\nc2VjcmV0c2VjcmV0c2VjcmV0\nmadeupword77\n"
                                         "-----END PRIVATE KEY-----\n# note\n", encoding="utf-8")
    result = box.run("file_edit", {"path": "server.pem", "old_text": "# note", "new_text": "# other"})
    assert result.ok and "+# other" in result.output
    _clean(result.output, result.meta)


def test_an_ordinary_file_is_shown_as_before(box, tmp_path):
    (tmp_path / "app.py").write_text("API_TOKEN = load()\nname = 'abcd1234efgh'\nDEBUG = True\n", encoding="utf-8")
    result = box.run("file_edit", {"path": "app.py", "old_text": "DEBUG = True", "new_text": "DEBUG = False"})
    assert " name = 'abcd1234efgh'" in result.output and HIDDEN not in json.dumps(result.meta) + result.output
    miss = box.run("file_edit", {"path": "app.py", "old_text": "name = 'abcd1234efgx'", "new_text": "x"})
    assert "file: name = 'abcd1234efgh'" in miss.output and "can't be part of" not in miss.output


# ── the other tools that change files ──


@pytest.mark.parametrize("path", SECRET)
@pytest.mark.parametrize("append", [False, True])
def test_a_write_does_not_repeat_the_values(box, path, append):
    result = box.run("file_write", {"path": path, "content": ENV, "append": append})
    assert result.ok and "chars to " in result.output and "DEBUG=true" in result.output
    _clean(result.output, result.meta)


def test_a_write_to_an_ordinary_file_is_shown_as_before(box):
    result = box.run("file_write", {"path": "notes.md", "content": "name: abcd1234efgh\n"})
    assert "name: abcd1234efgh" in result.output and "abcd1234efgh" in json.dumps(result.meta)


@pytest.mark.parametrize(("name", "args"), [
    ("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": "DEBUG=false"}),
    ("file_edit", {"path": ".env.linked", "old_text": "DEBUG=true", "new_text": "DEBUG=false"}),
    ("file_write", {"path": ".env", "content": "DEBUG=false\n"}),
    ("file_write", {"path": "settings.txt", "content": "DEBUG=false\n", "append": True}),
    ("file_delete", {"path": ".env"}),
    ("file_move", {"src": ".env", "dst": "moved.txt"}),
])
def test_the_change_on_the_card_and_the_record_after_it_hold_no_values(box, tmp_path, name, args):
    card = box.file_change_preview(name, args)
    assert card and card["status"] == "proposed" and (card["hunks"] or name == "file_move")
    _clean(card)
    snap = box._file_snapshot(name, args)
    if name == "file_delete":
        (tmp_path / ".env").unlink()
    elif name == "file_move":
        (tmp_path / ".env").rename(tmp_path / "moved.txt")
    else:
        box._run(name, args)
    from agent.lean import file_changes
    done = box._in_tool_context(lambda: file_changes.applied(snap, str(tmp_path)))
    assert done and done["status"] == "applied"
    _clean(done)


def test_a_missed_self_edit_shows_no_values(tmp_path, monkeypatch):
    from agent import tools
    from config import config

    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    monkeypatch.setattr(config, "allow_self_modification", True)
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tools, "_git_repo_precondition", lambda root: None)
    out = tools.self_edit.invoke({"file_path": ".env", "old_content": "missing", "new_content": "x"})
    assert "File starts with" in out and "DEBUG=true" in out
    _clean(out)


def test_undo_names_the_file_and_nothing_in_it(box, tmp_path, monkeypatch):
    from agent import checkpoints

    monkeypatch.setattr(checkpoints, "DATA_DIR", str(tmp_path / "data"), raising=False)
    box.run("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": "DEBUG=false"})
    _clean(box._in_tool_context(lambda: checkpoints.undo_last_change("t", str(tmp_path))))


# ── a whole turn: what the model is sent, the event stream (saved to disk) and the saved timeline ──


def _session(box, calls):
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, json.dumps(args))]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events: list = []
    turn = _turn(box, client, ["allow"] * 20, events)
    turn.run("Change the debug setting in .env and the database password.")
    return client, events, turn


def test_a_turn_that_edits_a_secrets_file_saves_and_sends_no_values(box, monkeypatch):
    from agent.lean import settings

    monkeypatch.setattr(settings, "approval_mode", lambda: "always")
    client, events, turn = _session(box, [
        ("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": "DEBUG=false"}),
        ("file_edit", {"path": ".env", "old_text": "DEBUG=false\nexport DB_PASSWORD='guess'", "new_text": "x"}),
    ])
    assert [e for e in events if e["type"] == "approval_request" and e.get("file_change")]
    assert [e for e in events if e["type"] == "tool_end" and e["meta"].get("file_change")]
    results = [m["content"] for call in client.calls for m in call if m.get("role") == "tool"]
    assert results
    _clean(results, events, turn.timeline)


def test_the_saved_copy_of_a_calls_arguments_holds_no_values(box, monkeypatch):
    _client, events, turn = _session(box, [
        ("file_write", {"path": "settings.txt", "content": ENV}),
        ("file_edit", {"path": ".env", "old_text": "abcd1234efgh", "new_text": "zyxw9876vuts"}),
    ])
    started = [e for e in events if e["type"] == "tool_start"]
    assert len(started) == 2 and "DEBUG=true" in started[0]["input"]
    _clean(started, turn.timeline)


def test_a_repeated_read_of_plain_lines_does_not_bring_the_rest_unmasked(box, tmp_path):
    (tmp_path / ".env").write_text("DEBUG=true\nPORT=8080\n" + ENV, encoding="utf-8")
    reads = [("file_read", {"path": ".env", "offset": first, "limit": count}) for first, count in ((1, 1), (2, 1), (1, 2), (1, 2))]
    client, events, turn = _session(box, reads)
    results = [[m for m in call if m.get("role") == "tool"][-1]["content"] for call in client.calls[1:]]
    assert any("already shown to you twice" in result for result in results)
    _clean(results, events, turn.timeline)


def test_a_repeated_read_through_a_link_with_a_secrets_name_stays_hidden(box, tmp_path):
    (tmp_path / "shared.txt").write_text("DEBUG=true\nPORT=8080\n" + ENV, encoding="utf-8")
    (tmp_path / ".env.shared").symlink_to("shared.txt")
    reads = [("file_read", {"path": ".env.shared", "offset": first, "limit": count}) for first, count in ((1, 1), (2, 1), (1, 2), (1, 2))]
    client, events, turn = _session(box, reads)
    results = [[m for m in call if m.get("role") == "tool"][-1]["content"] for call in client.calls[1:]]
    assert any("already shown to you twice" in result for result in results)
    _clean(results, events, turn.timeline)


def test_a_repeated_command_through_such_a_link_stays_hidden(box, tmp_path, monkeypatch):
    (tmp_path / "shared.txt").write_text("DEBUG=true\nPORT=8080\n" + ENV, encoding="utf-8")
    (tmp_path / ".env.shared").symlink_to("shared.txt")
    _client, _events, turn = _session(box, [])
    shown = f"{tmp_path / 'shared.txt'} (2 lines)\n     1| DEBUG=true"
    again = [turn._read_since_write(shown, 1, args={"command": "head -1 .env.shared"}) for _ in range(3)][-1]
    assert "already shown to you twice" in again
    _clean(again)


def test_a_second_missed_edit_does_not_advise_rewriting_a_secrets_file(box):
    miss = {"path": ".env", "old_text": "DEBUG=maybe\nPORT=1", "new_text": "x"}
    results = [box.run("file_edit", miss).output for _ in range(3)]
    assert "rewrite it with file_write" not in results[-1] and "one line at a time" in results[-1]
