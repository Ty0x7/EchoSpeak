"""Copy-only backup, verify and restore of the EchoSpeak data folder.

Never deletes anything and never overwrites anything. The live data folder is only read. (Opening a
WAL-mode database read-only can leave empty -wal/-shm files beside it; they hold no data.)
SQLite files are copied with the online backup API, never as raw bytes of a live database.
Symlinks are recorded in the manifest and never followed.

Not copied: webview storage and logs outside the data folder, and whatever symlinks point at.
Credentials are sealed with a key held by the desktop keyring for the folder's path, so restored
sign-ins open only on the same machine, user and path.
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
from urllib.parse import quote

MANIFEST_NAME = "MANIFEST.json"
INCOMPLETE_NAME = "INCOMPLETE"
PAYLOAD_DIR = "data"
FORMAT = 1
READS_FORMATS = [1]
SQLITE_DEADLINE_S = 60.0
_DB_SIDECARS = ("-wal", "-shm", "-journal")
_SECRET_WORDS = ("secret", "token", "credential", "password", "apikey", "api_key", "api-key", "auth_key",
                 "oauth", "endpoint.json", ".pem", ".key", "id_rsa", ".env")
_FLAGS_O = getattr(os, "O_NOFOLLOW", 0)


class BackupError(Exception):
    pass


def default_backup_root() -> Path:
    """Outside the whole app folder, so an uninstall or reset of the app does not take backups with it."""
    return Path.home() / "echospeak-backups"


def app_folder(data_dir: Path) -> Path:
    """The folder that holds the data folder and the app's other state (webview storage, logs)."""
    data_dir = Path(os.path.realpath(data_dir))
    return data_dir.parent if data_dir.name == "runtime" else data_dir


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_secret(rel: str) -> bool:
    low = rel.lower()
    return any(w in low for w in _SECRET_WORDS)


def _under(path: Path, guard: Path) -> bool:
    """True if path is guard or inside it, by realpath and by device+inode of every ancestor (bind mounts)."""
    try:
        g = os.stat(guard)
    except OSError:
        return False
    p = Path(os.path.realpath(path))
    for q in [p, *p.parents]:
        try:
            st = os.stat(q)
        except OSError:
            continue
        if (st.st_dev, st.st_ino) == (g.st_dev, g.st_ino):
            return True
    return False


def _overlaps(a: Path, b: Path) -> bool:
    return _under(a, b) or _under(b, a)


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


class _Walk:
    """Entries below root without following symlinks: (rel, kind, path), kind dir/file/symlink/other."""

    def __init__(self, root: Path, notes: Optional[list] = None):
        self.root, self.notes = Path(root), notes

    def _unlisted(self, exc: OSError) -> None:
        """os.walk leaves out a folder it cannot list without a word; a backup must not."""
        if self.notes is None:
            return   # checking a finished backup: its manifest already says what is missing
        rel = os.path.relpath(exc.filename or self.root, self.root)
        if isinstance(exc, FileNotFoundError) and rel != ".":
            self.notes.append(f"vanished while listing: {rel}")
            return
        raise BackupError(f"cannot read the folder {rel if rel != '.' else self.root}: {exc.strerror}; "
                          "the backup would be incomplete") from None

    def __iter__(self):
        for dp, dirs, files in os.walk(self.root, onerror=self._unlisted, followlinks=False):
            rootp = Path(dp)
            keep = []
            for d in sorted(dirs):
                p = rootp / d
                rel = str(p.relative_to(self.root))
                if p.is_symlink():
                    yield rel, "symlink", p
                else:
                    keep.append(d)
                    yield rel, "dir", p
            dirs[:] = keep
            for name in sorted(files):
                p = rootp / name
                rel = str(p.relative_to(self.root))
                try:
                    mode = p.lstat().st_mode
                except FileNotFoundError:
                    if self.notes is not None:
                        self.notes.append(f"vanished while listing: {rel}")
                    continue
                if stat.S_ISLNK(mode):
                    yield rel, "symlink", p
                elif stat.S_ISREG(mode):
                    yield rel, "file", p
                else:
                    yield rel, "other", p


