"""echospeak backup / restore: copy-only, manifest-checked, sealed on synthetic data."""
import hashlib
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
    with pytest.raises(backup.BackupError, match="outside the data folder"):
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
    assert cli.main(["backup"]) == 0
    made = list((data.parent / "echospeak-backups").iterdir())
    assert len(made) == 1
    assert cli.main(["backup", "--verify", str(made[0])]) == 0
    assert cli.main(["restore", str(made[0]), "--to", str(data)]) == 1
    assert cli.main(["restore", str(made[0]), "--to", str(tmp_path / "out")]) == 0
    assert "live data folder was not touched" in capsys.readouterr().out
