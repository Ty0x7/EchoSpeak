"""Stop everything (OWASP ASI10, rogue agents): one switch that halts every agent.

`stop_everything()` cancels every running turn, whatever started it, cancels the
approvals and questions still waiting for an answer, and pauses background work
(routines, heartbeat, Discord, Telegram and other channels, inbound A2A) until the
owner presses Resume. The pause is saved to disk, so restarting the app doesn't
quietly bring back a routine that was misbehaving. The owner's own chats in the
app keep working while paused.
"""

from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

CLOSED_REASON = "EchoSpeak closed before this was finished"
# A turn found unfinished at the next start, in the words of the replay log and the terminal (query_journal.py).
RESTARTED_REASON = "EchoSpeak restarted during this run"
PAUSED_REPLY = "All agents are paused right now: the owner pressed Stop everything. Nothing was run."

_lock = threading.Lock()
_running: set[threading.Event] = set()
_state: dict[str, Any] | None = None
_last_activity = time.time()
_closing = threading.Event()  # EchoSpeak itself is shutting down


def _path() -> Path:
    from config import DATA_DIR

    return Path(DATA_DIR) / "paused.json"


def _load() -> dict[str, Any]:
    global _state
    if _state is None:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
            _state = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _state = {}
    return _state


def _save(state: dict[str, Any]) -> None:
    global _state
    _state = state
    path = _path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    atomic_replace(tmp, path)


def paused() -> bool:
    with _lock:
        return bool(_load().get("paused"))


def status() -> dict[str, Any]:
    with _lock:
        state = dict(_load())
        running = len(_running)
    return {"paused": bool(state.get("paused")), "since": state.get("since", 0), "reason": state.get("reason", ""),
            "running": running}


@contextmanager
def tracking(cancel: threading.Event) -> Iterator[None]:
    """Register a running turn so Stop everything can cancel it."""
    global _last_activity
    with _lock:
        _running.add(cancel)
        _last_activity = time.time()
    try:
        yield
    finally:
        with _lock:
            _running.discard(cancel)
            _last_activity = time.time()


def idle_seconds() -> float:
    """How long no agent has been running (0 while one is). Background upkeep waits for quiet."""
    with _lock:
        return 0.0 if _running else max(0.0, time.time() - _last_activity)


def stop_everything(reason: str = "", include_servers: bool = False) -> dict[str, Any]:
    """Cancel every running turn and pause the queues. Their own background work stops too; servers keep
    running and are listed unless ``include_servers`` (the owner's explicit choice) stops them as well."""
    from agent.lean.approvals import get_approval_broker

    with _lock:
        _save({"paused": True, "since": time.time(), "reason": str(reason or "")[:200]})
        events = list(_running)
    for event in events:
        event.set()
    from agent.code_sessions import stop_all as stop_code_runtimes
    stop_code_runtimes(reason or "Stop everything")
    cancelled_requests = 0
    try:
        from api.deps import _ACTIVE_QUERY_CANCEL_LOCK, _ACTIVE_QUERY_CANCELLATIONS

        with _ACTIVE_QUERY_CANCEL_LOCK:
            active = list(_ACTIVE_QUERY_CANCELLATIONS.values())
        from agent.state import get_state_store

        for owner, event, _execution in active:
            get_state_store().set_queue_paused(owner, True)  # queued follow-ups wait for the owner
            if not event.is_set():
                event.set()
                cancelled_requests += 1
    except Exception:
        pass
    waiting = get_approval_broker().cancel_all()
    processes: dict[str, Any] = {"stopped": [], "servers_running": []}
    try:
        from agent.lean.terminal import stop_cancelled_processes, stop_servers

        processes = stop_cancelled_processes()
        if include_servers:
            processes["stopped"] += stop_servers()
            processes["servers_running"] = []
    except Exception:
        pass
    return {"paused": True, "stopped": len(events) + cancelled_requests, "approvals_cancelled": waiting,
            "processes_stopped": processes["stopped"], "servers_running": processes["servers_running"]}


def closing() -> bool:
    """EchoSpeak is shutting down, so a turn that ends now was not stopped by the owner."""
    return _closing.is_set()


def stopped_reason() -> str:
    return CLOSED_REASON if closing() else "you stopped it"


def did_not_run(users_words: str, closed: str = "EchoSpeak closed before this tool ran.") -> str:
    """What the record says about a tool a stop kept from running: the user's doing, or EchoSpeak closing."""
    return closed if closing() else users_words


def close_turns(seconds: float) -> bool:
    """EchoSpeak is closing: stop every running turn the way Stop does and give them ``seconds`` to save what they
    have. True once none is left. Unlike Stop everything, nothing stays paused after the restart."""
    from agent.state import get_state_store
    from api import deps

    _closing.set()
    deadline = time.monotonic() + seconds
    while True:
        with deps._ACTIVE_QUERY_CANCEL_LOCK:
            chats = list(deps._ACTIVE_QUERY_CANCELLATIONS.values())
            workers = len(deps._QUERY_WORKERS)
        with _lock:
            events = list(_running)  # after the chats: a chat that just left them may still be saving its follow-ups
        for owner, event, _execution in chats:
            if not event.is_set():
                try:
                    get_state_store().set_queue_paused(owner, True)  # queued follow-ups wait for the owner
                except Exception:
                    pass
                event.set()
        for event in events:
            event.set()
        if not events and not chats and not workers:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def resume() -> dict[str, Any]:
    with _lock:
        _save({"paused": False, "since": time.time(), "reason": ""})
    return status()