class _Busy(Exception):
    pass


def _tables(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0])


def _copy_sqlite(src: Path, dst: Path, rel: str) -> tuple[int, bool]:
    """Consistent, bounded copy of a live database. Returns (user_version, healthy)."""
    uri = Path(os.path.abspath(src)).as_uri() + "?mode=ro"
    deadline = time.monotonic() + SQLITE_DEADLINE_S

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise _Busy()

    source = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        try:
            src_tables = _tables(source)
            user_version = int(source.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise BackupError(f"database {rel} is locked by another process; backup stopped") from None
            raise
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target, pages=200, progress=progress, sleep=0.05)
            # The copy keeps the source's WAL mode; looking at it read-only would then leave -wal/-shm
            # beside it. Plain journal mode keeps the backup one file. The app turns WAL back on itself.
            target.execute("PRAGMA journal_mode=DELETE")
        except _Busy:
            raise BackupError(f"database {rel} stayed locked for {int(SQLITE_DEADLINE_S)} s; backup stopped") from None
        finally:
            target.close()
    finally:
        source.close()
    check = sqlite3.connect(str(dst))
    try:
        ok = check.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        if src_tables and _tables(check) == 0:
            raise BackupError(f"database {rel} was copied empty although the source has {src_tables} tables")
    finally:
        check.close()
    return user_version, ok


def _mkdirs(root: Path, rel: str) -> None:
    cur = root
    for part in Path(rel).parts:
        cur = cur / part
        if not cur.exists():
            cur.mkdir(mode=0o700)
        os.chmod(cur, 0o700)


def _plain_target(path) -> Path:
    """A --to with `..` in it is refused: after a symlink the shell and a text-only resolve disagree about where it
    goes, so EchoSpeak could write somewhere the user didn't mean, without a word."""
    raw = Path(os.path.expanduser(path))
    if ".." in raw.parts:
        raise BackupError(f"refusing: the target {path} contains '..'; name the folder without '..'")
    return Path(os.path.abspath(raw))


def create_backup(data_dir: Path, dest_root: Path, app_version: str,
                  log: Callable[[str], None] = lambda _m: None) -> Path:
    data_dir, dest_root = Path(os.path.realpath(data_dir)), _plain_target(dest_root)
    if not data_dir.is_dir():
        raise BackupError(f"data folder not found: {data_dir}")
    for guard in (app_folder(data_dir), data_dir):
        if _under(dest_root, guard):
            raise BackupError(f"the backup folder must be outside the app folder ({app_folder(data_dir)}); "
                              f"choose another --to, for example ~/echospeak-backups")
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        folder = dest_root / ("echospeak-backup-" + time.strftime("%Y%m%d-%H%M%S"))
        try:
            os.mkdir(folder, 0o700)  # exclusive: refuses an existing folder
        except FileExistsError:
            raise BackupError(f"backup folder already exists, nothing was changed: {folder}") from None
        fd = os.open(folder / INCOMPLETE_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, b"This backup was not finished. Do not use it.\n")
        os.close(fd)
    except OSError as exc:
        raise BackupError(f"cannot create the backup folder under {dest_root}: {exc}") from None
    try:
        _fill(folder, data_dir, app_version, log)
    except (OSError, sqlite3.Error, BackupError) as exc:
        raise BackupError(f"{exc}. The unfinished folder was kept and is marked {INCOMPLETE_NAME}; "
                          f"it is safe to delete by hand: {folder}") from None
    return folder


