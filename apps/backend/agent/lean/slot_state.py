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

The identity a file is checked against: the server's arguments (minus the ones that don't change what a state means),
and the path, size and modification time of the server program, the libraries beside it, every file named in the
arguments except the server's own output files (``--log-file``, ``--lookup-cache-dynamic``: they change while it
runs), and every part of a split model. A state is never saved or restored when any of those can't be read.
Environment variables of the server's service (such as ``LLAMA_ATTN_ROT_DISABLE`` for Bonsai) are not visible here and
not covered.

Only loopback llama.cpp routers that report ``--slot-save-path`` in ``GET /models``, serving one slot (``--parallel 1``
in the arguments; newer llama.cpp starts several slots when it is missing), or a caller that pins its conversation to
slot 0; nothing else is touched. A restore first hands the GPU to this server (agent/lean/gpu_handoff.py), as the model
call itself would: restoring wakes the model. Every
step is best effort: a failure leaves the conversation to be re-read, as without this module. Callers hold the local
inference gate (agent/admission.py), so no other call runs between a restore and the request it serves.
``LOCAL_SLOT_STATE=0`` turns it off.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.error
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
# Files the server writes while it runs: their size and time change on every call, which would make every state look
# foreign (review of 0bc7960).
_OUTPUT_FILE_ARGS = {"--log-file", "--lookup-cache-dynamic", "-lcd"}
_lock = threading.Lock()
_last_user: dict[str, str] = {}  # server|model -> the conversation slot 0 holds, as far as this process knows
_last_call: dict[str, str] = {}  # server|model -> the conversation whose model call went to it last
_ORPHAN = re.compile(r"^echospeak-[0-9a-f]{24}\.bin$")
_CLEAN_EVERY = 600.0  # seconds between clean-ups that no save triggered
_last_clean = 0.0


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
    """The flag's value; the last one wins, as in llama.cpp's own argument parser."""
    found = ""
    for index, value in enumerate(args[:-1]):
        if value == flag:
            found = str(args[index + 1])
    return found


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
    files = _identity_files(args)
    if files is None:
        return {}  # something the state depends on can't be read: never save or restore against it
    identity = hashlib.sha256(json.dumps({"args": kept, "files": files}).encode()).hexdigest()
    slots = _arg(args, "--parallel") or _arg(args, "-np")
    # Missing or unreadable: unknown, so not one slot (newer llama.cpp starts several when it isn't given).
    return {"status": str(status.get("value") or ""), "folder": folder, "identity": identity,
            "slots": int(slots) if slots.isdigit() else 0}


def _stat(path: Path) -> list[Any]:
    found = path.stat()
    return [str(path), found.st_size, found.st_mtime_ns]


def _identity_files(args: list[str]) -> list[list[Any]] | None:
    """(path, size, mtime) of everything a saved state depends on besides the arguments, or None when any of it
    can't be read. A llama.cpp upgrade keeps the same arguments, and a state saved by the old build would be read
    by the new one without an error when the cache shape matches (review of 627fc53, finding 2)."""
    model = _arg(args, "--model") or _arg(args, "-m")
    if not model:
        return None
    try:
        rows: list[list[Any]] = []
        program = Path(args[0]) if args and os.path.isabs(args[0]) else Path(shutil.which(args[0]) or "") if args else Path()
        if str(program) not in {"", "."}:
            program = program.resolve()
            rows.append(_stat(program))
            rows += [_stat(lib) for lib in sorted(program.parent.glob("lib*.so*"))]
        else:
            rows.append([args[0] if args else "", None, None])  # a bare name not on PATH: known by its name only
        model_path = Path(model)
        parts = re.match(r"^(.*-)(\d{5})-of-(\d{5})\.gguf$", model_path.name)
        if parts:
            total = int(parts.group(3))
            rows += [_stat(model_path.with_name(f"{parts.group(1)}{i:05d}-of-{total:05d}.gguf")) for i in range(1, total + 1)]
        else:
            rows.append(_stat(model_path))
        for index, value in enumerate(args[1:], start=1):
            if args[index - 1] in _OUTPUT_FILE_ARGS:
                continue
            if os.path.isabs(value) and value != model and os.path.isfile(value):
                rows.append(_stat(Path(value)))
        return rows
    except OSError:
        return None


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _name(conversation: str) -> str:
    return PREFIX + _hash(conversation)


