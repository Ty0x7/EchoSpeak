"""Nothing is replaced or removed without a backup that undo can use, and undo itself loses nothing."""
from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from pathlib import Path

import pytest

from agent import checkpoints
from agent.lean import evidence, file_changes, overwrite_scope
from agent.lean.coding import file_edit
from agent.lean.toolbox import looks_failed
from agent.tools import _tool_execution_context, file_copy, file_delete, file_move, file_write
from tests.test_move_copy_delete_keep_files import _tree, root  # noqa: F401

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX permissions and links")


@pytest.fixture(autouse=True)
def _all_file_tools(root):  # noqa: F811
    _tool_execution_context.get()["allowed_tool_names"] += ["file_write", "file_edit"]


def _undo(root: Path) -> str:  # noqa: F811
    return checkpoints.undo_last_change("legacy", str(root))


def _no_copy_of(monkeypatch, name: str) -> None:
    real = shutil.copyfile

    def copyfile(source, target, **kwargs):
        if Path(source).name == name:
            Path(target).write_bytes(b"ha")  # half written, then the disk is full
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(source, target, **kwargs)

    monkeypatch.setattr(checkpoints.shutil, "copyfile", copyfile)


def _full_index(monkeypatch) -> None:
    def fsync(handle):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(checkpoints.os, "fsync", fsync)


CHANGES = {
    "write": lambda: file_write.func("Photos/one.jpg", "a new text"),
    "edit": lambda: file_edit({"path": "Photos/one.jpg", "old_text": "1", "new_text": "2"}),
    "delete": lambda: file_delete.func("Photos/one.jpg"),
    "copy": lambda: file_copy.func("new.jpg", "Photos/one.jpg", overwrite=True),
    "move": lambda: file_move.func("new.jpg", "Photos/one.jpg", overwrite=True),
}


# ── no backup, no change ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("missing", ["new.jpg", "one.jpg"])
def test_a_move_needs_both_backups(root, monkeypatch, missing):  # noqa: F811
    before = _tree(root)
    with monkeypatch.context() as patch:
        _no_copy_of(patch, missing)
        out = CHANGES["move"]()
    assert looks_failed(out) and "backed up" in out and missing in out and "nothing was changed" in out.lower()
    assert _tree(root) == before
    # No half step that undo could use, and nothing left of the attempt.
    assert _undo(root) == "No checkpoints found. Nothing to undo."
    assert not list(checkpoints.CHECKPOINTS_DIR.glob("*.bak")) and _tree(root) == before
    CHANGES["move"]()
    assert "Successfully" in _undo(root) and "Successfully" in _undo(root)
    assert _tree(root) == before