def _fill(folder: Path, data_dir: Path, app_version: str, log: Callable[[str], None]) -> None:
    payload = folder / PAYLOAD_DIR
    payload.mkdir(mode=0o700)
    notes: list[str] = []
    entries = list(_Walk(data_dir, notes))
    sqlite_files = {rel for rel, kind, p in entries if kind == "file" and _is_sqlite(p)}
    files, dirs, symlinks, skipped, secrets, dbs, unhealthy = [], [], [], list(notes), [], {}, []
    for rel, kind, src in entries:
        if kind == "dir":
            _mkdirs(payload, rel)
            dirs.append(rel)
            continue
        if kind == "symlink":
            symlinks.append({"path": rel, "target": os.readlink(src)})
            continue
        if kind == "other" or any(rel.endswith(s) and rel[: -len(s)] in sqlite_files for s in _DB_SIDECARS):
            skipped.append(rel)
            continue
        dst = payload / rel
        secret = is_secret(rel)
        try:
            st = src.stat()
            if rel in sqlite_files:
                try:
                    dbs[rel], healthy = _copy_sqlite(src, dst, rel)
                except sqlite3.DatabaseError as exc:
                    if isinstance(exc, sqlite3.OperationalError):
                        if not src.exists():
                            raise FileNotFoundError(str(src)) from None
                        raise
                    shutil.copyfile(src, dst)  # unreadable as a database: keep the bytes, say so
                    dbs[rel], healthy = -1, False
                if not healthy:
                    unhealthy.append(rel)
                os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
            else:
                shutil.copy2(src, dst)
        except FileNotFoundError:
            skipped.append(f"vanished while copying: {rel}")
            if dst.exists():
                dst.unlink()  # our own half-made copy, not part of the backup
            continue
        mode = 0o600 if secret else ((st.st_mode & 0o700) or 0o600)
        os.chmod(dst, mode)
        if secret:
            secrets.append(rel)
        files.append({"path": rel, "size": dst.stat().st_size, "sha256": _sha256(dst), "mode": mode, "secret": secret})
    manifest = {
        "format": FORMAT, "reads_formats": READS_FORMATS, "app_version": app_version,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "database_schema_versions": dbs, "unhealthy_databases": unhealthy,
        "files": files, "dirs": dirs, "symlinks": symlinks, "skipped": skipped,
    }
    fd = os.open(folder / MANIFEST_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    problems = verify_backup(folder, allow_incomplete=True)
    if problems:
        raise BackupError("the new backup failed its own check: " + "; ".join(problems[:5]))
    os.unlink(folder / INCOMPLETE_NAME)  # our own marker
    log(f"files {len(files)}, databases {len(dbs)}, symlinks recorded (not followed) {len(symlinks)}, skipped {len(skipped)}")
    for s in skipped:
        log(f"skipped: {s}")
    for s in secrets:
        log(f"secret copied with mode 600: {s}")
    for s in unhealthy:
        log(f"WARNING: database copied but NOT healthy (the source is damaged): {s}")


def load_manifest(folder: Path) -> dict:
    mp = Path(folder) / MANIFEST_NAME
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"no readable {MANIFEST_NAME} in {folder}: {exc}") from None
    if not isinstance(m, dict):
        raise BackupError("manifest is malformed: not an object")
    if m.get("format") not in READS_FORMATS:
        raise BackupError(f"unknown backup format {m.get('format')!r}; this version reads {READS_FORMATS}")
    bad = None
    files, dirs = m.get("files"), m.get("dirs")
    if not isinstance(files, list):
        bad = "files is not a list"
    elif not isinstance(dirs, list) or not all(isinstance(d, str) for d in dirs):
        bad = "dirs is not a list of strings"
    elif not isinstance(m.get("symlinks", []), list):
        bad = "symlinks is not a list"
    else:
        for e in files:
            if not (isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("size"), int)
                    and isinstance(e.get("mode"), int) and isinstance(e.get("sha256"), str) and len(e["sha256"]) == 64):
                bad = f"bad file entry: {str(e)[:80]}"
                break
    if bad:
        raise BackupError(f"manifest is malformed: {bad}")
    return m


def _is_empty_sidecar(rel: str, path: Path, db_names: set) -> bool:
    for suf in _DB_SIDECARS:
        if rel.endswith(suf) and rel[: -len(suf)] in db_names:
            return suf == "-shm" or path.stat().st_size == 0
    return False


def _safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and str(p) != "."


