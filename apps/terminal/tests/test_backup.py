"""echospeak backup / restore: copy-only, manifest-checked, sealed on synthetic data."""
import hashlib
from pathlib import Path
import os
import sqlite3
import stat
import threading

import pytest

from echospeak_cli import backup, main as cli


def _tree(root):
    out = {}
    for dp, _d, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            if not os.path.islink(p):
                out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "live" / "runtime"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("alpha")
    (d / "sub" / "b.bin").write_bytes(os.urandom(5000))
    (d / "settings.secrets.json").write_text('{"k": "v"}')
    os.chmod(d / "settings.secrets.json", 0o644)
    db = sqlite3.connect(d / "chats.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA user_version=7")
    db.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    db.executemany("INSERT INTO t(v) VALUES (?)", [("x" * 50,)] * 500)
    db.commit()
    db.close()
    return d


def test_round_trip_byte_exact_with_live_db_writes(data, tmp_path):
    stop = threading.Event()

    def writer():
        c = sqlite3.connect(data / "chats.db", timeout=30)
        c.execute("PRAGMA journal_mode=WAL")
        while not stop.is_set():
            c.execute("INSERT INTO t(v) VALUES ('w')")
            c.commit()
        c.close()

    th = threading.Thread(target=writer)
    th.start()
    try:
        folder = backup.create_backup(data, tmp_path / "bk", "1.2.3")
    finally:
        stop.set()
        th.join()
    assert backup.verify_backup(folder) == []
    m = backup.load_manifest(folder)
    assert m["app_version"] == "1.2.3" and m["reads_formats"] == [1]
    assert m["database_schema_versions"] == {"chats.db": 7}
    assert {f["path"] for f in m["files"]} == {"a.txt", "sub/b.bin", "settings.secrets.json", "chats.db"}
    dest = backup.restore_backup(folder, tmp_path / "restored", live_data_dir=data)
    assert _tree(dest) == _tree(folder / "data")
    for f in m["files"]:
        assert hashlib.sha256((dest / f["path"]).read_bytes()).hexdigest() == f["sha256"]
    c = sqlite3.connect(dest / "chats.db")
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert c.execute("SELECT count(*) FROM t").fetchone()[0] >= 500
    assert not (folder / "data" / "chats.db-wal").exists()


def test_secrets_are_600_and_listed(data, tmp_path, capsys):
    lines = []
    folder = backup.create_backup(data, tmp_path / "bk", "1", log=lines.append)
    assert stat.S_IMODE(os.stat(folder / "data" / "settings.secrets.json").st_mode) == 0o600
    assert any("settings.secrets.json" in l for l in lines)


def test_backup_refuses_existing_target_and_inside_data(data, tmp_path, monkeypatch):
    monkeypatch.setattr(backup.time, "strftime", lambda f, *a: "FIXED")
    root = tmp_path / "bk"
    (root / "echospeak-backup-FIXED").mkdir(parents=True)
    (root / "echospeak-backup-FIXED" / "keep.txt").write_text("mine")
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.create_backup(data, root, "1")
    assert (root / "echospeak-backup-FIXED" / "keep.txt").read_text() == "mine"
    with pytest.raises(backup.BackupError, match="outside the app folder"):
        backup.create_backup(data, data / "inner", "1")


def test_restore_refuses_non_empty_and_live_dir(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    full = tmp_path / "full"
    full.mkdir()
    (full / "x").write_text("keep")
    with pytest.raises(backup.BackupError, match="not empty"):
        backup.restore_backup(folder, full, live_data_dir=data)
    assert (full / "x").read_text() == "keep"
    before = _tree(data)
    for target in (data, data / "newsub", data.parent):
        with pytest.raises(backup.BackupError, match="live data"):
            backup.restore_backup(folder, target, live_data_dir=data)
    assert _tree(data) == before
    empty = tmp_path / "empty"
    empty.mkdir()
    backup.restore_backup(folder, empty, live_data_dir=data)
    assert (empty / "a.txt").read_text() == "alpha"


def test_corrupted_file_fails_verify_and_blocks_restore(data, tmp_path, capsys):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    with open(folder / "data" / "a.txt", "ab") as f:
        f.write(b"!")
    assert any("a.txt" in p for p in backup.verify_backup(folder))
    assert cli.main(["backup", "--verify", str(folder)]) == 1
    with pytest.raises(backup.BackupError, match="does not match"):
        backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)
    assert not (tmp_path / "r").exists()


