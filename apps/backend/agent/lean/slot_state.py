"""Keep a conversation's place on a local model server across the server's idle sleep.

A llama.cpp router started with ``sleep-idle-seconds`` frees the model after that much idle time, and the next
message then re-reads the whole conversation: 52 to 56 s for 7,400 tokens on Qwen4 on the owner's machine (session
1b). A server started with ``slot-save-path`` can write a slot's state to a file and read it back: the attention
cache, the recurrent layers' state and the context checkpoints (session s12 measured a restored Qwen4 conversation
answering token for token as the never-slept one did).

- When a turn ends (``after_turn``): the slot is saved as ``echospeak-<conversation>.bin`` in the server's own slot
  folder, beside a record of which model file and settings it belongs to.
- Before a model call (``before_call``): when this conversation has a saved state, the router reports the model
  asleep or unloaded (or another conversation used it since), and the record matches the model and settings the
  server runs now, the state is restored first. A mismatch removes the file instead.
- Clean-up: at most ``LOCAL_SLOT_FILES`` files and ``LOCAL_SLOT_GB`` gigabytes, newest first (the newest is kept
  whatever its size), none older than ``LOCAL_SLOT_DAYS``; only files this module named, only in the folder the
  server reports.

Saving resets the server's idle timer, which is why it happens when a turn ends (the turn has just reset it) and not
shortly before the sleep (that would keep the model loaded for a second idle period).

Only loopback llama.cpp routers that report ``--slot-save-path`` in ``GET /models``; nothing else is touched. Every
step is best effort: a failure leaves the conversation to be re-read, as without this module. Callers hold the local
inference gate (agent/admission.py), so no other call runs between a restore and the request it serves.
``LOCAL_SLOT_STATE=0`` turns it off.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PREFIX = "echospeak-"
# Below this the server re-reads the conversation in a few seconds anyway, and the file (about 200 MB of fixed state
# for Qwen4 before the first token) costs more than it saves.
MIN_TOKENS = 2048
# Settings that do not change what a saved state means.
_IGNORED_ARGS = {"--port", "--host", "--sleep-idle-seconds", "--slot-save-path", "--log-colors", "--alias",
                 "--threads", "--log-prompts-dir"}
_lock = threading.Lock()
_last_user: dict[str, str] = {}  # server|model -> the conversation whose call it served last


def enabled() -> bool:
    return os.environ.get("LOCAL_SLOT_STATE", "1").strip().lower() not in {"0", "false", "off", "no"}


def _limit(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _records_dir() -> Path:
    from config import DATA_DIR
    return Path(DATA_DIR) / "lean" / "slot_state"


def _loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")


def _root(endpoint: Any) -> str:
    return str(getattr(endpoint, "base_url", "") or "").rstrip("/").removesuffix("/v1").rstrip("/")


def _model(endpoint: Any) -> str:
    return str(getattr(endpoint, "wire_model", "") or getattr(endpoint, "model", "") or "")


def _applies(endpoint: Any) -> bool:
    return (enabled() and bool(getattr(endpoint, "local", False)) and _loopback(_root(endpoint))
            and str(getattr(endpoint, "provider", "") or "") in {"localai", "vllm", "lmstudio"})


def _arg(args: list[str], flag: str) -> str:
    for index, value in enumerate(args[:-1]):
        if value == flag:
            return str(args[index + 1])
    return ""


def server_state(endpoint: Any, timeout: float = 1.0) -> dict[str, Any]:
    """What the router says about this model: its status, slot folder and identity. Empty when it isn't a router
    with a slot folder. Reading ``/models`` does not wake the model or reset its idle timer."""
    root, model = _root(endpoint), _model(endpoint)
    try:
        with urllib.request.urlopen(root + "/models", timeout=timeout) as reply:
            rows = json.load(reply).get("data") or []
    except (OSError, ValueError, AttributeError):
        return {}
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == model), None)
    status = (row or {}).get("status")
    if not isinstance(status, dict) or not isinstance(status.get("args"), list):
        return {}
    args = [str(a) for a in status["args"]]
    folder = _arg(args, "--slot-save-path")
    if not folder:
        return {}
    kept, skip = [], False
    for value in args:
        if skip:
            skip = False
            continue
        if value in _IGNORED_ARGS:
            skip = True
            continue
        kept.append(value)
    model_file = Path(_arg(args, "--model") or _arg(args, "-m"))
    try:
        stat = model_file.stat()
        file_id = [str(model_file), stat.st_size, stat.st_mtime_ns]
    except OSError:
        file_id = [str(model_file), None, None]
    identity = hashlib.sha256(json.dumps({"args": kept, "model_file": file_id}).encode()).hexdigest()
    return {"status": str(status.get("value") or ""), "folder": folder, "identity": identity}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _name(conversation: str) -> str:
    return PREFIX + _hash(conversation)


def _record_path(conversation: str) -> Path:
    return _records_dir() / f"{_name(conversation)}.json"


def _post(endpoint: Any, action: str, filename: str, timeout: float) -> dict[str, Any]:
    # A router needs the model's name in the body to route the request (s12: "model name is missing" otherwise).
    request = urllib.request.Request(f"{_root(endpoint)}/slots/0?action={action}", method="POST",
                                     data=json.dumps({"filename": filename, "model": _model(endpoint)}).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def _forget(conversation: str, folder: str = "") -> None:
    record = _record_path(conversation)
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        folder = folder or str(data.get("folder") or "")
    except (OSError, ValueError):
        pass
    if folder:
        (Path(folder) / f"{_name(conversation)}.bin").unlink(missing_ok=True)
    record.unlink(missing_ok=True)


def after_turn(endpoint: Any, conversation: str, tokens: int) -> dict[str, Any]:
    """Save the slot this conversation's turn just used. Returns the record written, or {}."""
    if not conversation or tokens < MIN_TOKENS or not _applies(endpoint):
        return {}
    state = server_state(endpoint)
    if not state or state["status"] != "loaded":
        return {}
    name = _name(conversation)
    try:
        began = time.monotonic()
        saved = _post(endpoint, "save", f"{name}.bin", timeout=120)
    except (OSError, ValueError) as exc:
        logger.debug("Saving the slot failed: %s", exc)
        return {}
    # "conversation" may be "<session>|<agent>" (agent/lean/loop.py): the session's own hash lets a deleted
    # conversation take all its saved states with it (forget_session).
    record = {"conversation": name, "session": _hash(conversation.split("|", 1)[0]), "server": _root(endpoint), "model": _model(endpoint), "folder": state["folder"],
              "identity": state["identity"], "tokens": int(saved.get("n_saved") or 0),
              "bytes": int(saved.get("n_written") or 0), "saved_at": time.time(),
              "save_seconds": round(time.monotonic() - began, 3)}
    try:
        path = _record_path(conversation)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        return {}
    with _lock:
        _last_user[f"{record['server']}|{record['model']}"] = conversation
    clean_up()
    return record