@pytest.mark.parametrize("problem", ["copy", "history"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_change_without_a_backup_is_refused(root, monkeypatch, change, problem):  # noqa: F811
    before = _tree(root)
    with monkeypatch.context() as patch:
        _no_copy_of(patch, "one.jpg") if problem == "copy" else _full_index(patch)
        try:
            out = CHANGES[change]()
        except ValueError as exc:  # file_edit: the toolbox turns it into the tool's error
            out = f"Error: {exc}"
    assert looks_failed(out) and "nothing was changed" in out.lower()
    assert _tree(root) == before and _undo(root) == "No checkpoints found. Nothing to undo."
    assert not looks_failed(CHANGES[change]()) and _tree(root) != before
    while "Successfully" in _undo(root):
        pass
    assert _tree(root) == before


def test_new_files_and_folders_need_no_backup(root, monkeypatch):  # noqa: F811
    _full_index(monkeypatch)
    monkeypatch.setattr("agent.tools.os.fsync", lambda handle: None)
    for out in (file_copy.func("new.jpg", "copy.jpg"), file_move.func("copy.jpg", "moved.jpg"),
                file_write.func("text.txt", "hello"), file_delete.func("Photos", recursive=True)):
        assert not looks_failed(out), out


@pytest.mark.parametrize("name", ["n" * 251 + ".md", "é" * 125 + ".md"])
def test_a_file_with_a_very_long_name_can_be_changed_and_undone(root, name):  # noqa: F811
    (root / name).write_text("old")
    assert not looks_failed(file_delete.func(name))
    assert "Successfully" in _undo(root) and (root / name).read_text() == "old"


@posix
def test_a_file_whose_name_is_not_utf8_can_be_deleted_and_undone(root):  # noqa: F811
    path = root / os.fsdecode(b"caf\xe9.txt")
    path.write_text("old")
    checkpoints.back_up([path], "file_delete")
    path.unlink()
    assert "Successfully" in _undo(root) and path.read_text() == "old"


# ── undo ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_undo_keeps_what_was_there_just_before(root):  # noqa: F811
    path = root / "notes.txt"
    path.write_text("one")
    file_write.func("notes.txt", "two")
    path.write_text("the user's own later work")
    out = _undo(root)
    assert out.startswith("Successfully reverted notes.txt") and path.read_text() == "one"
    kept = list(checkpoints.CHECKPOINTS_DIR.glob("*.undone"))
    assert [item.read_text() for item in kept] == ["the user's own later work"] and str(kept[0]) in out


def test_undo_changes_nothing_when_it_can_not_keep_that(root, monkeypatch):  # noqa: F811
    path = root / "notes.txt"
    path.write_text("one")
    file_write.func("notes.txt", "two")
    path.write_text("the user's own later work")
    with monkeypatch.context() as patch:
        _no_copy_of(patch, "notes.txt")
        assert "Successfully" not in _undo(root)
    assert path.read_text() == "the user's own later work"
    assert not list(checkpoints.CHECKPOINTS_DIR.glob("*.undone"))
    assert "Successfully" in _undo(root) and path.read_text() == "one"


def test_only_the_newest_50_of_those_are_kept(root):  # noqa: F811
    path = root / "notes.txt"
    path.write_text("one")
    file_write.func("notes.txt", "two")
    for number in range(60):
        (checkpoints.CHECKPOINTS_DIR / f"{1_600_000_000_000 + number}_0a1b2c3d_x.undone").write_text("x")
    (checkpoints.CHECKPOINTS_DIR / "mine.undone").write_text("x")
    _undo(root)
    kept = sorted(item.name for item in checkpoints.CHECKPOINTS_DIR.glob("*_*.undone"))
    assert len(kept) == 50 and "notes.txt" in kept[-1]
    assert (checkpoints.CHECKPOINTS_DIR / "mine.undone").exists()


@posix
def test_undo_leaves_a_link_that_took_the_files_place(root):  # noqa: F811
    path = root / "notes.txt"
    path.write_text("one")
    file_write.func("notes.txt", "two")
    path.unlink()
    path.symlink_to("new.jpg")
    out = _undo(root)
    assert "is a link now" in out and path.is_symlink() and (root / "new.jpg").read_text() == "new"


# ── a link in the way ───────────────────────────────────────────────────────────────────────────────────────────────
@posix
@pytest.mark.parametrize("dst", ["Photos", "Photos/new.jpg"])
@pytest.mark.parametrize("leads_to", ["../real.txt", "../nowhere"])
def test_moving_onto_a_link_replaces_the_link_as_mv_does(root, dst, leads_to):  # noqa: F811
    (root / "real.txt").write_text("the user's other file")
    link = root / "Photos" / "new.jpg"
    link.symlink_to(leads_to)
    before = _tree(root)
    assert "overwrite=true" in file_move.func("new.jpg", dst) and _tree(root) == before

    args = {"src": "new.jpg", "dst": dst, "overwrite": True}
    guard = overwrite_scope.overwrite("file_move", args, root)
    card = file_changes.proposed("file_move", args, str(root))
    out = file_move.func(**args)
    assert _tree(root) == {"Photos": "folder", "Photos/new.jpg": "new", "Photos/one.jpg": "1", "real.txt": "the user's other file"}
    assert not looks_failed(out) and "link" in out and str(link) in out
    # The guard, the card and the record name the place the tool changed.
    if leads_to == "../real.txt":
        assert [str(path) for path in guard.replaced] == [str(link)]
    assert card["display_path"] == "Photos/new.jpg"
    effects, problem = evidence.observe("file_move", args, out, {})
    assert problem == "" and Path(effects[0]["path"]) == link and effects[0]["action"] == "wrote"


# ── private files ───────────────────────────────────────────────────────────────────────────────────────────────────
@posix
def test_a_backup_is_for_its_owner_only(root, monkeypatch):  # noqa: F811
    folder = checkpoints.CHECKPOINTS_DIR
    folder.mkdir(parents=True)
    folder.chmod(0o755)  # as older versions made it
    umask = os.umask(0o022)
    seen = []
    real = shutil.copyfile
    monkeypatch.setattr(checkpoints.shutil, "copyfile",
                        lambda a, b, **k: (seen.append(stat.S_IMODE(os.stat(b).st_mode)), real(a, b, **k))[1])
    try:
        path = root / "private.cfg"
        path.write_text("secret")
        path.chmod(0o600)
        file_write.func("private.cfg", "two")
        path.write_text("three")
        _undo(root)
        file_delete.func("private.cfg")
    finally:
        os.umask(umask)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert seen and set(seen) == {0o600}  # before the text goes in
    assert {stat.S_IMODE(item.stat().st_mode) for item in folder.iterdir()} == {0o600}
    assert json.loads((folder / "checkpoints_index.json").read_text())[-1]["mode"] == 0o600
