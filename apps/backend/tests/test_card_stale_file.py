"""An edit the owner makes to a file while its approval card is open is never written over."""
from __future__ import annotations

import json
import threading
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


@pytest.fixture
def play(tmp_path, monkeypatch):
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", store)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)

    def run(tool, args, during, *, files=None, reply="allow", work=False):
        """``during`` changes the project while the card is open; then the card is answered."""
        monkeypatch.setattr(settings, "approval_mode", lambda: "always")
        root = _project(tmp_path, {"plan.md": OLD} if files is None else files)

        def write(a):
            with (root / a["path"]).open("a" if a.get("append") else "w") as handle:
                handle.write(a["content"])
            return f"Wrote {a['path']}"

        def edit(a):
            text = (root / a["path"]).read_text()
            (root / a["path"]).write_text(text.replace(a["old_text"], a["new_text"]))
            return f"Edited {a['path']}"

        def delete(a):
            (root / a["path"]).unlink()
            return f"Deleted {a['path']}"

        session = "stale-" + uuid.uuid4().hex[:8]
        box = Toolbox(toolsets=["none"], session_id=session, project_root=str(root))
        box.native = {name: NativeTool(name, "", {"type": "object"}, func)
                      for name, func in {"file_write": write, "file_edit": edit, "file_delete": delete}.items()}
        monkeypatch.setattr(box, "entry", lambda name: _Entry("destructive", True, "file_ops"))
        events, errors = [], []
        client = ScriptedClient([ModelTurn(tool_calls=[ToolCall("c1", tool, json.dumps(args))]), ModelTurn(content="Done.")])
        turn = _turn(client, box, events)
        turn.interactive, turn.session_id = True, session
        if work:
            coord = store.coordination
            turn.work_context = coord.claim(coord.create(
                objective="Update", agent_id="echo", tools=[tool], provenance={"project_root": str(root)})["id"])

        def answer(event):
            during(root)
            try:
                lean.decide_approval(event["id"], lean.ApprovalDecisionRequest(decision=reply))
            except Exception as exc:  # what the owner would see on the card
                errors.append(str(getattr(exc, "detail", exc)))
                get_approval_broker().resolve(event["id"], "deny")

        def emit(event):
            events.append(event)
            if event["type"] == "approval_request":
                threading.Timer(0.01, answer, [event]).start()

        turn._emit = emit
        turn.run("Update plan.md: add a line, or delete plan.md")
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
