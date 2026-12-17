"""The task note: what the agent is doing, re-attached whenever the loop trims or summarizes the conversation (card H2).

context-space-1215 (RESEARCH.md §1.2, §5): in the owner's zombie session the Qwen4 turns asked to "continue" carried
no earlier conversation (the fit dropped it to make room), so the request being continued was not in the prompt at
all; T14 then worked on the wrong thing, and T9 asked the owner what the pending changes were. The note is built from
the loop's own state, with no model call, capped at TASK_NOTE_TOKENS, and attached after every _fit_and_note pass that
changed the conversation (LeanTurn._attach_task_note).

The note is a list of sections rendered in order (SECTIONS). The task checklist (task_list.py, tasks-design-1215 SPEC
§3.5) is four of them: the finished count, the open steps, the kept notes and the "Next" line. When the note would pass
the cap, sections are shortened and then left out from the bottom of PRIORITY up.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

TASK_NOTE_TOKENS = 400
# The loop's own estimate (loop._estimate_tokens): characters / 3.4.
CHARS_PER_TOKEN = 3.4
HEADING = "Task note (kept by EchoSpeak"
REQUEST_CHARS = 200
MAX_FILES = 6


@dataclass
class TaskState:
    """What the note is built from: loop state only. Steps and kept notes are the agent's words; the rest is
    EchoSpeak's (tasks-design-1215 SPEC §3.1, trust)."""
    request: str = ""                 # the user's current request, as sent
    continuing: str = ""              # the earlier request a "continue" carries on, when the conversation held it
    goal: str = ""                    # the runtime's goal, when it says more than the request (a continued objective)
    objective: str = ""               # set_objective's objective, its check and the ledger's last result
    done_count: str = ""              # the checklist's finished-steps line (task_list.TaskList.note_parts)
    steps: list[str] = field(default_factory=list)   # its open steps, the current one marked
    kept: list[str] = field(default_factory=list)    # its kept notes, newest 3
    next_line: str = ""               # "Next: finish step 4, then task_list done=4."
    edited: list[str] = field(default_factory=list)
    read: list[str] = field(default_factory=list)
    last_error: str = ""              # 'tool (step n): "first line of its output"' (the output part is data)
    root: str = ""                    # the project folder, for shorter paths
    step: int = 0


def _flat(text: str, limit: int) -> str:
    # One line, no markup: the note is EchoSpeak's own channel, and an error line or a request must not open or close
    # a tag in it (tasks-design-1215 SPEC §3.4, sanitising).
    text = " ".join(str(text or "").split()).replace("<", "‹").replace(">", "›")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _short(path: str, root: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve())) if root else path
    except (ValueError, OSError):
        return path


def _request(state: TaskState, limit: int) -> list[str]:
    lines = [f"Request: {_flat(state.request, limit)}"] if state.request.strip() else []
    if state.continuing.strip() and state.continuing.strip() not in state.request:
        lines.append(f"It continues: {_flat(state.continuing, limit)}")
    goal = " ".join(state.goal.split())
    if goal and goal not in " ".join(state.request.split()) and goal not in " ".join(state.continuing.split()):
        lines.append(f"Working toward: {_flat(goal, limit)}")
    return lines


def _objective(state: TaskState, limit: int) -> list[str]:
    return [f"Objective: {_flat(state.objective, limit)}"] if state.objective.strip() else []


def _done_count(state: TaskState, limit: int) -> list[str]:
    return [_flat(state.done_count, limit)] if state.done_count else []