def _safe_mode(entry: dict) -> int:
    """Owner-only bits: never setuid/setgid/sticky, never group or world."""
    return 0o600 if entry.get("secret") else ((entry["mode"] & 0o700) or 0o600)


def _check_tree(root: Path, manifest: dict) -> list[str]:
    problems, expected_files, expected_dirs = [], set(), set()
    db_names = set(manifest.get("database_schema_versions", {}))
    for rel in manifest["dirs"]:
        if not _safe_rel(rel):
            problems.append(f"unsafe path in manifest: {rel}")
        else:
            expected_dirs.add(rel)
    for entry in manifest["files"]:
        rel = entry["path"]
        if not _safe_rel(rel):
            problems.append(f"unsafe path in manifest: {rel}")
            continue
        expected_files.add(rel)
        p = root / rel
        try:
            st = p.lstat()
        except OSError:
            problems.append(f"missing: {rel}")
            continue
        if not stat.S_ISREG(st.st_mode):
            problems.append(f"missing: {rel} (not a regular file)")
        elif st.st_nlink > 1:
            problems.append(f"hard-linked, shares data with another path: {rel}")
        elif st.st_size != entry["size"]:
            problems.append(f"size differs: {rel}")
        elif _sha256(p) != entry["sha256"]:
            problems.append(f"content differs: {rel}")
        elif entry.get("secret") and stat.S_IMODE(st.st_mode) != 0o600:
            problems.append(f"secret file is not mode 600: {rel}")
        elif stat.S_IMODE(st.st_mode) != _safe_mode(entry):
            problems.append(f"mode differs: {rel}")
    if root.is_dir():
        for rel, kind, _p in _Walk(root):
            if kind == "dir":
                if rel not in expected_dirs:
                    problems.append(f"folder not in manifest: {rel}")
                elif stat.S_IMODE(_p.lstat().st_mode) != 0o700:
                    problems.append(f"folder is not mode 700: {rel}")
            elif rel not in expected_files:
                if _is_empty_sidecar(rel, _p, db_names):
                    continue  # a read-only look at a database leaves these; they hold no data
                problems.append(f"not in manifest: {rel}")
    return problems


def verify_backup(folder: Path, allow_incomplete: bool = False) -> list[str]:
    """Empty list means the backup matches its manifest. Detects corruption, not deliberate tampering."""
    folder = Path(folder)
    m = load_manifest(folder)
    problems = []
    for entry in sorted(os.listdir(folder)):
        if entry == INCOMPLETE_NAME:
            if not allow_incomplete:
                problems.append("marked INCOMPLETE: the backup did not finish")
        elif entry not in (MANIFEST_NAME, PAYLOAD_DIR):
            problems.append(f"unexpected entry outside {PAYLOAD_DIR}/: {entry}")
    if stat.S_IMODE(folder.lstat().st_mode) != 0o700:
        problems.append("backup folder is not mode 700")
    if stat.S_IMODE((folder / MANIFEST_NAME).lstat().st_mode) != 0o600:
        problems.append(f"{MANIFEST_NAME} is not mode 600")
    payload = folder / PAYLOAD_DIR
    if not payload.is_dir() or payload.is_symlink():
        problems.append(f"missing {PAYLOAD_DIR}/")
        return problems
    if stat.S_IMODE(payload.lstat().st_mode) != 0o700:
        problems.append(f"{PAYLOAD_DIR}/ is not mode 700")
    return problems + _check_tree(payload, m)


def _open_dir(name: str, dir_fd: int) -> int:
    return os.open(name, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _FLAGS_O, dir_fd=dir_fd)