def _record_path(conversation: str) -> Path:
    return _records_dir() / f"{_name(conversation)}.json"


def _bin_of(record_path: Path, folder: str) -> Path | None:
    """The state file a record stands for: its name comes from the record's own file name, never from its contents."""
    if not folder or not _ORPHAN.match(record_path.stem + ".bin"):
        return None
    return Path(folder) / f"{record_path.stem}.bin"


def worth_saving(endpoint: Any, conversation: str, tokens: int) -> bool:
    """Cheap checks before a caller takes the inference gate to save (review finding 4)."""
    return bool(conversation) and tokens >= MIN_TOKENS and _applies(endpoint)


def _slot_tokens(endpoint: Any) -> int | None:
    """How many prompt tokens slot 0 holds now, when the server says (GET /slots); None when it doesn't."""
    try:
        url = f"{_root(endpoint)}/slots?model={urllib.parse.quote(_model(endpoint))}"
        with urllib.request.urlopen(url, timeout=2) as reply:
            rows = json.load(reply)
        row = next((r for r in rows if isinstance(r, dict) and int(r.get("id", -1)) == 0), None)
        value = (row or {}).get("n_prompt_tokens")
        return int(value) if isinstance(value, (int, float)) else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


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
    target = _bin_of(record, folder)
    if target is not None:
        target.unlink(missing_ok=True)
    record.unlink(missing_ok=True)


def after_turn(endpoint: Any, conversation: str, tokens: int, pinned: bool = False) -> dict[str, Any]:
    """Save the slot this conversation's turn just used. Returns the record written, or {}.

    ``pinned``: the caller sends this conversation to slot 0 (id_slot), so a server with more slots is fine."""
    if not worth_saving(endpoint, conversation, tokens):
        return {}
    key = f"{_root(endpoint)}|{_model(endpoint)}"
    with _lock:
        if _last_call.get(key) not in (None, conversation):
            # Another conversation's call ran since this one's last call: slot 0 holds its tokens, not ours
            # (review of 627fc53, finding 1: a deleted conversation's text could stay on disk under another name).
            return {}
    state = server_state(endpoint)
    if not state or state["status"] != "loaded" or (state["slots"] != 1 and not pinned):
        return {}
    held = _slot_tokens(endpoint)
    if held is not None and held < tokens // 2:
        return {}  # the slot holds a much shorter prompt than this turn's: some other call used it
    name = _name(conversation)
    target = Path(state["folder"]) / f"{name}.bin"
    try:
        began = time.monotonic()
        saved = _post(endpoint, "save", f"{name}.bin", timeout=120)
    except (OSError, ValueError) as exc:
        logger.debug("Saving the slot failed: %s", exc)
        # A failed or timed-out save may have left a partial file, or half overwritten this conversation's last good
        # one: remove both, so nothing outside the limits stays behind (review of 0bc7960).
        _forget(conversation, state["folder"])
        return {}
    try:
        target.chmod(0o600)  # a conversation's state: readable by its owner only
    except OSError:
        pass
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
        target.unlink(missing_ok=True)  # a state without a record would never be cleaned up (finding 5)
        return {}
    with _lock:
        _last_user[key] = conversation  # what slot 0 holds now: the state just saved from it
    clean_up(folders=[state["folder"]])
    return record


