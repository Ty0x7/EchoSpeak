"""Undo: the file comes back byte for byte, the history survives failures, and only 50 backups are kept."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from agent import checkpoints as cp


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CHECKPOINTS_DIR", tmp_path / "data" / "checkpoints")
    return tmp_path / "data" / "checkpoints"


@pytest.fixture
def work(tmp_path):
    (tmp_path / "work").mkdir()
    return tmp_path / "work"


def _change(path: Path, new: bytes) -> str:
    backup = cp.create_checkpoint(str(path))
    path.write_bytes(new)
    return backup


def _backups(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.bak"))


@pytest.mark.parametrize("raw", [
    bytes(range(256)) * 20,
    "café £5".encode("cp1252"),
    "naïve\n".encode("utf-16"),
    b"one\r\ntwo\r\nthree\rfour\n",
    "plain text, ünïcode\n".encode("utf-8"),
    b"",
], ids=["image", "cp1252", "utf-16", "line endings", "utf-8", "empty"])
def test_undo_brings_back_the_same_bytes(work, raw):
    path = work / "file.dat"
    path.write_bytes(raw)
    cp.create_checkpoint(str(path), reason="file_delete")
    path.unlink()
    assert cp.undo_last_change("legacy") == "Successfully reverted file.dat to last checkpoint."
    assert path.read_bytes() == raw
    assert list(work.iterdir()) == [path]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_undo_brings_back_the_file_mode(work):
    path = work / "run.sh"
    path.write_bytes(b"#!/bin/sh\n")
    path.chmod(0o750)
    cp.create_checkpoint(str(path))
    path.unlink()
    path.write_bytes(b"changed")
    cp.undo_last_change("legacy")
    assert path.stat().st_mode & 0o777 == 0o750


def test_a_backup_from_an_older_version_can_still_be_undone(folder, work):
    path = work / "a.txt"
    path.write_text("new")
    folder.mkdir(parents=True)
    backup = folder / "1700000000000_a.txt.bak"
    backup.write_text("old")
    (folder / "checkpoints_index.json").write_text(json.dumps([{
        "timestamp": 1700000000000, "original_path": str(path), "backup_path": str(backup), "thread_id": "legacy"}]))
    assert cp.undo_last_change("legacy").startswith("Successfully reverted")
    assert path.read_text() == "old" and not backup.exists()


def test_a_damaged_backup_from_an_older_version_is_not_put_over_a_good_file(folder, work):
    logo, notes = work / "logo.png", work / "notes.txt"
    logo.write_bytes(bytes(range(256)))
    notes.write_text("new")
    folder.mkdir(parents=True)
    entries = []
    for number, (path, text) in enumerate([(notes, "old, ünïcode"), (logo, bytes(range(256)).decode("utf-8", "replace"))]):
        backup = folder / f"170000000000{number}_{path.name}.bak"
        backup.write_text(text, encoding="utf-8")
        entries.append({"timestamp": 1700000000000 + number, "original_path": str(path), "backup_path": str(backup),
                        "thread_id": "legacy"})
    (folder / "checkpoints_index.json").write_text(json.dumps(entries))

    refused = cp.undo_last_change("legacy")
    assert "left as it is" in refused and "older version" in refused and not refused.startswith("Successfully")
    assert logo.read_bytes() == bytes(range(256)) and Path(entries[1]["backup_path"]).exists()
    # The step before it is still there.
    assert cp.undo_last_change("legacy").startswith("Successfully reverted notes.txt")
    assert notes.read_text(encoding="utf-8") == "old, ünïcode"


def test_a_file_that_really_holds_the_replacement_character_can_be_undone(work):
    path = work / "a.txt"
    path.write_text("a \ufffd b", encoding="utf-8")
    _change(path, b"new")
    assert cp.undo_last_change("legacy").startswith("Successfully reverted")
    assert path.read_text(encoding="utf-8") == "a \ufffd b"


def test_a_restore_that_fails_can_be_tried_again(work, monkeypatch):
    path = work / "a.txt"
    path.write_bytes(b"old")
    _change(path, b"new")

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(cp.os, "fsync", full)
        assert cp.undo_last_change("legacy").startswith("Failed to revert file")
    assert path.read_bytes() == b"new" and list(work.iterdir()) == [path]
    assert cp.undo_last_change("legacy").startswith("Successfully reverted")
    assert path.read_bytes() == b"old"


def test_a_failed_index_write_keeps_the_earlier_history(folder, work, monkeypatch):
    path = work / "a.txt"
    path.write_bytes(b"one")
    _change(path, b"two")
    before = (folder / "checkpoints_index.json").read_bytes()

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(cp.os, "fsync", full)
        assert cp.create_checkpoint(str(path)) is None
    assert (folder / "checkpoints_index.json").read_bytes() == before
    assert not list(folder.glob("*.tmp"))
    assert cp.undo_last_change("legacy").startswith("Successfully reverted") and path.read_bytes() == b"one"


@pytest.mark.parametrize("damaged", [b'[{"timestamp": 17', b"{}", b"[1]", b"\xff\xfe"])
def test_a_damaged_index_is_kept_aside(folder, work, damaged):
    path = work / "a.txt"
    path.write_bytes(b"one")
    old_backup = Path(_change(path, b"two"))
    index = folder / "checkpoints_index.json"
    index.write_bytes(damaged)

    assert "can't be read" in cp.undo_last_change("legacy")
    assert cp.get_last_checkpoint("legacy") is None
    assert index.read_bytes() == damaged  # only looking changes nothing

    _change(path, b"three")
    aside = list(folder.glob("checkpoints_index.damaged-*.json"))
    assert [item.read_bytes() for item in aside] == [damaged]
    assert old_backup.exists()
    assert cp.undo_last_change("legacy").startswith("Successfully reverted") and path.read_bytes() == b"two"


@pytest.mark.parametrize("leftovers", [True, False])
def test_backups_a_damaged_index_still_lists_are_kept(folder, work, monkeypatch, leftovers):
    monkeypatch.setattr(cp, "_REMOVE_OLD_LEFTOVERS", leftovers)
    now = iter(range(1_800_000_000, 1_800_001_000))
    monkeypatch.setattr(cp.time, "time", lambda: next(now))
    path = work / "a.txt"
    early = []
    for number in range(5):
        path.write_text(str(number))
        early.append(Path(cp.create_checkpoint(str(path))))
    index = folder / "checkpoints_index.json"
    index.write_bytes(index.read_bytes()[:-20])
    for number in range(5, 130):
        path.write_text(str(number))
        cp.create_checkpoint(str(path))
    assert [item.read_text() for item in early] == ["0", "1", "2", "3", "4"]
    assert len(_backups(folder)) <= 50 + 5 + 1  # later ones are still cleaned up


def test_what_older_versions_left_behind_is_kept_unless_switched_on():
    assert cp._REMOVE_OLD_LEFTOVERS is False


@pytest.mark.parametrize("leftovers", [True, False])
def test_removing_what_older_versions_left_behind_is_one_setting(folder, work, monkeypatch, leftovers):
    now = iter(range(1_800_000_000, 1_800_001_000))
    monkeypatch.setattr(cp.time, "time", lambda: next(now))
    monkeypatch.setattr(cp, "_REMOVE_OLD_LEFTOVERS", leftovers)
    folder.mkdir(parents=True)
    left_behind = folder / "1700000000000_a.txt.bak"
    left_behind.write_text("from an older version")
    path = work / "a.txt"
    for number in range(60):
        path.write_text(str(number))
        cp.create_checkpoint(str(path))
    assert left_behind.exists() is not leftovers
    assert len(_backups(folder)) == (50 if leftovers else 51)


def test_a_backup_is_made_even_when_the_index_can_not_be_read(folder, work, monkeypatch):
    path = work / "a.txt"
    path.write_bytes(b"one")
    _change(path, b"two")
    before = (folder / "checkpoints_index.json").read_bytes()
    read_text = Path.read_text

    def refused(self, *args, **kwargs):
        if self.name == "checkpoints_index.json":
            raise PermissionError(13, "Permission denied")
        return read_text(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", refused)
        assert _change(path, b"three") is None
    assert b"two" in [item.read_bytes() for item in _backups(folder)]
    assert (folder / "checkpoints_index.json").read_bytes() == before


def test_undo_works_after_the_data_folder_was_moved(folder, work, tmp_path, monkeypatch):
    path = work / "a.txt"
    path.write_bytes(b"old")
    _change(path, b"new")
    (tmp_path / "data").rename(tmp_path / "moved")
    monkeypatch.setattr(cp, "CHECKPOINTS_DIR", tmp_path / "moved" / "checkpoints")
    assert cp.undo_last_change("legacy").startswith("Successfully reverted")
    assert path.read_bytes() == b"old"


@pytest.mark.parametrize("leftovers", [True, False])
def test_backups_that_fell_out_of_the_index_are_removed(folder, work, monkeypatch, leftovers):
    monkeypatch.setattr(cp, "_REMOVE_OLD_LEFTOVERS", leftovers)
    now = iter(range(1_800_000_000, 1_800_001_000))
    monkeypatch.setattr(cp.time, "time", lambda: next(now))
    path = work / "a.txt"
    for number in range(49):
        path.write_text(str(number))
        cp.create_checkpoint(str(path))
    left_behind = [folder / "1700000000000_a.txt.bak", folder / "1700000000001_0a1b2c3d_b.txt.bak"]
    for item in left_behind:
        item.write_text("from an older version")
    cp._save_index(cp._load_index())
    assert all(item.exists() for item in left_behind)  # the history isn't full yet

    for number in range(49, 120):
        path.write_text(str(number))
        cp.create_checkpoint(str(path))
    entries = cp._load_index()
    kept = [] if leftovers else [str(item) for item in left_behind]
    assert len(entries) == 50
    assert [str(item) for item in _backups(folder)] == kept + [entry["backup_path"] for entry in entries]
    path.write_text("last")
    for number in range(119, 69, -1):
        assert cp.undo_last_change("legacy").startswith("Successfully reverted")
        assert path.read_text() == str(number)
    assert cp.undo_last_change("legacy") == "No checkpoints found. Nothing to undo."


@pytest.mark.skipif(os.name == "nt", reason="making symlinks needs a privilege on Windows")
@pytest.mark.parametrize("leftovers", [True, False])
def test_cleaning_up_touches_only_its_own_old_backups(folder, work, tmp_path, monkeypatch, leftovers):
    monkeypatch.setattr(cp, "_REMOVE_OLD_LEFTOVERS", leftovers)
    outside = tmp_path / "1700000000000_mine.txt.bak"
    outside.write_text("mine")
    folder.mkdir(parents=True)
    kept = [folder / "notes.bak", folder / "1700000000000_x.txt", folder / "9999999999999_later.txt.bak"]
    for item in kept:
        item.write_text("keep")
    directory = folder / "1700000000002_dir.bak"
    directory.mkdir()
    link = folder / "1700000000003_link.txt.bak"
    link.symlink_to(outside)
    path = work / "a.txt"
    path.write_text("x")
    # An index that names files elsewhere, in the oldest places, so they are the first to drop out.
    (folder / "checkpoints_index.json").write_text(json.dumps([
        {"timestamp": 1, "original_path": str(path), "backup_path": str(name), "thread_id": "legacy"}
        for name in (outside, folder / ".." / ".." / outside.name, link)]))
    for _ in range(60):
        cp.create_checkpoint(str(path))
    assert len(cp._load_index()) == 50
    assert outside.read_text() == "mine" and directory.is_dir() and link.is_symlink()
    assert all(item.exists() for item in kept)


@pytest.mark.skipif(os.name == "nt", reason="making symlinks needs a privilege on Windows")
@pytest.mark.parametrize("linked", [False, True])
def test_undo_uses_only_backups_in_its_own_folder(folder, work, tmp_path, linked):
    outside = tmp_path / "1700000000000_mine.txt.bak"
    outside.write_text("mine")
    folder.mkdir(parents=True)
    named = folder / "1700000000000_link.txt.bak" if linked else outside
    if linked:
        named.symlink_to(outside)
    path = work / "a.txt"
    path.write_text("now")
    (folder / "checkpoints_index.json").write_text(json.dumps([
        {"timestamp": 1700000000000, "original_path": str(path), "backup_path": str(named), "thread_id": "legacy"}]))
    assert "not found" in cp.undo_last_change("legacy")
    assert outside.read_text() == "mine" and path.read_text() == "now"


def test_two_agents_saving_at_once_lose_no_entry(work, monkeypatch):
    load = cp._load_index

    def slow_load():
        entries = load()
        threading.Event().wait(0.01)
        return entries

    monkeypatch.setattr(cp, "_load_index", slow_load)
    paths = [work / f"{number}.txt" for number in range(12)]
    for path in paths:
        path.write_text(path.name)
    threads = [threading.Thread(target=cp.create_checkpoint, args=(str(path),)) for path in paths]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert {entry["filename"] for entry in load()} == {path.name for path in paths}
