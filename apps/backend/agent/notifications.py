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
import subprocess
import threading
import time
from typing import Any, Callable

MAX_ITEMS = 100
# The desktop shell polls claim() every 5 s. If it did within this many seconds, it is open and shows the
# notification itself; if not, the backend shows it through the desktop's notification service.
APP_POLL_WINDOW = 20.0
# A web page in a browser polls since() every 20 s and shows items with the Web Notifications API itself.
WEB_POLL_WINDOW = 45.0
# An item older than this isn't shown late (neither by the OS path nor replayed when the app opens).
MAX_AGE = 600.0

_lock = threading.Lock()
_items: list[dict[str, Any]] = []
_seq = 0
_last_claim = 0.0
_last_read = 0.0

def push(title: str, body: str, *, session_id: str = "", kind: str = "reminder", ref: str = "") -> dict[str, Any]:
    """Queue one notification. Returns it, with its sequence number."""
    global _seq
    with _lock:
        _seq += 1
        item = {"seq": _seq, "title": str(title or "EchoSpeak")[:120], "body": str(body or "")[:500],
                "session_id": str(session_id or ""), "kind": kind, "ref": str(ref or ""), "at": time.time(),
                "shown": False}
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
        return [dict(item) for item in fresh]


def notify_send(title: str, body: str) -> bool:
    """Show one notification through the desktop's notification service (notify-send). False if it can't."""
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        from agent.desktop_open import session_env

        env, _ = session_env()
        done = subprocess.run([exe, "-a", "EchoSpeak", "-i", "echospeak", "--", title, body], env=env,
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
        if now - _last_claim < APP_POLL_WINDOW or now - _last_read < WEB_POLL_WINDOW:
            return 0
        due = [item for item in _items if not item["shown"] and now - item["at"] >= grace]
        for item in due:
            if now - item["at"] > MAX_AGE:
                item["shown"] = True
        due = [item for item in due if not item["shown"]]
    shown = 0
    for item in due:
        if send(item["title"], item["body"]):
            with _lock:
                if item["shown"]:      # the app claimed it meanwhile; it was shown twice at worst, once here
                    continue
                item["shown"] = True
            shown += 1
    return shown


def run_os_delivery(stop: threading.Event, interval: float = 5.0) -> None:
    """Background loop for the backend's lifespan (Linux only)."""
    while not stop.wait(interval):
        try:
            deliver_to_os()
        except Exception:
            pass


def since(seq: int) -> dict[str, Any]:
    """Items after ``seq`` (read-only, for the web UI), and the latest sequence number."""
    global _last_read
    with _lock:
        _last_read = time.time()
        return {"items": [dict(item) for item in _items if item["seq"] > int(seq or 0)], "latest": _seq}


def reset() -> None:
    """Tests."""
    global _seq, _last_claim, _last_read
    with _lock:
        _items.clear()
        _seq = 0
        _last_claim = 0.0
        _last_read = 0.0