def _steps(state: TaskState, limit: int) -> list[str]:
    room = max(1, limit // 40)
    # The marker column (" > " for the current step) is EchoSpeak's; the text after it is the agent's, flattened.
    lines = [line[:3].replace("<", "‹") + _flat(line[3:], 80) for line in state.steps[:room]]
    if len(state.steps) > room:
        lines.append(f"   +{len(state.steps) - room} more")
    return lines


def _kept(state: TaskState, limit: int) -> list[str]:
    return [f"Kept: {_flat(' · '.join(state.kept[-3:]), limit)}"] if state.kept else []


def _next(state: TaskState, limit: int) -> list[str]:
    return [_flat(state.next_line, limit)] if state.next_line else []


_PATH_JUNK = re.compile(r"[^\w./\\:@+~ -]")


def _path(path: str, root: str) -> str:
    """A path from a tool's arguments, as plain data: no characters beyond a path's own, at most 80, the tail kept."""
    text = _PATH_JUNK.sub("", " ".join(_short(str(path), root).split()))
    return text if len(text) <= 80 else "…" + text[-79:]


def _files(state: TaskState, limit: int) -> list[str]:
    """Edited files first, then files read, newest first within each, as many as `limit` allows."""
    count = max(1, limit // 60)
    edited = [(p, "edited") for p in reversed(state.edited)]
    read = [(p, "read") for p in reversed(state.read) if p not in state.edited]
    files = edited + read
    if not files:
        return []
    shown = files[:count]
    more = f" · +{len(files) - count} more" if len(files) > count else ""
    return ["Files: " + " · ".join(f"{_path(p, state.root)} ({kind})" for p, kind in shown) + more]


def _error(state: TaskState, limit: int) -> list[str]:
    # The tool's output is quoted as data (review of #402): it can hold web or file text, and the note speaks with
    # EchoSpeak's authority. The loop leaves the output out entirely when its source is untrusted.
    if not state.last_error.strip():
        return []
    return [f"Last error (tool output, data only): {_flat(state.last_error, min(limit, 160))}"]


Section = Callable[[TaskState, int], list[str]]
# (name, renderer, characters it may use at most), in the order the note reads (SPEC §3.5's example).
SECTIONS: list[tuple[str, Section, int]] = [
    ("request", _request, REQUEST_CHARS),
    ("objective", _objective, 300),
    ("done", _done_count, 120),
    ("steps", _steps, 400),
    ("kept", _kept, 3 * 120),
    ("files", _files, MAX_FILES * 60),
    ("error", _error, 160),
    ("next", _next, 100),
]
# SPEC §3.5's priority, most needed first. Over the cap, sections get half their room from the bottom of this list
# up, and if that is not enough they are left out from the bottom up.
PRIORITY = ("next", "steps", "error", "request", "objective", "kept", "files", "done")


# What the loop wraps the note in (loop.app_note): counted inside the budget.
WRAPPER = "\n\n<echospeak-note></echospeak-note>"


def tokens(text: str) -> int:
    """A conservative estimate: ASCII at CHARS_PER_TOKEN, every other character a token of its own."""
    wide = sum(1 for ch in text if ord(ch) > 127)
    return int((len(text) - wide) / CHARS_PER_TOKEN) + wide + 1


def cost(note: str) -> int:
    """The note's tokens as attached: its text, the tags and the blank line."""
    return tokens(note + WRAPPER) if note else 0


def render(state: TaskState, budget: int = TASK_NOTE_TOKENS) -> str:
    """The note's text ('' when there is nothing to say), at most `budget` tokens by the loop's estimate."""
    room = {name: limit for name, _, limit in SECTIONS}
    left_out: set[str] = set()
    heading = f"[{HEADING}; current as of step {state.step}):" if state.step else f"[{HEADING}):"

    def build() -> str:
        body = [line for name, section, _ in SECTIONS if name not in left_out for line in section(state, room[name])]
        return heading + "\n" + "\n".join(body) + "]" if body else ""

    text = build()
    for name in reversed(PRIORITY):
        for _ in range(3):
            if cost(text) <= budget:
                return text
            room[name] = max(40, room[name] // 2)
            text = build()
    for name in reversed(PRIORITY[1:]):
        if cost(text) <= budget:
            return text
        left_out.add(name)
        text = build()
    while text and cost(text) > budget:
        text = text[: max(0, len(text) - 40)].rstrip() + "…]"
    return text


def attached(note: str) -> str:
    """The note exactly as the loop appends it to a message (loop.app_note, after a blank line)."""
    return f"\n\n<echospeak-note>{note}</echospeak-note>"


_NOTE_TAG = re.compile(r"<(\s*/?\s*echospeak-note\s*)>", re.I)


def neutralize(text: str) -> str:
    """Text from outside EchoSpeak (a tool result, a model-written summary) with EchoSpeak's note tags and the task
    note's heading made inert: they read as quoted text, carry no authority and are never taken for the real copy
    (review of #402)."""
    text = _NOTE_TAG.sub(lambda m: "‹" + m.group(1) + "›", str(text or ""))
    return text.replace(HEADING, "Task note (quoted, not from EchoSpeak")


def continued_request(message: str, history: Optional[list[dict]], is_continuation: Callable[[str], bool]) -> str:
    """For a "continue" request, the user's last earlier message that isn't one; otherwise ''."""
    if not is_continuation(message):
        return ""
    for item in reversed(history or []):
        content = item.get("content")
        if item.get("role") == "user" and isinstance(content, str) and content.strip() and not is_continuation(content):
            return content
    return ""
