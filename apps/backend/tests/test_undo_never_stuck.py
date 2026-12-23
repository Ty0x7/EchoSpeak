"""One change that can't be undone never blocks the older ones, a backup is whole, and backups don't fill the disk."""
from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

import pytest

from agent import checkpoints as cp
from agent import tools
from agent.lean.toolbox import looks_failed
from agent.tools import _tool_execution_context, file_delete, file_move, file_write
from tests.test_move_copy_delete_keep_files import _tree, root  # noqa: F401


@pytest.fixture(autouse=True)
def older_change(root):  # noqa: F811
    _tool_execution_context.get()["allowed_tool_names"].append("file_write")
    (root / "keep.txt").write_text("v1")
    file_write.func("keep.txt", "v2")


def _undo(root: Path) -> str:  # noqa: F811
    return cp.undo_last_change("legacy", str(root))


def _next(root: Path) -> str:  # noqa: F811
    return cp.get_last_checkpoint("legacy", str(root))["filename"]


def _names() -> list[str]:
    return [entry["filename"] for entry in cp._load_index()]


# ── undo gets past what it can't restore ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("change", [
    lambda: file_move.func("new.jpg", "Photos/one.jpg", overwrite=True),
    lambda: file_write.func("new.jpg", "other"),
    lambda: file_delete.func("new.jpg"),
], ids=["move", "write", "delete"])
def test_a_change_that_failed_after_its_backup_is_passed_over(root, monkeypatch, change):  # noqa: F811
    before = _tree(root)

    def read_only(*args, **kwargs):
        raise OSError(errno.EROFS, "Read-only file system")

    with monkeypatch.context() as patch:
        patch.setattr(tools, "atomic_replace", read_only)
        unlink = Path.unlink
        patch.setattr(Path, "unlink", lambda path, **more: read_only() if path == root / "new.jpg" else unlink(path, **more))
        assert looks_failed(change())
    assert _tree(root) == before and len(_names()) > 1
    assert _next(root) == "keep.txt"  # what is asked about is what undo does
    assert _undo(root).startswith("Successfully reverted keep.txt")
    assert (root / "keep.txt").read_text() == "v1"
    assert "othing to undo" in _undo(root)
    assert _names() == [] and not list(cp.CHECKPOINTS_DIR.glob("*.bak"))


def test_a_folder_in_the_way_does_not_block_older_changes(root):  # noqa: F811
    file_delete.func("new.jpg")
    (root / "new.jpg").mkdir()
    out = _undo(root)
    backup = next(cp.CHECKPOINTS_DIR.glob("*_new.jpg.bak"))
    assert not out.startswith("Successfully") and "folder" in out and str(backup) in out and "keep.txt" in out
    assert (root / "keep.txt").read_text() == "v2"  # it says what comes next, and does it only when asked
    assert _next(root) == "keep.txt"
    assert _undo(root).startswith("Successfully reverted keep.txt")
    # Not lost: it is offered again, and works once the folder is gone.
    assert _names() == ["new.jpg"] and "folder" in _undo(root) and backup.exists()
    (root / "new.jpg").rmdir()
    assert _undo(root).startswith("Successfully reverted new.jpg") and (root / "new.jpg").read_text() == "new"


@pytest.mark.skipif(os.name == "nt", reason="making symlinks needs a privilege on Windows")
def test_a_link_in_the_way_does_not_lose_the_step(root):  # noqa: F811
    file_delete.func("new.jpg")
    (root / "new.jpg").symlink_to("keep.txt")
    assert "is a link now" in _undo(root)
    assert _undo(root).startswith("Successfully reverted keep.txt")
    (root / "new.jpg").unlink()
    assert _undo(root).startswith("Successfully reverted new.jpg") and (root / "new.jpg").read_text() == "new"


def test_two_blocked_files_take_turns(root):  # noqa: F811
    for name in ("a.txt", "b.txt"):
        (root / name).write_text(name)
        file_delete.func(name)
        (root / name).mkdir()
    _undo(root), _undo(root), _undo(root)
    assert (root / "keep.txt").read_text() == "v1"
    (root / "a.txt").rmdir()
    assert any(_undo(root).startswith("Successfully reverted a.txt") for _ in range(2))
    assert _names() == ["b.txt"]


def test_steps_of_one_file_stay_in_order(root):  # noqa: F811
    path = root / "new.jpg"
    file_write.func("new.jpg", "second")
    file_delete.func("new.jpg")
    path.mkdir()
    _undo(root)
    assert _undo(root).startswith("Successfully reverted keep.txt")  # not the older step of the blocked file
    path.rmdir()
    _undo(root)
    assert path.read_text() == "second"
    _undo(root)
    assert path.read_text() == "new"


