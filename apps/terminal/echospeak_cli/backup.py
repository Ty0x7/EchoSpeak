"""Copy-only backup, verify and restore of the EchoSpeak data folder.

Never deletes, never overwrites, never touches the live data folder except to read it.
SQLite files are copied with the online backup API, never as raw bytes of a live database.
Symlinks are recorded in the manifest and never followed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import time
from pathlib import Path
from typing import Callable, Optional

MANIFEST_NAME = "MANIFEST.json"
PAYLOAD_DIR = "data"
FORMAT = 1
READS_FORMATS = [1]
_DB_SUFFIXES = (".db", ".sqlite", ".sqlite3")
_DB_SIDECARS = ("-wal", "-shm", "-journal")
_SECRET_WORDS = ("secret", "token", "credential", "password", "apikey", "api_key", "api-key", "auth_key",
                 "endpoint.json", ".pem", ".key", "id_rsa", ".env")


class BackupError(Exception):
    pass


def default_backup_root(data_dir: Path) -> Path:
    """Next to the data folder, named so it is obvious."""
    return data_dir.parent / "echospeak-backups"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_secret(rel: str) -> bool:
    low = rel.lower()
    return any(w in low for w in _SECRET_WORDS)


def _is_sqlite(path: Path) -> bool:
    if not path.name.lower().endswith(_DB_SUFFIXES):
        return False
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _is_sidecar(path: Path) -> bool:
    for suf in _DB_SIDECARS:
        if path.name.endswith(suf) and (path.with_name(path.name[: -len(suf)])).exists():
            return True
    return False


def _copy_sqlite(src: Path, dst: Path) -> int:
    """Consistent copy of a live database; returns its user_version."""
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
        finally:
            target.close()
        return int(source.execute("PRAGMA user_version").fetchone()[0])
    finally:
        source.close()


def _inside(child: Path, parent: Path) -> bool:
    child, parent = child.resolve(), parent.resolve()
    return child == parent or parent in child.parents


def _walk(data_dir: Path):
    """Yield (relpath, kind, path) without following symlinks. kind: file, symlink, other."""
    for root, dirs, files in os.walk(data_dir, followlinks=False):
        rootp = Path(root)
        keep = []
        for d in sorted(dirs):
            p = rootp / d
            if p.is_symlink():
                yield str(p.relative_to(data_dir)), "symlink", p
            else:
                keep.append(d)
        dirs[:] = keep
        for name in sorted(files):
            p = rootp / name
            rel = str(p.relative_to(data_dir))
            if p.is_symlink():
                yield rel, "symlink", p
            elif stat.S_ISREG(p.lstat().st_mode):
                yield rel, "file", p
            else:
                yield rel, "other", p


def create_backup(data_dir: Path, dest_root: Path, app_version: str,
                  log: Callable[[str], None] = lambda _m: None) -> Path:
    data_dir = Path(data_dir)
    dest_root = Path(dest_root)
    if not data_dir.is_dir():
        raise BackupError(f"data folder not found: {data_dir}")
    if _inside(dest_root, data_dir):
        raise BackupError("the backup folder must be outside the data folder")
    dest_root.mkdir(parents=True, exist_ok=True)
    folder = dest_root / ("echospeak-backup-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.mkdir(folder, 0o700)  # exclusive: refuses an existing folder
    except FileExistsError:
        raise BackupError(f"backup folder already exists, nothing was changed: {folder}") from None
    payload = folder / PAYLOAD_DIR
    payload.mkdir(mode=0o700)
    files, symlinks, skipped, secrets, dbs = [], [], [], [], {}
    for rel, kind, src in _walk(data_dir):
        if kind == "symlink":
            symlinks.append({"path": rel, "target": os.readlink(src)})
            continue
        if kind == "other" or _is_sidecar(src):
            skipped.append(rel)
            continue
        dst = payload / rel
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        secret = is_secret(rel)
        if _is_sqlite(src):
            dbs[rel] = _copy_sqlite(src, dst)
        else:
            shutil.copyfile(src, dst)
        os.chmod(dst, 0o600 if secret else (src.stat().st_mode & 0o777) or 0o600)
        if secret:
            secrets.append(rel)
        files.append({"path": rel, "size": dst.stat().st_size, "sha256": _sha256(dst), "secret": secret})
    manifest = {
        "format": FORMAT,
        "reads_formats": READS_FORMATS,
        "app_version": app_version,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "database_schema_versions": dbs,
        "files": files,
        "symlinks": symlinks,
        "skipped": skipped,
    }
    fd = os.open(folder / MANIFEST_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    problems = verify_backup(folder)
    if problems:
        raise BackupError("the new backup failed its own check: " + "; ".join(problems[:5]))
    log(f"files {len(files)}, databases {len(dbs)}, symlinks recorded (not followed) {len(symlinks)}, skipped {len(skipped)}")
    for s in secrets:
        log(f"secret copied with mode 600: {s}")
    return folder


def load_manifest(folder: Path) -> dict:
    mp = Path(folder) / MANIFEST_NAME
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"no readable {MANIFEST_NAME} in {folder}: {exc}") from None
    if m.get("format") not in READS_FORMATS:
        raise BackupError(f"unknown backup format {m.get('format')!r}; this version reads {READS_FORMATS}")
    return m


def _safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts


def _check_tree(root: Path, manifest: dict) -> list[str]:
    problems, expected = [], set()
    for entry in manifest["files"]:
        rel = entry["path"]
        if not _safe_rel(rel):
            problems.append(f"unsafe path in manifest: {rel}")
            continue
        expected.add(rel)
        p = root / rel
        if p.is_symlink() or not p.is_file():
            problems.append(f"missing: {rel}")
        elif p.stat().st_size != entry["size"]:
            problems.append(f"size differs: {rel}")
        elif _sha256(p) != entry["sha256"]:
            problems.append(f"content differs: {rel}")
    if root.is_dir():
        for rel, kind, _p in _walk(root):
            if rel not in expected:
                problems.append(f"not in manifest: {rel}")
    return problems


def verify_backup(folder: Path) -> list[str]:
    """Empty list means the backup matches its manifest."""
    m = load_manifest(folder)
    return _check_tree(Path(folder) / PAYLOAD_DIR, m)


def restore_backup(folder: Path, dest: Path, live_data_dir: Optional[Path] = None,
                   log: Callable[[str], None] = lambda _m: None) -> Path:
    folder, dest = Path(folder), Path(dest)
    m = load_manifest(folder)
    if live_data_dir is not None:
        live = Path(live_data_dir)
        if _inside(dest, live) or _inside(live, dest):
            raise BackupError("refusing: the target is, or overlaps, the live data folder. "
                              "Restore to a new folder, then swap it in by hand.")
    if _inside(dest, folder) or _inside(folder, dest):
        raise BackupError("refusing: the target overlaps the backup")
    if dest.is_symlink():
        raise BackupError("refusing: the target is a symlink")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise BackupError(f"refusing: the target is not empty: {dest}")
    problems = verify_backup(folder)
    if problems:
        raise BackupError("the backup does not match its manifest, nothing restored: " + "; ".join(problems[:5]))
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    src_root = folder / PAYLOAD_DIR
    for entry in m["files"]:
        rel = entry["path"]
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(src_root / rel, dst)
        os.chmod(dst, 0o600 if entry.get("secret") else ((src_root / rel).stat().st_mode & 0o777) or 0o600)
    problems = _check_tree(dest, m)
    if problems:
        raise BackupError("the restored copy does not match the manifest: " + "; ".join(problems[:5]))
    for s in m.get("symlinks", []):
        log(f"symlink recorded, not recreated: {s['path']} -> {s['target']}")
    return dest