def test_symlinks_recorded_not_followed(data, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("do not copy")
    (data / "link_dir").symlink_to(outside)
    (data / "link_file").symlink_to(outside / "secret.txt")
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    m = backup.load_manifest(folder)
    assert {s["path"] for s in m["symlinks"]} == {"link_dir", "link_file"}
    assert not any("secret.txt" in f["path"] for f in m["files"])
    assert "do not copy" not in "".join(p.read_text() for p in (folder / "data").rglob("*") if p.is_file() and p.suffix in ("", ".txt", ".json"))
    assert not (folder / "data" / "link_dir").exists() and not (folder / "data" / "link_file").exists()


def test_nothing_is_deleted(data, tmp_path):
    root = tmp_path / "bk"
    root.mkdir()
    (root / "old.txt").write_text("old")
    (root / "older").mkdir()
    (root / "older" / "f").write_text("older")
    first = backup.create_backup(data, root, "1")
    backup.restore_backup(first, tmp_path / "r", live_data_dir=data)
    assert (root / "old.txt").read_text() == "old" and (root / "older" / "f").read_text() == "older"
    assert first.exists()


def test_cli_end_to_end_default_location(data, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ECHOSPEAK_DATA_DIR", str(data))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    assert cli.main(["backup"]) == 0
    assert not (data.parent / "echospeak-backups").exists()
    made = list((home / "echospeak-backups").iterdir())
    assert len(made) == 1
    assert cli.main(["backup", "--verify", str(made[0])]) == 0
    assert cli.main(["restore", str(made[0]), "--to", str(data)]) == 1
    assert cli.main(["restore", str(made[0]), "--to", str(tmp_path / "out")]) == 0
    assert "live data folder was not touched" in capsys.readouterr().out


# ---- round 2 ----
@pytest.mark.parametrize("odd", ["a#b", "a?b", "a%20b", "a b&c"])
def test_database_in_a_path_with_uri_characters(tmp_path, odd):
    d = tmp_path / odd / "runtime"
    d.mkdir(parents=True)
    c = sqlite3.connect(d / "x.db")
    c.execute("CREATE TABLE t(v)")
    c.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(100)])
    c.commit()
    c.close()
    before = sorted(os.listdir(tmp_path))
    folder = backup.create_backup(d, tmp_path / "bk", "1")
    assert sorted(os.listdir(tmp_path)) == sorted(before + ["bk"])  # no stray file next to the data folder
    assert sqlite3.connect(folder / "data" / "x.db").execute("SELECT count(*) FROM t").fetchone() == (100,)


def test_empty_copy_of_a_database_with_tables_is_refused(data, tmp_path, monkeypatch):
    # a copy that is empty while the source has tables must raise
    calls = {"n": 0}

    def fake_tables(conn):
        calls["n"] += 1
        return 3 if calls["n"] == 1 else 0

    monkeypatch.setattr(backup, "_tables", fake_tables)
    with pytest.raises(backup.BackupError, match="copied empty"):
        backup.create_backup(data, tmp_path / "bk", "1")


def test_default_and_explicit_targets_inside_app_folder_refused(data, tmp_path):
    for target in (data.parent / "echospeak-backups", data.parent, data / "x"):
        with pytest.raises(backup.BackupError, match="outside the app folder"):
            backup.create_backup(data, target, "1")
    link = tmp_path / "alias"
    link.symlink_to(data.parent)
    with pytest.raises(backup.BackupError, match="outside the app folder"):
        backup.create_backup(data, link / "sub", "1")


