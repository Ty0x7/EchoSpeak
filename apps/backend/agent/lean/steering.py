"""Steering: instructions the user adds while an agent is working on their request.

A queued follow-up (StateStore.queued_turns) waits for the current turn to end
and then runs as its own turn. A steer joins the turn that is running: the loop
reads this inbox at its next safe checkpoint (before the next model call, or
when the agent was about to give its final answer) and adds the text to the
conversation as the user's words, so the work done so far, tool results and
approvals are kept. Nothing is injected in the middle of a tool call.

The inbox lives in memory, per chat. Whatever is left when the turn ends (the
agent finished first, or the user pressed Stop) moves to the durable queue, so a
steer is never silently lost. While the user's message waits for another run in
the chat (a routine, a check-in), a steer is held for that message: it reads it
when it starts, and the other run never sees it. One that arrives when the turn
is just over is held too, and queued when its request closes. Like a queued message it is the owner's input;
it is never treated as outside content.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

_LOCK = threading.Lock()
_INBOX: dict[str, list[dict[str, Any]]] = {}
_RUNNING: dict[str, str] = {}                               # the request whose turn runs in a chat
_HELD: dict[tuple[str, str], list[dict[str, Any]]] = {}     # (chat, request): steers for a message whose turn does not run
MAX_PENDING = 20


def add(session_id: str, text: str, client_id: str = "", request_id: str = "") -> dict[str, Any]:
    """``request_id`` is the user's request this is for; it is held for it unless its turn runs."""
    body = str(text or "").strip()
    if not body:
        raise ValueError("Steering needs a message.")
    item = {"id": str(client_id or f"steer_{uuid.uuid4().hex[:10]}")[:128], "text": body[:8000], "at": time.time()}
    session = str(session_id or "default")
    with _LOCK:
        waits = request_id and _RUNNING.get(session) != request_id   # not started yet, or already over
        pending = _HELD.setdefault((session, request_id), []) if waits else _INBOX.setdefault(session, [])
        if any(row["id"] == item["id"] for row in pending):
            return next(row for row in pending if row["id"] == item["id"])
        if len(pending) >= MAX_PENDING:
            raise ValueError("Too many pending instructions; wait for the agent to read them.")
        pending.append(item)
    return item


def take(session_id: str) -> list[dict[str, Any]]:
    """Everything waiting for this chat, oldest first, removed from the inbox."""
    with _LOCK:
        return _INBOX.pop(str(session_id or "default"), [])


def pending(session_id: str, request_id: str = "") -> list[dict[str, Any]]:
    session = str(session_id or "default")
    with _LOCK:
        return [dict(row) for row in _INBOX.get(session, []) + _HELD.get((session, request_id), [])]


def running(session_id: str) -> str:
    """The request whose turn runs in this chat; "" when none does."""
    with _LOCK:
        return _RUNNING.get(str(session_id or "default"), "")


def turn_starts(session_id: str, request_id: str) -> str:
    """This request has the chat now, and reads what was held for it. Returns the request that had it (a run inside
    a run), for turn_ends."""
    session = str(session_id or "default")
    with _LOCK:
        before = _RUNNING.get(session, "")
        _RUNNING[session] = request_id
        if held := _HELD.pop((session, request_id), []):
            _INBOX.setdefault(session, []).extend(held)
        return before


def turn_ends(session_id: str, before: str = "") -> None:
    session = str(session_id or "default")
    with _LOCK:
        if before:
            _RUNNING[session] = before
        else:
            _RUNNING.pop(session, None)


def forget(session_id: str) -> None:
    """The chat was deleted."""
    session = str(session_id or "default")
    with _LOCK:
        _INBOX.pop(session, None)
        for key in [key for key in _HELD if key[0] == session]:
            del _HELD[key]


def to_queue(session_id: str) -> list[dict[str, Any]]:
    """Move unread steers to the durable follow-up queue when the turn ends."""
    return _enqueue(session_id, take(session_id))


def request_over(session_id: str, request_id: str) -> list[dict[str, Any]]:
    """The request is closed: what is still held for it is queued (it was stopped or failed while it waited, or
    the text came when its turn was over)."""
    with _LOCK:
        held = _HELD.pop((str(session_id or "default"), request_id), [])
    return _enqueue(session_id, held)


def _enqueue(session_id: str, left: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not left:
        return []
    from agent.state import get_state_store

    store = get_state_store()
    for row in left:
        store.enqueue_turn(session_id, message=row["text"], client_request_id=row["id"])
    return left


def as_user_text(rows: list[dict[str, Any]]) -> str:
    lines = "\n".join(f"- {row['text']}" for row in rows) if len(rows) > 1 else rows[0]["text"]
    return ("[The user added this while you were working. Take it into account from now on, keep the work you "
            "have already done, and say briefly how you're adjusting]:\n" + lines)
