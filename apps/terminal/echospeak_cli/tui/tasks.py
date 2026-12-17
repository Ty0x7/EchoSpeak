"""The "Tasks" checklist view (design spec section 3.9): pure functions from a `task_list` snapshot to text.

The desktop app words everything the same way (apps/web/src/lean/tasks.ts); both are held to one fixture,
apps/web/src/lean/tasks.fixtures.json (tests/test_tasks_view.py here, tasksView.test.ts there). Change the words in
all three or neither. No I/O, no clock reads, no ANSI: the caller styles and aligns.

A snapshot is the backend's whole list every time (agent/lean/task_list.py snapshot): list_id, revision, state
(active | finished | stopped), current, done, total, items [{n, text, status, ...}], reason.
"""
from __future__ import annotations

from typing import Any, Optional

from ..render import one_line, sanitize

TITLE = "Tasks"
SLOTS = 5                    # rows in the window, "+N more" included (the same in the app)
NEEDS_OK = "needs your OK"
SAY_CONTINUE = "say continue"
NOT_VERIFIED = "not verified"   # a done step nothing checked (the harness's check step closed with no passing check)

OPEN = ("pending", "in_progress")


def accept(old: Optional[dict], new: Any) -> Optional[dict]:
    """The snapshot to keep: the newer revision of the same list; a different list replaces; garbage is ignored."""
    if not isinstance(new, dict) or not isinstance(new.get("items"), list):
        return old
    if old is None or old.get("list_id") != new.get("list_id"):
        return new
    try:
        return new if int(new.get("revision") or 0) >= int(old.get("revision") or 0) else old
    except (TypeError, ValueError):
        return old


def _items(snap: dict) -> list[dict]:
    return [i for i in snap.get("items") or [] if isinstance(i, dict)]


def _text(item: dict) -> str:
    return one_line(sanitize(item.get("text")), 80)


def counts(snap: dict) -> tuple[int, int]:
    """(done, total): the backend's numbers, else counted from the items (dropped steps are not counted)."""
    items = _items(snap)
    try:
        return int(snap["done"]), int(snap["total"])
    except (KeyError, TypeError, ValueError):
        live = [i for i in items if i.get("status") != "dropped"]
        return sum(1 for i in live if i.get("status") == "done"), len(live)


def current(snap: dict) -> Optional[dict]:
    return next((i for i in _items(snap) if i.get("status") == "in_progress"), None)


def dropped_words(snap: dict) -> str:
    """' · N dropped' when steps were dropped from a list that is over: its count of done steps says what ended, this
    says what did not happen."""
    n = sum(1 for i in _items(snap) if i.get("status") == "dropped")
    return f" · {n} dropped" if n else ""


def header(snap: dict) -> str:
    done, total = counts(snap)
    return f"{TITLE} {done} of {total}"


def stopped_words(snap: dict) -> str:
    reason = one_line(sanitize(snap.get("reason")), 80)
    return f"stopped: {reason}" if reason else "stopped"


def one_row(snap: dict) -> str:
    """The collapsed row: the header and the step in progress (or why it stopped)."""
    head = header(snap)
    if snap.get("state") == "finished":
        return f"{TITLE} {counts(snap)[1]} of {counts(snap)[1]} done{dropped_words(snap)}"
    if snap.get("state") == "stopped":
        return f"{head} · {stopped_words(snap)}"
    item = current(snap)
    return f"{head} · {_text(item)}" if item else head


def end_line(snap: dict) -> str:
    """The one line the transcript keeps when the list ends ('' while it is still going)."""
    state = snap.get("state")
    done, total = counts(snap)
    if state == "finished":
        return f"{TITLE} {total} of {total} done{dropped_words(snap)}"
    if state == "stopped":
        return f"{header(snap)} · {stopped_words(snap)} · {SAY_CONTINUE}"
    return ""


def window(snap: dict, slots: int = SLOTS) -> tuple[list[dict], int]:
    """(rows, more): the last finished step, the one in progress, then what comes next, in `slots` rows.

    When the open steps don't fit, the last slot is the "+N more" row and `more` counts the steps it stands for.
    Earlier finished steps are not shown (the header counts them)."""
    items = [i for i in _items(snap) if i.get("status") != "dropped"]
    now = current(snap)
    before = [i for i in items if i.get("status") == "done" and (now is None or int(i.get("n") or 0) < int(now.get("n") or 0))]
    head = ([before[-1]] if before else []) + ([now] if now else [])
    if len(head) >= slots:
        head = head[-max(1, slots):]
    pending = [i for i in items if i.get("status") == "pending"]
    room = max(0, slots - len(head))
    if len(pending) <= room:
        return head + pending, 0
    shown = max(0, room - 1)
    return head + pending[:shown], len(pending) - shown


def mark(item: dict, glyphs: Any) -> str:
    status = item.get("status")
    if status == "done":
        return glyphs.ok
    if status == "in_progress":
        return glyphs.task_doing
    if status == "dropped":
        return glyphs.minus
    return glyphs.task_open


def row_text(item: dict) -> str:
    unchecked = f" · {NOT_VERIFIED}" if item.get("status") == "done" and item.get("unverified") else ""
    return f"{int(item.get('n') or 0)} {_text(item)}{unchecked}"


def more_text(more: int) -> str:
    return f"+{more} more"


FULL_NOTES = 3        # newest notes per step that /tasks prints
FULL_LINES = 40       # lines /tasks prints at most (the rest is counted)


def full_lines(snap: dict, glyphs: Any) -> list[str]:
    """Every step with its newest notes and why dropped ones were dropped, for /tasks: at most FULL_LINES lines."""
    lines = _full_lines(snap, glyphs)
    if len(lines) <= FULL_LINES:
        return lines
    return lines[:FULL_LINES - 1] + [f"   {more_text(len(lines) - FULL_LINES + 1)} lines"]


def _full_lines(snap: dict, glyphs: Any) -> list[str]:
    lines = [one_row(snap) if snap.get("state") in ("finished", "stopped") else header(snap)]
    for item in _items(snap):
        line = f"{mark(item, glyphs)} {row_text(item)}"
        if item.get("status") == "dropped":
            line += f" · dropped{': ' + one_line(sanitize(item.get('reason')), 80) if item.get('reason') else ''}"
        lines.append(line)
        for note in (item.get("notes") or [])[-FULL_NOTES:]:
            lines.append(f"    {glyphs.elbow} {one_line(sanitize(note), 120)}")
    return lines
