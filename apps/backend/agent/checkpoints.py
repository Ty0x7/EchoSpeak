"""Change checkpoints (undo system) for EchoSpeak.

Creates a backup of files before mutations (file_write, file_delete)
and provides an undo mechanism to revert to the last state.
"""

from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import stat
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, Any, Iterable, List, Optional
from loguru import logger

from agent.atomic_replace import replace as atomic_replace

# Use the same configurable durable root as approvals, executions, active work,
# and memory. Tests set this before imports and therefore cannot touch live data.
try:
    from config import DATA_DIR
except Exception:  # pragma: no cover - import-safe fallback
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CHECKPOINTS_DIR = Path(DATA_DIR) / "checkpoints"
_KEPT = 50
# Backups that versions before the clean-up left behind are kept: only the backups that a save drops from the history
# are removed. True removes the old ones too.
_REMOVE_OLD_LEFTOVERS = False
# Names this module gives its backups; older versions left out the random part.
_BACKUP_NAME = re.compile(r"(\d{13})_.+\.bak", re.DOTALL)
_DAMAGED_INDEX = re.compile(r"checkpoints_index\.damaged-(\d{13})-[0-9a-f]{8}\.json")
# What a file held just before undo put a backup over it.
_UNDONE_NAME = re.compile(r"(\d{13})_.+\.undone", re.DOTALL)
# Held from reading the index to writing it back, so agents working in parallel don't drop each other's entries.
_LOCK = threading.RLock()


class BackupError(ValueError):
    """A file couldn't be backed up, so the change that needs the backup must not be made."""


def _safe_init() -> None:
    try:
        CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
        # The backups hold what private files hold, so only the owner may look in here.
        if os.name != "nt" and CHECKPOINTS_DIR.stat().st_mode & 0o077:
            CHECKPOINTS_DIR.chmod(0o700)
    except Exception:
        pass


def _load_index() -> List[Dict[str, Any]]:
    """The undo history, oldest first. Raises ValueError if the file is damaged, OSError if it can't be read."""
    _safe_init()
    index_path = CHECKPOINTS_DIR / "checkpoints_index.json"
    if not index_path.exists():
        return []
    data = json.loads(index_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(entry, dict) for entry in data):
        raise ValueError("the checkpoints index is not a list of entries")
    return data


def _set_damaged_index_aside() -> None:
    aside = CHECKPOINTS_DIR / f"checkpoints_index.damaged-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json"
    atomic_replace(CHECKPOINTS_DIR / "checkpoints_index.json", aside)
    logger.warning("[Checkpoints] The undo history was damaged and starts again; the old file is kept as {}", aside)


