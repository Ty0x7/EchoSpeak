"""Notifications for the owner's desktop: reminders that fired, routine results sent to "desktop".

A small in-process feed with increasing sequence numbers:
- the desktop shell (apps/desktop/src-tauri) *claims* new items and shows each as a Windows
  notification, so they arrive while the window is hidden in the tray;
- the web UI *reads* items after a sequence number to refresh the chat a reminder posted into,
  and, in a plain browser (no desktop shell), shows them with the Web Notifications API.

Items live in memory: the backend is running whenever a reminder can fire, and anything that
fired is also saved in its chat, so nothing is lost if a notification is.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from typing import Any, Callable

MAX_ITEMS = 100
# The desktop shell polls claim() every 5 s. If it did within this many seconds, it is open and shows the
# notification itself; if not, the backend shows it through the desktop's notification service.
APP_POLL_WINDOW = 20.0
# Failed OS notifications (no session bus, no daemon) are retried after RETRY_FIRST seconds, then doubling up to RETRY_MAX.
RETRY_FIRST = 15.0
RETRY_MAX = 240.0
# An item older than this isn't shown late (neither by the OS path nor replayed when the app opens).
MAX_AGE = 600.0

_lock = threading.Lock()
_items: list[dict[str, Any]] = []
_seq = 0
_last_claim = 0.0

def push(title: str, body: str, *, session_id: str = "", kind: str = "reminder", ref: str = "") -> dict[str, Any]:
    """Queue one notification. Returns it, with its sequence number."""
    global _seq
    with _lock:
        _seq += 1
        item = {"seq": _seq, "title": str(title or "EchoSpeak")[:120], "body": str(body or "")[:500],
                "session_id": str(session_id or ""), "kind": kind, "ref": str(ref or ""), "at": time.time(),
                "shown": False, "shown_by": ""}
        _items.append(item)
        del _items[:-MAX_ITEMS]
        return dict(item)


def claim() -> list[dict[str, Any]]:
    """Items the desktop hasn't shown yet, marked shown so each appears once."""
    global _last_claim
    with _lock:
        _last_claim = time.time()
        fresh = [item for item in _items if not item["shown"]]
        for item in fresh:
            item["shown"] = True
            item["shown_by"] = "app"
        return [dict(item) for item in fresh]


def notify_send(title: str, body: str) -> bool:
    """Show one notification through the desktop's notification service (notify-send). False if it can't."""
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        from agent import host_exec
        from agent.desktop_open import session_env

        env, _ = session_env()
        done = host_exec.run([exe, "-a", "EchoSpeak", "-i", "echospeak", "--", title, body], env=env,
                              capture_output=True, timeout=10)
        return done.returncode == 0
    except Exception:
        return False


def deliver_to_os(send: Callable[[str, str], bool] = notify_send, grace: float = 6.0) -> int:
    """Show unshown items through the OS when no desktop app is polling. Returns how many were shown.

    Skipped while the app polled within APP_POLL_WINDOW (it shows them, so nothing appears twice). Items
    younger than ``grace`` wait one more round, so an app that is just starting can still take them. Items
    older than MAX_AGE are marked shown without a notification: a reminder isn't useful ten minutes late.
    """
    now = time.time()
    with _lock:
        if now - _last_claim < APP_POLL_WINDOW:
            return 0
        due = []
        for item in _items:
            if item["shown"] or now - item["at"] < grace:
                continue
            if now - item["at"] > MAX_AGE:
                item["shown"] = True
                item["shown_by"] = "expired"
            elif now >= item.get("next_try", 0):
                due.append(item)
    shown = 0
    for item in due:
        with _lock:
            if item["shown"]:      # the app or a web page took it while an earlier one was being sent
                continue
            item["shown"] = True   # taken before sending, so nobody else shows it meanwhile
            item["shown_by"] = "os"
        try:
            ok = send(item["title"], item["body"])
        except Exception:
            ok = False
        with _lock:
            if ok:
                shown += 1
            else:                  # given back: the app or a page may take it, or this retries later
                item["shown"] = False
                item["shown_by"] = ""
                item["tries"] = item.get("tries", 0) + 1
                item["next_try"] = time.time() + min(RETRY_MAX, RETRY_FIRST * 2 ** (item["tries"] - 1))
    return shown


def web_claim(seqs: list[int]) -> list[int]:
    """A browser page that is allowed to show notifications takes ownership of the given items.

    Returns the sequence numbers it won, i.e. those nobody has shown yet; it shows exactly those. A page without
    permission never calls this, so the OS shows the item instead.
    """
    wanted = {int(s) for s in seqs or []}
    won = []
    with _lock:
        for item in _items:
            if item["seq"] in wanted and not item["shown"]:
                item["shown"] = True
                item["shown_by"] = "web"
                won.append(item["seq"])
    return won


def run_os_delivery(stop: threading.Event, interval: float = 5.0) -> None:
    """Background loop for the backend's lifespan (Linux only)."""
    while not stop.wait(interval):
        try:
            deliver_to_os()
        except Exception:
            pass


def since(seq: int) -> dict[str, Any]:
    """Items after ``seq`` (read-only, for the web UI), and the latest sequence number."""
    with _lock:
        return {"items": [dict(item) for item in _items if item["seq"] > int(seq or 0)], "latest": _seq}


def reset() -> None:
    """Tests."""
    global _seq, _last_claim
    with _lock:
        _items.clear()
        _seq = 0
        _last_claim = 0.0