def before_call(endpoint: Any, conversation: str, pinned: bool = False) -> dict[str, Any]:
    """Restore this conversation's saved state when the server no longer holds it. Returns what was done."""
    if not _applies(endpoint):
        return {}
    key = f"{_root(endpoint)}|{_model(endpoint)}"
    with _lock:
        previous = _last_user.get(key)
        # A call without a conversation (a swarm worker) still uses slot 0: mark it, so no conversation saves the
        # worker's tokens as its own and the next one's state is restored (review of 0bc7960).
        _last_user[key] = _last_call[key] = conversation
    _clean_up_now_and_then(endpoint)
    if not conversation:
        return {}
    record_path = _record_path(conversation)
    if not record_path.exists():
        return {}
    state = server_state(endpoint)
    if not state or (state["slots"] != 1 and not pinned):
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
        # Restoring wakes the model: free the GPU first, as the model call would (review of 0bc7960, finding 1). A
        # server woken while another runtime holds the card fails to load, or loads partly on the CPU.
        from agent.lean import gpu_handoff
        gpu_handoff.before_call(endpoint)
    except Exception:
        logger.debug("GPU handoff before a restore failed", exc_info=True)
    try:
        began = time.monotonic()
        restored = _post(endpoint, "restore", f"{_name(conversation)}.bin", timeout=600)
    except urllib.error.HTTPError as exc:
        logger.debug("Restoring the slot failed: %s", exc)
        if exc.code == 400:
            # llama.cpp's answer to a file it can't use ("invalid slot save file"): not tried again.
            _forget(conversation, state["folder"])
            return {"restored": False, "reason": f"the server refused the file: {str(exc)[:120]}; removed"}
        return {"restored": False, "reason": f"the server failed: {str(exc)[:120]}; kept"}
    except (OSError, ValueError) as exc:
        # A timeout, a reset connection, a server still loading: the file may be fine. Kept for next time.
        logger.debug("Restoring the slot failed: %s", exc)
        return {"restored": False, "reason": f"the restore did not complete: {str(exc)[:120]}; kept"}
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
        if record.get("session") == wanted:
            target = _bin_of(path, str(record.get("folder") or ""))
            if target is not None:
                target.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def _clean_up_now_and_then(endpoint: Any = None) -> None:
    """Clean-up also when nothing is saved for a while (review finding 5): at most every _CLEAN_EVERY seconds, in the
    folders the records name and this server's own folder (which no record may name any more)."""
    global _last_clean
    now = time.time()
    with _lock:
        if now - _last_clean < _CLEAN_EVERY:
            return
        _last_clean = now
    try:
        folder = server_state(endpoint).get("folder") if endpoint is not None else None
        clean_up(now, folders=[folder] if folder else None)
    except OSError:
        logger.debug("Slot clean-up failed", exc_info=True)


def clean_up(now: float | None = None, folders: list[str] | None = None) -> list[str]:
    """Keep the newest files within the count, size and age limits. Returns the conversations removed.

    Also removes state files this module named that have no record (a record that could not be written, or
    another data folder's) once they are older than the age limit, in the folders the records name and ``folders``."""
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
    removed, total, kept_names = [], 0, set()
    known = {str(record.get("folder") or "") for record, _ in rows} | set(folders or [])
    for index, (record, path) in enumerate(rows):
        total += int(record.get("bytes") or 0)
        # The newest is kept whatever its size: a conversation longer than the cap is the one that gains most.
        if index >= keep_files or (index and total > keep_bytes) or now - float(record.get("saved_at") or 0) > max_age:
            target = _bin_of(path, str(record.get("folder") or ""))
            if target is not None:
                target.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            removed.append(path.stem)
        else:
            kept_names.add(path.stem + ".bin")
    for folder in filter(None, known):
        try:
            for state in Path(folder).iterdir():
                if (_ORPHAN.match(state.name) and state.name not in kept_names
                        and not _records_dir().joinpath(state.stem + ".json").exists()
                        and now - state.stat().st_mtime > max_age):
                    state.unlink(missing_ok=True)
                    removed.append(state.stem)
        except OSError:
            continue
    return removed


def reset() -> None:
    global _last_clean
    with _lock:
        _last_user.clear()
        _last_call.clear()
        _last_clean = 0.0
