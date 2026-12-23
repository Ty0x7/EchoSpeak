"""An edit the owner makes to a file while its approval card is open is never written over."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

import pytest

from agent import state
from agent.lean import settings
from agent.lean.approvals import get_approval_broker
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from api.routes import lean
from tests.test_cut_read_overwrite import _permissions_on, _project, _tmp_is_readable  # noqa: F401 (fixtures)
from tests.test_lean_runtime import ScriptedClient, _Entry, _turn

OLD = "one\ntwo\n"
NEW = "one\ntwo\nthree\n"
OWNER = "one\ntwo\nadded by the owner\n"
OTHER = "another file\nwith two of its own\n"


@pytest.fixture
def play(tmp_path, monkeypatch):
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", store)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)

    def run(tool, args, during, *, files=None, reply="allow", work=False, again=None, link=False):
        """``during`` changes the project while the card is open; then the card is answered. With ``again``, the agent
        repeats the same call after ``again`` changed the project. ``link``: link.md leads to plan.md.
        ``run.cards`` lists the cards shown."""
        monkeypatch.setattr(settings, "approval_mode", lambda: "always")
        root = _project(tmp_path, {"plan.md": OLD} if files is None else files)
        (root / "drafts").mkdir()
        (root / "drafts" / "old.md").write_text(OLD)
        if link:
            (root / "link.md").symlink_to(root / "plan.md")

        def write(a):
            with (root / a["path"]).open("a" if a.get("append") else "w") as handle:
                handle.write(a["content"])
            return f"Wrote {a['path']}"

        def edit(a):
            text = (root / a["path"]).read_text()
            (root / a["path"]).write_text(text.replace(a["old_text"], a["new_text"]))
            return f"Edited {a['path']}"

        def delete(a):
            target = root / a["path"]
            shutil.rmtree(target) if target.is_dir() else target.unlink()
            return f"Deleted {a['path']}"

        session = run.session = "stale-" + uuid.uuid4().hex[:8]
        box = Toolbox(toolsets=["none"], session_id=session, project_root=str(root))
        box.native = {name: NativeTool(name, "", {"type": "object"}, func)
                      for name, func in {"file_write": write, "file_edit": edit, "file_delete": delete}.items()}
        monkeypatch.setattr(box, "entry", lambda name: _Entry("destructive", True, "file_ops"))
        events, errors = [], []
        run.cards = []
        calls = [ModelTurn(tool_calls=[ToolCall(f"c{i}", tool, json.dumps(args))]) for i in range(2 if again else 1)]
        client = ScriptedClient([*calls, ModelTurn(content="Done.")])
        if again:
            stream = client.stream_turn
            client.stream_turn = lambda messages, **kw: (len(client.calls) == 1 and again(root), stream(messages, **kw))[1]
        turn = _turn(client, box, events)
        turn.interactive, turn.session_id = True, session
        if work:
            coord = store.coordination
            turn.work_context = coord.claim(coord.create(
                objective="Update", agent_id="echo", tools=[tool], provenance={"project_root": str(root)})["id"])

        def answer(event):
            if len(run.cards) > 1:
                get_approval_broker().resolve(event["id"], "deny")
                return
            during(root)
            try:
                lean.decide_approval(event["id"], lean.ApprovalDecisionRequest(decision=reply))
            except Exception as exc:  # what the owner would see on the card
                errors.append(str(getattr(exc, "detail", exc)))
                get_approval_broker().resolve(event["id"], "deny")

        def emit(event):
            events.append(event)
            if event["type"] == "approval_request":
                run.cards.append(event["id"])
                threading.Timer(0.01, answer, [event]).start()

        turn._emit = emit
        turn.run("Update plan.md and link.md: add a line, or delete plan.md, the folder drafts and the folder new")
        output = next(e["output"] for e in events if e["type"] == "tool_end")
        return root, str(output), errors

    return run


def _owner_edits(root: Path) -> None:
    (root / "plan.md").write_text(OWNER)


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("reply", ["allow", "always"])
def test_a_write_does_not_replace_what_the_owner_typed_while_the_card_was_open(play, reply, work):
    root, output, errors = play("file_write", {"path": "plan.md", "content": NEW}, _owner_edits, reply=reply, work=work)
    assert (root / "plan.md").read_text() == OWNER
    assert "changed while its approval card was open" in output and "Read the file again" in output
    assert not errors


def test_a_delete_does_not_take_what_the_owner_typed_while_the_card_was_open(play):
    root, output, _ = play("file_delete", {"path": "plan.md"}, _owner_edits)
    assert (root / "plan.md").read_text() == OWNER and "changed while its approval card was open" in output


def test_a_file_the_owner_made_while_the_card_was_open_is_kept(play):
    root, output, _ = play("file_write", {"path": "plan.md", "content": NEW}, _owner_edits, files={})
    assert (root / "plan.md").read_text() == OWNER and "changed while its approval card was open" in output


def test_a_file_too_large_for_a_preview_is_compared_too(play, monkeypatch):
    monkeypatch.setattr("agent.lean.file_changes.MAX_READ_BYTES", 4)
    root, output, _ = play("file_write", {"path": "plan.md", "content": NEW}, _owner_edits)
    assert (root / "plan.md").read_text() == OWNER and "changed while its approval card was open" in output


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("during", [lambda root: None, lambda root: (root / "other.md").write_text("x"),
                                    lambda root: (root / "plan.md").write_text(OLD)],
                         ids=["untouched", "another file", "saved unchanged"])
def test_an_allowed_write_still_goes_through(play, during, work):
    root, output, errors = play("file_write", {"path": "plan.md", "content": NEW}, during, work=work)
    assert (root / "plan.md").read_text() == NEW and output.startswith("Wrote") and not errors


def test_edits_and_appends_go_on_top_of_what_the_owner_typed(play):
    root, _, _ = play("file_edit", {"path": "plan.md", "old_text": "two", "new_text": "2"}, _owner_edits)
    assert (root / "plan.md").read_text() == "one\n2\nadded by the owner\n"


def test_an_append_goes_after_what_the_owner_typed(play):
    root, _, _ = play("file_write", {"path": "plan.md", "content": "three\n", "append": True}, _owner_edits)
    assert (root / "plan.md").read_text() == OWNER + "three\n"


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("tool, args", [("file_edit", {"path": "plan.md", "old_text": "two", "new_text": "2"}),
                                        ("file_write", {"path": "plan.md", "content": "three\n", "append": True})])
def test_an_edit_or_append_goes_through_after_the_file_was_saved_unchanged(play, tool, args, work):
    root, output, errors = play(tool, args, lambda root: (root / "plan.md").write_text(OLD), work=work)
    assert not errors and output.startswith(("Wrote", "Edited")) and (root / "plan.md").read_text() != OLD


def test_an_edit_in_a_project_chat_is_not_approved_for_a_file_that_changed(play):
    root, _, errors = play("file_edit", {"path": "plan.md", "old_text": "two", "new_text": "2"}, _owner_edits, work=True)
    assert (root / "plan.md").read_text() == OWNER and "stale" in errors[0]


def test_a_folder_delete_does_not_take_a_file_the_owner_added(play):
    root, _, errors = play("file_delete", {"path": "drafts", "recursive": True},
                           lambda root: (root / "drafts" / "mine.md").write_text(OWNER), work=True)
    assert (root / "drafts" / "mine.md").read_text() == OWNER and "stale" in errors[0]


def test_an_untouched_folder_is_still_deleted(play):
    root, output, errors = play("file_delete", {"path": "drafts", "recursive": True}, lambda root: None, work=True)
    assert not (root / "drafts").exists() and output.startswith("Deleted") and not errors


@pytest.mark.parametrize("work", [False, True])
def test_a_folder_the_owner_made_while_the_card_was_open_is_kept(play, work):
    def during(root):
        (root / "new").mkdir()
        (root / "new" / "mine.md").write_text(OWNER)

    root, output, _ = play("file_delete", {"path": "new", "recursive": True}, during, work=work)
    assert (root / "new" / "mine.md").exists() and "changed while its approval card was open" in output


def _owner_file_gone(root: Path) -> None:
    (root / "plan.md").unlink()


def test_an_allow_that_was_refused_does_not_cover_the_same_call_later(play):
    args = {"path": "plan.md", "content": NEW}
    root, _, _ = play("file_write", args, _owner_edits, files={}, work=True, again=_owner_file_gone)
    assert len(play.cards) == 2 and not (root / "plan.md").exists()


def test_an_allow_that_came_too_late_does_not_cover_the_same_call_later(play, monkeypatch):
    # The card's time ran out between saving the owner's answer and handing it to the turn.
    broker, resolve = get_approval_broker(), get_approval_broker().resolve
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 1)
    monkeypatch.setattr(broker, "resolve", lambda identity, decision: (
        None if len(play.cards) == 1 else resolve(identity, decision)))
    root, output, errors = play("file_write", {"path": "plan.md", "content": NEW}, lambda root: None, work=True,
                                again=lambda root: None)
    assert "did not respond" in output and errors == ["That approval is no longer waiting."]
    assert len(play.cards) == 2 and (root / "plan.md").read_text() == OLD


@pytest.mark.parametrize("work", [False, True])
def test_an_allow_that_was_used_does_not_cover_the_same_call_later(play, work):
    # Saved unchanged: the save time differs from the card's. Then the project is put back exactly as the card had it.
    stamp = {}

    def during(root):
        stat = (root / "plan.md").stat()
        stamp.update(ns=(stat.st_atime_ns, stat.st_mtime_ns))
        (root / "plan.md").write_text(OLD)
        os.utime(root / "plan.md", ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    def again(root):
        (root / "plan.md").write_text(OLD)
        os.utime(root / "plan.md", ns=stamp["ns"])

    root, _, errors = play("file_write", {"path": "plan.md", "content": NEW}, during, work=work, again=again)
    assert not errors and len(play.cards) == 2 and (root / "plan.md").read_text() == OLD


@pytest.mark.parametrize("limit", [4, 1000], ids=["very large", "too large for a preview"])
@pytest.mark.parametrize("during, kept", [(lambda root: None, False), (_owner_edits, True)], ids=["untouched", "edited"])
def test_a_large_file_is_never_read_into_memory_at_once(play, monkeypatch, limit, during, kept):
    monkeypatch.setattr("agent.lean.file_changes.MAX_READ_BYTES", 4)
    monkeypatch.setattr("agent.lean.file_changes.MAX_HASH_BYTES", limit, raising=False)
    read = Path.read_bytes
    whole = []
    monkeypatch.setattr(Path, "read_bytes", lambda self: (whole.append(self.name), read(self))[1])
    root, _, errors = play("file_delete", {"path": "plan.md"}, during, work=True)
    assert (root / "plan.md").exists() is kept and not errors and "plan.md" not in whole


def test_a_very_large_file_is_not_hashed(tmp_path, monkeypatch):
    from agent.lean import file_changes

    big = tmp_path / "model.gguf"
    with big.open("wb") as handle:
        handle.truncate(file_changes.MAX_HASH_BYTES + 1)  # sparse: takes no disk space
    monkeypatch.setattr(file_changes, "file_digest", lambda path: pytest.fail("read a very large file"))
    before = file_changes.content_mark(big)
    with big.open("ab") as handle:
        handle.write(b"x")
    assert before and file_changes.content_mark(big) != before


LINK_CALLS = [("file_write", {"path": "link.md", "content": NEW}),
              ("file_write", {"path": "link.md", "content": "three\n", "append": True}),
              ("file_edit", {"path": "link.md", "old_text": "two", "new_text": "2"})]


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("tool, args", LINK_CALLS, ids=["write", "append", "edit"])
def test_a_link_pointed_at_another_file_while_the_card_was_open(play, tool, args, work):
    def during(root):
        (root / "link.md").unlink()
        (root / "link.md").symlink_to(root / "b.md")

    root, output, errors = play(tool, args, during, files={"plan.md": OLD, "b.md": OTHER}, work=work, link=True)
    assert (root / "b.md").read_text() == OTHER and (root / "plan.md").read_text() == OLD
    assert "stale" in errors[0] if work else "leads to another file" in output


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("tool, args", LINK_CALLS, ids=["write", "append", "edit"])
def test_a_link_that_stays_as_it_was_still_works(play, tool, args, work):
    root, output, errors = play(tool, args, lambda root: None, work=work, link=True)
    assert not errors and (root / "plan.md").read_text() != OLD and output.startswith(("Wrote", "Edited"))


@pytest.mark.parametrize("work", [False, True])
def test_deleting_a_link_is_judged_by_the_link_not_the_file_it_leads_to(play, work):
    def pointed_elsewhere(root):
        (root / "link.md").unlink()
        (root / "link.md").symlink_to(root / "copy.md")

    args = {"path": "link.md"}
    root, output, _ = play("file_delete", args, pointed_elsewhere, files={"plan.md": OLD, "copy.md": OLD}, work=work, link=True)
    assert (root / "link.md").is_symlink() and "changed while its approval card was open" in output
    shutil.rmtree(root)
    root, output, errors = play("file_delete", args, _owner_edits, work=work, link=True)
    assert not errors and not (root / "link.md").is_symlink() and (root / "plan.md").read_text() == OWNER


def test_a_very_large_file_changed_with_its_save_time_put_back_is_noticed(tmp_path, monkeypatch):
    from agent.lean import file_changes

    monkeypatch.setattr(file_changes, "MAX_HASH_BYTES", 4)
    big = tmp_path / "model.gguf"
    big.write_text("before")
    stat, before = big.stat(), file_changes.content_mark(big)
    time.sleep(0.02)
    big.write_text("after!")
    os.utime(big, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert big.stat().st_mtime_ns == stat.st_mtime_ns and file_changes.content_mark(big) != before


@pytest.mark.parametrize("tool, args", [("file_write", {"path": "plan.md", "content": NEW}), ("file_delete", {"path": "plan.md"})])
def test_with_the_real_tools_an_edit_is_kept_and_an_allowed_change_can_be_undone(play, monkeypatch, tool, args):
    from agent import checkpoints, tools
    from agent.tools import _tool_execution_context

    def run(name, call):
        _tool_execution_context.get()["allowed_tool_names"].append(name)
        return getattr(tools, name).func(**call)

    native = NativeTool
    monkeypatch.setitem(globals(), "NativeTool", lambda name, text, schema, _: native(name, text, schema, lambda a: run(name, a)))
    root, output, _ = play(tool, args, _owner_edits, work=True)
    assert (root / "plan.md").read_text() == OWNER and "changed while its approval card was open" in output
    shutil.rmtree(root)
    root, output, errors = play(tool, args, lambda root: None, work=True)
    assert not errors and (not (root / "plan.md").exists() if tool == "file_delete" else (root / "plan.md").read_text() == NEW), output
    checkpoints.undo_last_change(play.session, str(root))
    assert (root / "plan.md").read_text() == OLD