def before_call(endpoint: Any, conversation: str) -> dict[str, Any]:
    """Restore this conversation's saved state when the server no longer holds it. Returns what was done."""
    if not conversation or not _applies(endpoint):
        return {}
    key = f"{_root(endpoint)}|{_model(endpoint)}"
    with _lock:
        previous = _last_user.get(key)
        _last_user[key] = conversation
    record_path = _record_path(conversation)
    if not record_path.exists():
        return {}
    state = server_state(endpoint)
    if not state:
        return {}
    if state["status"] == "loaded" and previous == conversation:
        return {"restored": False, "reason": "the server still holds this conversation"}
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if record.get("identity") != state["identity"] or record.get("folder") != state["folder"]:
        _forget(conversation, str(record.get("folder") or ""))
        return {"restored": False, "reason": "saved for another model or other settings: removed"}
    try:
        began = time.monotonic()
        restored = _post(endpoint, "restore", f"{_name(conversation)}.bin", timeout=600)
    except (OSError, ValueError) as exc:
        logger.debug("Restoring the slot failed: %s", exc)
        return {"restored": False, "reason": f"the server refused: {str(exc)[:120]}"}
    return {"restored": True, "tokens": int(restored.get("n_restored") or 0),
            "seconds": round(time.monotonic() - began, 2), "server_status": state["status"]}


def forget_session(session_id: str) -> int:
    """Remove every saved state of a deleted conversation. Returns how many."""
    if not session_id:
        return 0
    wanted, removed = _hash(session_id), 0
    for path in _records_dir().glob(f"{PREFIX}*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name, folder = str(record.get("conversation") or ""), str(record.get("folder") or "")
        if record.get("session") == wanted and name.startswith(PREFIX):
            if folder:
                (Path(folder) / f"{name}.bin").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def clean_up(now: float | None = None) -> list[str]:
    """Keep the newest files within the count, size and age limits. Returns the conversations removed."""
    now = time.time() if now is None else now
    keep_files = int(_limit("LOCAL_SLOT_FILES", 6))
    keep_bytes = _limit("LOCAL_SLOT_GB", 4.0) * 1e9
    max_age = _limit("LOCAL_SLOT_DAYS", 7.0) * 86400
    rows = []
    for path in _records_dir().glob(f"{PREFIX}*.json"):
        try:
            rows.append((json.loads(path.read_text(encoding="utf-8")), path))
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
    rows.sort(key=lambda row: float(row[0].get("saved_at") or 0), reverse=True)
    removed, total = [], 0
    for index, (record, path) in enumerate(rows):
        total += int(record.get("bytes") or 0)
        # The newest is kept whatever its size: a conversation longer than the cap is the one that gains most.
        if index >= keep_files or (index and total > keep_bytes) or now - float(record.get("saved_at") or 0) > max_age:
            folder = str(record.get("folder") or "")
            name = str(record.get("conversation") or "")
            if folder and name.startswith(PREFIX):
                (Path(folder) / f"{name}.bin").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            removed.append(name)
    return removed


def reset() -> None:
    with _lock:
        _last_user.clear()