def test_a_full_disk_gets_a_second_try_first(root, monkeypatch):  # noqa: F811
    file_write.func("new.jpg", "second")

    def full(*args):
        raise OSError(errno.ENOSPC, "No space left on device")

    def undo_on_a_full_disk():
        with monkeypatch.context() as patch:
            patch.setattr(cp, "_restore", full)
            return _undo(root)

    assert "No space left" in undo_on_a_full_disk() and _next(root) == "new.jpg"
    assert "keep.txt" in undo_on_a_full_disk() and _next(root) == "keep.txt"  # still never stuck
    # The file was not touched, so there is nothing to keep, and older copies are not pushed out.
    assert not list(cp.CHECKPOINTS_DIR.glob("*.undone"))


@pytest.mark.parametrize("damage", [{"original_path": ""}, {"backup_path": ""}, {"original_path": "/elsewhere/x.txt"}])
def test_an_entry_undo_can_not_use_does_not_block_older_ones(root, damage):  # noqa: F811
    file_write.func("new.jpg", "second")
    index = cp._load_index()
    index[-1].update(damage)
    cp._save_index(index)
    assert not _undo(root).startswith("Successfully")
    assert _undo(root).startswith("Successfully reverted keep.txt")


# ── a backup is whole and on the disk ───────────────────────────────────────────────────────────────────────────────
def test_a_backup_cut_short_is_refused(root, monkeypatch):  # noqa: F811
    before = _tree(root)
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copyfile", lambda a, b, **more: Path(b).write_bytes(Path(a).read_bytes()[:2]))
        out = file_delete.func("new.jpg")
    assert looks_failed(out) and "2 of 3 bytes" in out and _tree(root) == before
    assert _names() == ["keep.txt"] and len(list(cp.CHECKPOINTS_DIR.glob("*.bak"))) == 1


def test_a_backup_is_on_the_disk_before_the_file_goes(root, monkeypatch):  # noqa: F811
    synced = []
    real = os.fsync

    def fsync(handle):
        info = os.fstat(handle)
        synced.append((info.st_ino, info.st_size, (root / "new.jpg").exists()))
        real(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    file_delete.func("new.jpg")
    info = next(cp.CHECKPOINTS_DIR.glob("*_new.jpg.bak")).stat()
    assert (info.st_ino, 3, True) in synced


def test_the_refusal_names_the_backup_folder(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cp, "_save_index", lambda *args, **more: False)
    out = file_delete.func("new.jpg")
    assert looks_failed(out) and str(cp.CHECKPOINTS_DIR) in out and (root / "new.jpg").exists()


# ── the total size ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_oldest_backups_go_when_they_take_too_much_room(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cp, "_KEPT_BYTES", 1000, raising=False)
    for number in range(5):
        (root / f"{number}.bin").write_bytes(b"x" * 300)
        assert not looks_failed(file_delete.func(f"{number}.bin"))
    assert _names() == ["2.bin", "3.bin", "4.bin"]
    assert sorted(item.name.split("_")[-1] for item in cp.CHECKPOINTS_DIR.glob("*.bak")) == ["2.bin.bak", "3.bin.bak", "4.bin.bak"]
    assert _undo(root).startswith("Successfully reverted 4.bin")


def test_the_change_being_made_always_keeps_its_backups(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cp, "_KEPT_BYTES", 1000, raising=False)
    (root / "a.bin").write_bytes(b"a" * 900)
    (root / "b.bin").write_bytes(b"b" * 900)
    before = _tree(root)
    assert not looks_failed(file_move.func("a.bin", "b.bin", overwrite=True))
    assert _names() == ["b.bin", "a.bin"]
    _undo(root), _undo(root)
    assert _tree(root) == before


def test_nothing_is_dropped_when_the_history_can_not_be_saved(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cp, "_KEPT_BYTES", 1, raising=False)
    with monkeypatch.context() as patch:
        patch.setattr(cp, "atomic_replace", lambda *args: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full")))
        assert looks_failed(file_delete.func("new.jpg"))
    assert _names() == ["keep.txt"] and _undo(root).startswith("Successfully reverted keep.txt")


def test_what_undo_wrote_over_is_limited_too(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cp, "_KEPT_BYTES", 1000, raising=False)
    for number in range(4):
        file_write.func("new.jpg", "other")
        (root / "new.jpg").write_bytes(str(number).encode() * 400)
        assert _undo(root).startswith("Successfully")
    kept = sorted(cp.CHECKPOINTS_DIR.glob("*.undone"))
    assert [item.read_bytes()[:1] for item in kept] == [b"2", b"3"]


def test_the_limit_is_5_gb():
    assert getattr(cp, "_KEPT_BYTES", None) == 5 * 1024 ** 3