def test_errors_are_clean_and_partial_folder_is_marked(data, tmp_path, monkeypatch):
    def boom(src, dst, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(backup.shutil, "copy2", boom)
    root = tmp_path / "bk"
    with pytest.raises(backup.BackupError, match="No space left") as e:
        backup.create_backup(data, root, "1")
    left = list(root.iterdir())
    assert len(left) == 1 and (left[0] / backup.INCOMPLETE_NAME).exists() and str(left[0]) in str(e.value)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(left[0], tmp_path / "r", live_data_dir=data)


def _unreadable(monkeypatch, folder):
    """Listing that folder is refused (a mode of 000 would not stop a test run as root)."""
    real = os.scandir

    def scandir(path):
        if str(path) == str(folder):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)
    monkeypatch.setattr(os, "scandir", scandir)


def test_a_folder_that_cannot_be_read_stops_the_backup_and_is_named(data, tmp_path, monkeypatch, capsys):
    (data / "chats" / "old").mkdir(parents=True)
    (data / "chats" / "old" / "one.json").write_text("precious")
    monkeypatch.setenv("ECHOSPEAK_DATA_DIR", str(data))
    with monkeypatch.context() as refused:
        _unreadable(refused, data / "chats" / "old")
        with pytest.raises(backup.BackupError, match=r"cannot read the folder chats/old: Permission denied.*INCOMPLETE"):
            backup.create_backup(data, tmp_path / "bk", "1")
        assert cli.main(["backup", "--to", str(tmp_path / "bk2")]) == 1
    said = capsys.readouterr()
    assert "chats/old" in said.err and "written and verified" not in said.out
    folder = next((tmp_path / "bk").iterdir())
    assert (folder / backup.INCOMPLETE_NAME).exists()           # it can't be mistaken for a good one
    folder = backup.create_backup(data, tmp_path / "bk3", "1")  # readable again: complete
    assert (folder / "data" / "chats" / "old" / "one.json").read_text() == "precious"


def test_a_data_folder_that_cannot_be_read_at_all_is_an_error(data, tmp_path, monkeypatch):
    _unreadable(monkeypatch, data)
    with pytest.raises(backup.BackupError, match="cannot read the folder"):
        backup.create_backup(data, tmp_path / "bk", "1")


def test_a_folder_deleted_while_listing_is_skipped_with_a_note(data, tmp_path, monkeypatch):
    (data / "zz-temp").mkdir()
    real = os.scandir

    def scandir(path):
        if str(path).endswith("zz-temp") and "live" in str(path):
            (data / "zz-temp").rmdir()
        return real(path)
    monkeypatch.setattr(os, "scandir", scandir)
    lines = []
    folder = backup.create_backup(data, tmp_path / "bk", "1", log=lines.append)
    assert any("vanished while listing: zz-temp" in line for line in lines)
    assert backup.verify_backup(folder) == []


def test_vanished_files_are_skipped_with_a_note(data, tmp_path, monkeypatch):
    (data / "tmp.json.tmp.123").write_text("x")
    real = backup.shutil.copy2

    def vanish(src, dst, **kw):
        if str(src).endswith(".tmp.123"):
            raise FileNotFoundError(str(src))
        return real(src, dst, **kw)
    monkeypatch.setattr(backup.shutil, "copy2", vanish)
    lines = []
    folder = backup.create_backup(data, tmp_path / "bk", "1", log=lines.append)
    assert any("vanished" in l for l in lines)
    assert not (folder / backup.INCOMPLETE_NAME).exists()
    assert backup.verify_backup(folder) == []


def test_locked_database_stops_cleanly(data, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "SQLITE_DEADLINE_S", 1.0)
    c = sqlite3.connect(data / "j.db", isolation_level=None)
    c.execute("PRAGMA journal_mode=DELETE")
    c.execute("CREATE TABLE t(v)")
    c.execute("BEGIN EXCLUSIVE")
    t0 = __import__("time").monotonic()
    try:
        with pytest.raises(backup.BackupError, match="j.db"):
            backup.create_backup(data, tmp_path / "bk", "1")
    finally:
        c.execute("ROLLBACK")
        c.close()
    assert __import__("time").monotonic() - t0 < 30