def _save_index(index: List[Dict[str, Any]]) -> bool:
    _safe_init()
    index_path = CHECKPOINTS_DIR / "checkpoints_index.json"
    temp = index_path.with_name(f".{index_path.name}.{uuid.uuid4().hex[:8]}.tmp")
    # Keep index capped to latest entries
    trimmed = index[-_KEPT:]
    try:
        with open(temp, "x", encoding="utf-8", opener=_private) as handle:
            # Plain ASCII: a file name that isn't UTF-8 can't be written any other way.
            handle.write(json.dumps(trimmed, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        atomic_replace(temp, index_path)
    except Exception as exc:
        logger.warning("Failed to save checkpoints index: {}", exc)
        _remove_quietly(temp)
        return False
    _prune_backups(trimmed, dropped=index[:-_KEPT])
    return True


def _prune_backups(index: List[Dict[str, Any]], dropped: List[Dict[str, Any]]) -> None:
    """Remove backups that a full index no longer lists. Undo only goes through the index, so they can't be used.

    Goes by the files in the checkpoint folder, never by a path in the index: only regular files (no links) with a
    backup's name, not listed, and no newer than the oldest of the listed ones. A damaged index kept aside may still
    tell what the backups from its time are, so those stay as long as it does.
    """
    if len(index) < _KEPT:
        return
    try:
        oldest = min(int(entry["timestamp"]) for entry in index)
        listed = {Path(str(entry.get("backup_path") or "")).name for entry in index}
        just_dropped = {Path(str(entry.get("backup_path") or "")).name for entry in dropped}
        with os.scandir(CHECKPOINTS_DIR) as folder:
            files = [item for item in folder if item.is_file(follow_symlinks=False)]
        damaged = max((int(name.group(1)) for item in files if (name := _DAMAGED_INDEX.fullmatch(item.name))), default=0)
        for item in files:
            name = _BACKUP_NAME.fullmatch(item.name)
            if (name and damaged < int(name.group(1)) <= oldest and item.name not in listed
                    and (_REMOVE_OLD_LEFTOVERS or item.name in just_dropped)):
                _remove_quietly(Path(item.path))
    except Exception as exc:
        logger.warning("[Checkpoints] Failed to clean up old backups: {}", exc)


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _copy_in(source: Path, ending: str, timestamp: int) -> Path:
    """Copy a file's exact bytes into the checkpoint folder, readable by the owner only. Nothing is left if it fails."""
    # Unique even for two same-named files saved in the same millisecond
    # (agents working in parallel): a shared name let one backup overwrite the other.
    name = os.fsdecode(os.fsencode(source.name)[:200])  # room for the rest: a file name has at most 255 bytes
    copy = CHECKPOINTS_DIR / f"{timestamp}_{uuid.uuid4().hex[:8]}_{name}{ending}"
    try:
        with open(copy, "xb", opener=_private):
            pass
        shutil.copyfile(source, copy)
    except BaseException:
        _remove_quietly(copy)
        raise
    return copy


def _keep_present(target: Path, backup: Path) -> Optional[Path]:
    """Before undo writes over a file: a copy of what it holds now, unless that is what the backup holds.

    It may be work nobody else has, such as the user's own later changes. The newest of these copies are kept.
    """
    if not target.exists() or (target.is_file() and filecmp.cmp(target, backup, shallow=False)):
        return None
    kept = _copy_in(target, ".undone", int(time.time() * 1000))
    with os.scandir(CHECKPOINTS_DIR) as folder:
        old = sorted((item.name for item in folder
                      if _UNDONE_NAME.fullmatch(item.name) and item.is_file(follow_symlinks=False)), reverse=True)
    for name in old[_KEPT:]:
        _remove_quietly(CHECKPOINTS_DIR / name)
    return kept


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _own_backup(backup_path: str) -> Optional[Path]:
    """The backup an entry names, if it is a regular file (no link) in the checkpoint folder.

    Found by its file name, so undo still works after the data folder was copied or moved.
    """
    path = CHECKPOINTS_DIR / Path(backup_path).name
    try:
        if _BACKUP_NAME.fullmatch(path.name) and stat.S_ISREG(path.lstat().st_mode):
            return path
    except OSError:
        pass
    return None


def _restore(backup: Path, target: Path, mode: Any) -> None:
    """Put the backup's exact bytes in place of the target, which stays as it is if that fails."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(mode, int):  # entries from older versions: the file's present mode, if it is there
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
    temp = target.with_name(f".undo-{uuid.uuid4().hex}.tmp")
    try:
        with open(backup, "rb") as source, open(temp, "xb") as handle:
            if mode is not None:
                try:
                    os.chmod(temp, mode & 0o777)
                except OSError:
                    pass
            shutil.copyfileobj(source, handle)
            handle.flush()
            os.fsync(handle.fileno())
        atomic_replace(temp, target)
    except BaseException:
        _remove_quietly(temp)
        raise


def get_last_checkpoint(thread_id: str = "default", project_root: str = "") -> Optional[Dict[str, Any]]:
    """Return a copy of the checkpoint undo would consume, without mutating it."""
    wanted_thread = str(thread_id or "default")
    wanted_root = str(project_root or "").strip()
    try:
        index = _load_index()
    except (OSError, ValueError):
        return None
    for candidate in reversed(index):
        if str(candidate.get("thread_id") or "legacy") != wanted_thread:
            continue
        if wanted_root and str(candidate.get("project_root") or "").strip() != wanted_root:
            continue
        return dict(candidate)
    return None


def create_checkpoint(file_path: str, reason: str = "before_write") -> Optional[str]:
    """Create a backup checkpoint of a file before it is modified or deleted.

    For a change that goes ahead either way (a terminal command); a file tool uses back_up instead.
    Returns the backup file path, or None if file doesn't exist or error.
    """
    _safe_init()
    try:
        with _LOCK:
            p = Path(file_path).resolve()
            if not p.is_file():
                return None
            entry = _copy_entry(p, reason)
            if not _record([entry]):
                # Undo can't reach it, but it may be the only copy left once the change goes ahead.
                logger.warning("[Checkpoints] {} can't be undone from the app; its backup is {}", p.name, entry["backup_path"])
                return None
            return entry["backup_path"]
    except Exception as exc:
        logger.warning("[Checkpoints] Failed to create checkpoint: {}", exc)
        return None


def back_up(paths: Iterable[Any], reason: str) -> None:
    """Back up every file a tool is about to replace, move or delete, or raise BackupError: then the tool changes nothing.

    All of them or none: undoing one half of a move would write over the only copy of the other. Undo takes the last
    one first. A path that isn't there, a folder or a special file has nothing to back up.
    """
    _safe_init()
    entries: List[Dict[str, Any]] = []
    recorded = False
    p = CHECKPOINTS_DIR
    with _LOCK:
        try:
            for path in paths:
                p = Path(path).resolve()
                if p.is_file():
                    entries.append(_copy_entry(p, reason))
            recorded = not entries or _record(entries)
            if not recorded:
                raise OSError("the undo history couldn't be saved")
        except Exception as exc:
            logger.warning("[Checkpoints] Failed to back up before {}: {}", reason, exc)
            names = " and ".join(Path(path).name for path in paths)
            why = f"{p.name}: {exc.strerror or exc}" if isinstance(exc, OSError) else str(exc)
            raise BackupError(f"{names} couldn't be backed up first ({why}), so nothing was changed. Tell the user; a full "
                              "disk is the usual cause.") from exc
        finally:
            if not recorded:
                for entry in entries:
                    _remove_quietly(Path(entry["backup_path"]))


def _copy_entry(p: Path, reason: str) -> Dict[str, Any]:
    """Copy a file into the checkpoint folder; returns the index entry for it, not yet saved."""
    timestamp = int(time.time() * 1000)
    mode = stat.S_IMODE(p.stat().st_mode)
    # The exact bytes: the file may be an image, or text in another encoding or with other line endings
    backup_path = _copy_in(p, ".bak", timestamp)
    try:
        from agent.tools import get_tool_execution_context
        context = get_tool_execution_context()
    except Exception:
        context = {}
    return {
        "timestamp": timestamp,
        "original_path": str(p),
        "backup_path": str(backup_path),
        "mode": mode,
        "exact": True,  # a byte copy; older versions saved text and replaced what wasn't UTF-8
        "reason": reason,
        "filename": p.name,
        "thread_id": str(context.get("thread_id") or "legacy"),
        "project_root": str(context.get("project_root") or ""),
        "execution_id": str(context.get("execution_id") or ""),
    }


def _record(entries: List[Dict[str, Any]]) -> bool:
    """Add entries to the index in one write. The copies come first, so they are there even if the index can't be read."""
    try:
        index = _load_index()
    except ValueError:
        _set_damaged_index_aside()
        index = []
    except OSError as exc:
        logger.warning("Failed to read checkpoints index: {}", exc)
        return False
    if not _save_index([*index, *entries]):
        return False
    for entry in entries:
        logger.info("[Checkpoints] Created checkpoint for {} -> {}", entry["filename"], Path(entry["backup_path"]).name)
    return True


def undo_last_change(thread_id: str = "default", project_root: str = "") -> str:
    """Restore the last saved checkpoint and revert the file.

    Returns status description message.
    """
    _safe_init()
    with _LOCK:
        return _undo_last_change(thread_id, project_root)


def _undo_last_change(thread_id: str, project_root: str) -> str:
    try:
        index = _load_index()
    except (OSError, ValueError) as exc:
        return f"The undo history can't be read ({exc}). Nothing was undone."
    if not index:
        return "No checkpoints found. Nothing to undo."

    wanted_thread = str(thread_id or "default")
    wanted_root = str(project_root or "").strip()
    match_index = None
    for idx in range(len(index) - 1, -1, -1):
        candidate = index[idx]
        if str(candidate.get("thread_id") or "legacy") != wanted_thread:
            continue
        candidate_root = str(candidate.get("project_root") or "").strip()
        if wanted_root and candidate_root != wanted_root:
            continue
        match_index = idx
        break
    if match_index is None:
        return "No checkpoint exists for this thread and project scope. Nothing to undo."
    entry = index.pop(match_index)
    orig_path_str = entry.get("original_path")
    backup_path_str = entry.get("backup_path")

    if not orig_path_str or not backup_path_str:
        return "Invalid checkpoint entry. Undo failed."

    orig_p = Path(orig_path_str)
    backup_p = _own_backup(backup_path_str)
    if wanted_root:
        try:
            if os.path.commonpath([str(Path(wanted_root).resolve()), str(orig_p.resolve())]) != str(Path(wanted_root).resolve()):
                return "Checkpoint path is outside the current thread project scope. Undo blocked."
        except Exception:
            return "Checkpoint scope could not be verified. Undo blocked."

    if backup_p is None:
        # Clean up stale index and try again
        _save_index(index)
        return f"Backup file {Path(backup_path_str).name} not found. Re-run undo if older checkpoints exist."

    if orig_p.is_symlink():
        _save_index(index)
        return (f"{orig_p.name} is a link now, so it was left as it is. The backup of the file that was there is at "
                f"{backup_p}. Re-run undo if older checkpoints exist.")

    try:
        if entry.get("exact") is not True and "\ufffd".encode() in backup_p.read_bytes():
            # Take the entry out, so it doesn't stand in the way of older ones, but keep the backup
            _save_index(index)
            return (f"{orig_p.name} was left as it is. Its backup was made by an older version, which saved some files "
                    f"with characters missing, and this one looks damaged. The backup is still at {backup_p}. "
                    "Re-run undo if older checkpoints exist.")

        kept = _keep_present(orig_p, backup_p)
        _restore(backup_p, orig_p, entry.get("mode"))

        # Save updated index, then remove the backup file from disk: an entry never names a missing backup
        if _save_index(index):
            _remove_quietly(backup_p)

        logger.info("[Checkpoints] Undid change to {}", orig_p.name)
        return (f"Successfully reverted {orig_p.name} to last checkpoint."
                + (f" What it held just before is kept at {kept}." if kept else ""))
    except Exception as exc:
        logger.error("[Checkpoints] Reverting to checkpoint failed: {}", exc)
        return f"Failed to revert file: {exc}"