def restore_backup(folder: Path, dest: Path, live_data_dir: Path,
                   log: Callable[[str], None] = lambda _m: None) -> Path:
    folder, dest = Path(folder), _plain_target(dest)
    if not dest.name:
        raise BackupError("refusing: the target cannot be the top of the file system")
    if live_data_dir is None:
        raise BackupError("internal: the live data folder must be given")
    m = load_manifest(folder)
    for live in (Path(live_data_dir), app_folder(Path(live_data_dir))):
        if _overlaps(dest, live):
            raise BackupError("refusing: the target is, or overlaps, the live data folder or app folder. "
                              "Restore to a new folder, then swap it in by hand.")
    if _overlaps(dest, folder):
        raise BackupError("refusing: the target overlaps the backup")
    if dest.is_symlink():
        raise BackupError("refusing: the target is a symlink")
    if dest.exists() and os.path.realpath(dest) == os.path.realpath(os.getcwd()):
        raise BackupError("refusing: the target is the current folder (it would be replaced under your shell); "
                          "name a new folder instead")
    if dest.exists() and os.path.ismount(dest):
        raise BackupError(f"refusing: the target is a mount point ({dest}); restore into a new folder on it, "
                          f"for example {dest / 'echospeak-data'}")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise BackupError(f"refusing: the target is not empty: {dest}")
    problems = verify_backup(folder)
    if problems:
        raise BackupError("the backup does not match its manifest, nothing restored: " + "; ".join(problems[:5]))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp = dest.with_name(f"{dest.name}.restoring-{stamp}")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.mkdir(tmp, 0o700)  # exclusive: a leftover with this name is refused
    except OSError as exc:
        raise BackupError(f"cannot create the working folder {tmp}: {exc}") from None
    marker = tmp / INCOMPLETE_NAME
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, b"This restore was not finished. Do not use it.\n")
        os.close(fd)
        _restore_files(folder / PAYLOAD_DIR, tmp, m)
        os.unlink(marker)  # our own marker
        problems = _check_tree(tmp, m)
        if problems:
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            raise BackupError("the restored copy does not match the manifest: " + "; ".join(problems[:5]))
        os.rename(tmp, dest)  # only now does the target appear (an empty target folder is replaced)
    except (OSError, BackupError) as exc:
        if not marker.exists() and tmp.exists():
            try:
                os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except OSError:
                pass
        raise BackupError(f"{exc}. The target {dest} was not changed. An UNFINISHED copy is kept at {tmp} "
                          f"(marked {INCOMPLETE_NAME}); do not use it, delete it by hand when you are done.") from None
    for s in m.get("symlinks", []):
        log(f"symlink recorded, not recreated: {s['path']} -> {s['target']}")
    return dest


def _after_empty_check(_path: Path) -> None:
    """Test hook: runs between the emptiness check and the first write."""


def _restore_files(src_root: Path, dest: Path, m: dict) -> None:
    """Writes through one open directory handle, with O_EXCL and O_NOFOLLOW: a file or symlink planted
    after the emptiness check is refused instead of followed or overwritten."""
    top = os.open(dest, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _FLAGS_O)
    handles = {"": top}
    try:
        if set(os.listdir(top)) - {INCOMPLETE_NAME}:
            raise BackupError(f"refusing: the working folder is not empty: {dest}")
        os.fchmod(top, 0o700)
        _after_empty_check(dest)

        def dir_fd(rel: str) -> int:
            if rel in handles:
                return handles[rel]
            parent, _, name = rel.rpartition("/")
            pfd = dir_fd(parent)
            try:
                os.mkdir(name, 0o700, dir_fd=pfd)
            except FileExistsError:
                pass  # made earlier by this restore; a planted symlink fails the NOFOLLOW open below
            handles[rel] = _open_dir(name, pfd)
            os.fchmod(handles[rel], 0o700)
            return handles[rel]

        for rel in m["dirs"]:
            dir_fd(Path(rel).as_posix())
        for entry in m["files"]:
            rel = Path(entry["path"]).as_posix()
            parent, _, name = rel.rpartition("/")
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FLAGS_O, 0o600, dir_fd=dir_fd(parent))
            src = src_root / entry["path"]
            with open(src, "rb") as r, os.fdopen(fd, "wb") as w:
                shutil.copyfileobj(r, w, 1 << 20)
                w.flush()
                os.fchmod(w.fileno(), _safe_mode(entry))
                st = src.stat()
                os.utime(w.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
    finally:
        for fd in handles.values():
            os.close(fd)