def test_mtimes_survive_backup_and_restore(data, tmp_path):
    os.utime(data / "a.txt", (1_000_000_000, 1_000_000_000))
    os.utime(data / "chats.db", (1_100_000_000, 1_100_000_000))
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    dest = backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)
    for root in (folder / "data", dest):
        assert int((root / "a.txt").stat().st_mtime) == 1_000_000_000
        assert int((root / "chats.db").stat().st_mtime) == 1_100_000_000


def test_verify_catches_modes_extras_empty_dirs_and_hardlinks(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    assert backup.verify_backup(folder) == []
    sec = folder / "data" / "settings.secrets.json"
    os.chmod(sec, 0o644)
    assert any("mode 600" in p for p in backup.verify_backup(folder))
    os.chmod(sec, 0o600)
    (folder / "data" / "emptydir").mkdir(mode=0o700)
    assert any("emptydir" in p for p in backup.verify_backup(folder))
    (folder / "data" / "emptydir").rmdir()
    (folder / "stray.txt").write_text("x")
    assert any("stray.txt" in p for p in backup.verify_backup(folder))
    (folder / "stray.txt").unlink()
    os.chmod(folder, 0o755)
    assert any("backup folder" in p for p in backup.verify_backup(folder))
    os.chmod(folder, 0o700)
    outside = tmp_path / "hl"
    os.link(folder / "data" / "a.txt", outside)
    assert any("hard-linked" in p for p in backup.verify_backup(folder))


def test_empty_source_dirs_are_kept(data, tmp_path):
    (data / "emptyd" / "inner").mkdir(parents=True)
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    dest = backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)
    assert (dest / "emptyd" / "inner").is_dir()


@pytest.mark.parametrize("bad", ['{"format": 1}', '{"format": 1, "files": "x", "dirs": []}', "[]",
                                 '{"format": 1, "files": [{"path": "a"}], "dirs": []}'])
def test_malformed_manifest_gives_clean_error(data, tmp_path, bad, capsys):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    (folder / "MANIFEST.json").write_text(bad)
    assert cli.main(["backup", "--verify", str(folder)]) == 1
    err = capsys.readouterr().err
    assert "malformed" in err or "unknown backup format" in err
    with pytest.raises(backup.BackupError):
        backup.load_manifest(folder)


def test_restore_modes_700_and_logs_private(data, tmp_path):
    (data / "logs").mkdir()
    (data / "logs" / "app.log").write_text("l")
    os.chmod(data / "logs" / "app.log", 0o644)
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    existing = tmp_path / "r"
    existing.mkdir(mode=0o755)
    os.chmod(existing, 0o755)
    dest = backup.restore_backup(folder, existing, live_data_dir=data)
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    assert stat.S_IMODE((dest / "sub").stat().st_mode) == 0o700
    assert stat.S_IMODE((dest / "logs" / "app.log").stat().st_mode) == 0o600


def test_restore_never_follows_a_symlink_planted_after_the_empty_check(data, tmp_path, monkeypatch):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    dest = tmp_path / "r"
    outside = tmp_path / "outside"
    outside.mkdir()

    def plant(working):  # runs after the emptiness check, before the first write
        os.symlink(outside, working / "sub")
    monkeypatch.setattr(backup, "_after_empty_check", plant)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(folder, dest, live_data_dir=data)
    assert os.listdir(outside) == []
    assert not dest.exists()


def test_live_dir_is_required(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    with pytest.raises(TypeError):
        backup.restore_backup(folder, tmp_path / "r")


def test_bind_mount_style_alias_via_inode(data, tmp_path, monkeypatch):
    # a different path with the same device+inode as the live folder is refused (what a bind mount looks like)
    real_realpath = os.path.realpath
    alias = tmp_path / "alias"
    alias.mkdir()
    real_stat = os.stat

    def fake_stat(p, *a, **k):
        if str(p) == str(alias):
            return real_stat(data.parent, *a, **k)
        return real_stat(p, *a, **k)
    monkeypatch.setattr(backup.os, "stat", fake_stat)
    with pytest.raises(backup.BackupError, match="outside the app folder"):
        backup.create_backup(data, alias / "sub", "1")
    with pytest.raises(backup.BackupError, match="overlaps"):
        folder_dummy = tmp_path / "nofolder"
        folder_dummy.mkdir()
        (folder_dummy / "MANIFEST.json").write_text('{"format":1,"files":[],"dirs":[]}')
        backup.restore_backup(folder_dummy, alias, live_data_dir=data)


def test_sqlite_detected_by_header_not_name(tmp_path):
    d = tmp_path / "app" / "runtime"
    d.mkdir(parents=True)
    c = sqlite3.connect(d / "state.data")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute("CREATE TABLE t(v)")
    c.execute("INSERT INTO t VALUES ('in-wal')")
    c.commit()
    folder = backup.create_backup(d, tmp_path / "bk", "1")
    c.close()
    assert sqlite3.connect(folder / "data" / "state.data").execute("SELECT v FROM t").fetchall() == [("in-wal",)]


def test_a_file_named_like_a_sidecar_of_a_non_database_is_kept(data, tmp_path):
    (data / "notes").write_text("n")
    (data / "notes-wal").write_text("keep me")
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    assert (folder / "data" / "notes-wal").read_text() == "keep me"


def test_corrupt_database_is_copied_and_reported_unhealthy(data, tmp_path):
    (data / "bad.db").write_bytes(b"SQLite format 3\x00" + os.urandom(5000))
    lines = []
    folder = backup.create_backup(data, tmp_path / "bk", "1", log=lines.append)
    assert any("NOT healthy" in l and "bad.db" in l for l in lines)
    assert backup.load_manifest(folder)["unhealthy_databases"] == ["bad.db"]


def test_oauth_file_is_treated_as_secret():
    assert backup.is_secret("mcp/oauth.json")


def test_deadline_stops_a_stalled_copy(data, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "SQLITE_DEADLINE_S", -1.0)
    with pytest.raises(backup.BackupError, match="chats.db stayed locked"):
        backup.create_backup(data, tmp_path / "bk", "1")


def test_read_only_look_at_a_backed_up_database_keeps_verify_green(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    c = sqlite3.connect(Path(folder / "data" / "chats.db").as_uri() + "?mode=ro", uri=True)
    assert c.execute("SELECT count(*) FROM t").fetchone()[0] >= 500
    c.close()
    assert backup.verify_backup(folder) == []
    backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)


def test_verify_ignores_empty_sidecars_but_not_other_extras(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    (folder / "data" / "chats.db-wal").write_bytes(b"")
    (folder / "data" / "chats.db-shm").write_bytes(b"\0" * 32768)
    assert backup.verify_backup(folder) == []
    (folder / "data" / "chats.db-wal").write_bytes(b"data")
    assert any("chats.db-wal" in p for p in backup.verify_backup(folder))


def test_failed_restore_goes_to_a_marked_sibling_and_leaves_target_alone(data, tmp_path, monkeypatch):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    real = backup.shutil.copyfileobj
    n = {"i": 0}

    def flaky(r, w, size):
        n["i"] += 1
        if n["i"] == 2:
            raise OSError(28, "No space left on device")
        return real(r, w, size)
    monkeypatch.setattr(backup.shutil, "copyfileobj", flaky)
    for target_exists in (False, True):
        n["i"] = 0
        dest = tmp_path / ("r_exists" if target_exists else "r_new")
        if target_exists:
            dest.mkdir()
        with pytest.raises(backup.BackupError, match="UNFINISHED") as e:
            backup.restore_backup(folder, dest, live_data_dir=data)
        assert "was not changed" in str(e.value) and "left as it is" not in str(e.value)
        assert (not dest.exists()) or os.listdir(dest) == []
        left = [p for p in tmp_path.iterdir() if p.name.startswith(dest.name + ".restoring-")]
        assert len(left) == 1 and (left[0] / backup.INCOMPLETE_NAME).exists()


def test_successful_restore_leaves_no_working_folder(data, tmp_path):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)
    assert [p.name for p in tmp_path.iterdir() if ".restoring-" in p.name] == []
    assert not (tmp_path / "r" / backup.INCOMPLETE_NAME).exists()


def test_data_folder_reached_through_a_symlink_still_guards_the_app_folder(data, tmp_path):
    link = tmp_path / "shortcut"
    link.symlink_to(data)  # a name that is not "runtime"
    with pytest.raises(backup.BackupError, match="outside the app folder"):
        backup.create_backup(link, data.parent / "x", "1")


def test_restore_applies_only_owner_permission_bits(data, tmp_path):
    import json
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    mp = folder / "MANIFEST.json"
    m = json.loads(mp.read_text())
    for e in m["files"]:
        if e["path"] == "a.txt":
            e["mode"] = 0o6777
    mp.write_text(json.dumps(m))
    os.chmod(folder / "data" / "a.txt", 0o700)
    dest = backup.restore_backup(folder, tmp_path / "r", live_data_dir=data)
    assert stat.S_IMODE((dest / "a.txt").stat().st_mode) == 0o700


def test_database_deleted_between_listing_and_copy_is_skipped(data, tmp_path, monkeypatch):
    def gone(src, dst, rel):
        if rel == "chats.db":
            os.unlink(src)
            raise sqlite3.OperationalError("unable to open database file")
        return 0, True
    monkeypatch.setattr(backup, "_copy_sqlite", gone)
    lines = []
    folder = backup.create_backup(data, tmp_path / "bk", "1", log=lines.append)
    assert any("vanished" in l and "chats.db" in l for l in lines)
    assert backup.verify_backup(folder) == []


def test_restore_refuses_a_mount_point(data, tmp_path, monkeypatch):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    mnt = tmp_path / "mnt"
    mnt.mkdir()
    real = os.path.ismount
    monkeypatch.setattr(backup.os.path, "ismount", lambda p: str(p) == str(mnt) or real(p))
    with pytest.raises(backup.BackupError, match="mount point"):
        backup.restore_backup(folder, mnt, live_data_dir=data)
    assert os.listdir(tmp_path / "mnt") == [] and not [p for p in tmp_path.iterdir() if ".restoring-" in p.name]


def test_relative_targets_are_normalised(data, tmp_path, monkeypatch, capsys):
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    work = tmp_path / "work"
    work.mkdir()
    (work / "x").mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("ECHOSPEAK_DATA_DIR", str(data))
    (work / "keep").write_text("k")
    assert cli.main(["restore", str(folder), "--to", "."]) == 1          # not empty: clean refusal
    assert cli.main(["restore", str(folder), "--to", "x/.."]) == 1       # same folder
    assert "current folder" in capsys.readouterr().err
    assert cli.main(["restore", str(folder), "--to", "/"]) == 1
    (work / "keep").unlink()
    (work / "x").rmdir()
    assert cli.main(["restore", str(folder), "--to", "."]) == 1          # even empty: it would replace the cwd
    assert "current folder" in capsys.readouterr().err and os.listdir(work) == []
    assert cli.main(["restore", str(folder), "--to", "new"]) == 0
    assert (work / "new" / "a.txt").read_text() == "alpha"
    # A target with '..' is refused (a symlink before it would send it somewhere else; see the test below).
    capsys.readouterr()
    assert cli.main(["backup", "--to", "bk2/../bk3"]) == 1
    assert "'..'" in capsys.readouterr().err
    assert not (work / "bk3").exists() and not (work / "bk2").exists()


def test_a_target_with_dotdot_is_refused_not_silently_moved(data, tmp_path, monkeypatch):
    # `ln/../new` where ln is a symlink: the shell means <ln's real parent>/new, a text-only resolve gives <cwd>/new.
    # Either way the user named a place EchoSpeak can't be sure of, so it refuses and asks for a plain path.
    folder = backup.create_backup(data, tmp_path / "bk", "1")
    elsewhere = tmp_path / "elsewhere" / "sub"
    elsewhere.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ln").symlink_to(elsewhere)
    for target in ("ln/../new", str(tmp_path / "ln" / ".." / "new"), "x/../new"):
        with pytest.raises(backup.BackupError, match=r"\.\."):
            backup.restore_backup(folder, Path(target), live_data_dir=data)
        with pytest.raises(backup.BackupError, match=r"\.\."):
            backup.create_backup(data, Path(target), "1")
    assert not (tmp_path / "new").exists() and not (tmp_path / "elsewhere" / "new").exists()
