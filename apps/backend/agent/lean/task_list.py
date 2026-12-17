"""task_list: the agent's checklist for work with several steps (card H2 = tasks-design-1215 SPEC PR 1).

The model sends the plan (`tasks`) and then one number per finished step (`done`); the harness owns every state:
exactly one step is in progress while any is open (the first open one), finished steps are frozen, and a re-plan drops
the open steps it leaves out. Progress costs the model one integer, not a re-copied list (SPEC §3.2). The list's
open steps, kept notes and "Next" line ride in the task note (task_note.py) after every trim; each change is a
`task_list` event with a full snapshot (SPEC §3.8) and is saved on the session's thread state, so a "continue" picks
the list up again, even after a restart (SPEC §3.4).
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

NAME = "task_list"
DESCRIPTION = ("Your checklist for work with 3 or more steps: send tasks to plan, then done after each step. The user "
               "sees it live; it survives trimmed context.")
SCHEMA = {"type": "object", "properties": {
    "tasks": {"type": "array", "items": {"type": "string"},
              "description": "3-10 short steps still to do, in order. Only to make or change the plan."},
    "done": {"type": "integer", "description": "The step you just finished, by number."},
    "note": {"type": "string", "description": "A line to keep: a finding, or what failed and why."}}}
# The rule (SPEC §3.3), in the engineering rules and the agents' "How you work", only where the tool is offered.
RULE = ("- Work with 3 or more steps: call task_list with the steps first, in the order they depend on each other. "
        "Then one step at a time: finish it, call task_list with done, start the next.")

MAX_OPEN, STEP_CHARS, NOTE_CHARS = 10, 60, 120
NOTES_KEPT = 5                          # newest notes kept per step (the snapshot is re-sent on every change)
MAX_CREATED, MAX_REPLANS = 20, 4
GATE_REFUSALS = 2                       # a failing check refuses a check step's tick this often, then accepts it unverified
STALE_AT = (16, 32, 64)                 # steps with the current step open and no tick: one nudge at each, then silence
UNTOUCHED_CLOSE = 2                     # a stopped list no request touched this many times is closed
TASK_KEYS = ("tasks", "todos", "plan", "steps", "items", "task_list")
DONE_KEYS = ("done", "id", "step", "n", "taskId", "task_id", "completed", "complete")
TEXT_KEYS = ("text", "content", "title", "step", "subject", "task")
_TAG = re.compile(r"<[^>]*>")
# Terminal escape sequences (CSI, OSC, other ESC pairs), then the remaining C0/C1 controls except whitespace.
_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_LEAD = re.compile(r"^\s*(?:\[[ xX]?\]\s*|[-*•]\s+|\(?\d+[.)]\s*|#\d+[.:)]?\s*|step\s+\d+[.:)]\s*)+", re.I)
_FILE = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w-]+\.[A-Za-z]\w{0,5})\b")

# Step classes by first verb (SPEC §3.7): look 0, change 1, check 2, report 3.
VERBS = {
    "look": ("read", "find", "search", "locate", "inspect", "understand", "reproduce", "look", "check where", "review"),
    "change": ("add", "fix", "write", "create", "implement", "edit", "refactor", "rename", "wire", "update", "remove",
               "change", "replace", "move", "delete", "make"),
    "check": ("test", "run", "verify", "build", "lint", "open", "screenshot", "check", "confirm", "try"),
    "report": ("report", "summarize", "summarise", "tell", "explain", "answer", "reply"),
}
RANK = {"look": 0, "change": 1, "check": 2, "report": 3}


def clean(text: Any, limit: int) -> str:
    """One line of plain text, at most `limit` characters, cut at a word: no newlines, markup or tags (SPEC §3.4)."""
    text = _ESCAPE.sub("", str(text or ""))
    text = _CONTROL.sub("", text)
    text = _TAG.sub("", text).replace("<", "").replace(">", "")
    text = " ".join(text.replace("`", "'").split())
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0]
    return (cut if len(cut) >= limit // 2 else text[:limit]).rstrip(" ,;:.-")


def kind(text: str) -> str:
    """The step's class from its first verb ('' when none is recognised)."""
    low = " ".join(str(text or "").lower().split())
    for name in ("look", "report", "change", "check"):          # "check where" is a look, so looks go first
        for verb in sorted(VERBS[name], key=len, reverse=True):
            if low == verb or low.startswith(verb + " "):
                return name
    return ""


def files_in(text: str) -> set[str]:
    return {match.lower().rsplit("/", 1)[-1] for match in _FILE.findall(str(text or ""))}


def order(texts: list[str]) -> tuple[list[int], list[str]]:
    """(the new order as indexes into `texts`, what moved and why). SPEC §3.7 rules 1, 2, 4 and 5 as one stable sort:
    the model's order stands unless a step on the same file has a lower rank, or a report isn't last; a cycle in
    those rules leaves the model's order alone."""
    n = len(texts)
    kinds = [kind(t) for t in texts]
    names = [files_in(t) for t in texts]
    before: dict[int, set[int]] = {i: set() for i in range(n)}        # j in before[i]: j must come before i
    why: dict[tuple[int, int], str] = {}
    for i in range(n):
        for j in range(i + 1, n):
            shared = names[i] & names[j]
            if shared and kinds[i] and kinds[j] and RANK[kinds[j]] < RANK[kinds[i]]:
                before[i].add(j)
                verb = {"look": "reads", "change": "changes", "check": "checks"}[kinds[j]]
                why[(j, i)] = f"it {verb} {sorted(shared)[0]} before the {kinds[i]}"
    for i in range(n):
        if kinds[i] == "report":
            before[i].update(j for j in range(n) if j != i and kinds[j] != "report")
    placed: list[int] = []
    left = set(range(n))
    while left:
        ready = [i for i in sorted(left) if not (before[i] & left)]
        if not ready:
            return list(range(n)), []                                 # rule 4: a cycle changes nothing
        placed.append(ready[0])
        left.discard(ready[0])
    moved = [f"Moved {j + 1} before {i + 1}: {reason}." for (j, i), reason in why.items()]
    last = [i for i in range(n) if kinds[i] == "report" and placed.index(i) != i and i != n - 1]
    moved += [f"Moved {i + 1} to the end: the report goes last." for i in last]
    return placed, moved


@dataclass
class Item:
    n: int
    text: str
    status: str = "pending"            # pending · in_progress · done · dropped
    started_at: float = 0.0
    ended_at: float = 0.0
    by: str = "model"
    notes: list[str] = field(default_factory=list)
    unverified: bool = False
    reason: str = ""
    added_by: str = "model"
    refusals: int = 0
    open_since: int = 0                # the loop step this item became the current one
    nudges: int = 0

    def as_dict(self, full: bool = False) -> dict[str, Any]:
        row: dict[str, Any] = {"n": self.n, "text": self.text, "status": self.status}
        if self.started_at:
            row["started_at"] = self.started_at
        if self.ended_at:
            row["ended_at"] = self.ended_at
        if self.status == "done":
            row["by"] = self.by
            row["unverified"] = self.unverified
        if self.notes:
            row["notes"] = list(self.notes)
        if self.reason:
            row["reason"] = self.reason
        if self.added_by != "model":
            row["added_by"] = self.added_by
        if full:
            row.update(refusals=self.refusals, open_since=self.open_since, nudges=self.nudges)
        return row


class TaskList:
    """One request's checklist (SPEC §3.4). The loop counts `work_calls` (other tools' successful calls) and sets
    `step`; the runtime gives `ledger` (the verification ledger) and `save` (the thread-state writer)."""

    def __init__(self, request: str = "", *, request_id: str = "", emit: Optional[Callable[[dict], None]] = None,
                 clock: Callable[[], float] = time.time, ledger: Any = None, check_command: str = "",
                 save: Optional[Callable[[dict], None]] = None, reorder: bool = True) -> None:
        self.list_id = "tl_" + uuid.uuid4().hex[:6]
        self.request = clean(request, 200)
        self.request_id = request_id
        self.emit = emit or (lambda _event: None)
        self.save = save
        self.clock = clock
        self.ledger = ledger
        self.check_command = check_command
        self.reorder = reorder
        self.items: list[Item] = []
        self.revision = 0
        self.state = "none"               # none · active · finished · stopped · closed
        self.reason = ""
        self.replans = 0
        self.created_total = 0
        self.work_calls = 0
        self.ticks = 0                    # the model's accepted ticks (the evidence rule)
        self.accepted = 0                 # every accepted tick, the harness's too (progress for the step limits)
        self.step = 0
        self.untouched = 0
        self.parked: Optional["TaskList"] = None   # an earlier request's stopped list, until the model takes it up

    # ── reading ────────────────────────────────────────────────────────
    def open_items(self) -> list[Item]:
        return [i for i in self.items if i.status in ("pending", "in_progress")]

    def current(self) -> Optional[Item]:
        return next(iter(self.open_items()), None)

    def done_items(self) -> list[Item]:
        return [i for i in self.items if i.status == "done"]

    def counted(self) -> int:
        return len([i for i in self.items if i.status != "dropped"])

    def live(self) -> bool:
        return bool(self.items) and self.state in ("active", "finished", "stopped")

    def now(self) -> str:
        current = self.current()
        return f"Now: {current.n} {current.text}." if current else ""

    def snapshot(self, change: str, reason: str = "") -> dict[str, Any]:
        current = self.current()
        return {"type": "task_list", "request_id": self.request_id, "at": self.clock(), "step": self.step,
                "list_id": self.list_id, "revision": self.revision, "state": self.state, "change": change,
                "current": current.n if current else None, "done": len(self.done_items()), "total": self.counted(),
                "title": self.request, "items": [i.as_dict() for i in self.items], "reason": reason or self.reason}

    def note_parts(self) -> tuple[str, list[str], list[str], str]:
        """(the finished count line, open step lines, kept notes, the "Next" line) for the task note."""
        if not self.live():
            return "", [], [], ""
        numbers = [i.n for i in self.done_items()]
        if not numbers:
            span = ""
        elif len(numbers) > 1 and numbers == list(range(numbers[0], numbers[-1] + 1)):
            span = f" ({numbers[0]}-{numbers[-1]})"
        else:
            span = f" ({', '.join(map(str, numbers))})"
        count = (f"Steps (your checklist), {len(numbers)} of {self.counted()} done{span}."
                 + (" Do not redo them." if numbers else ""))
        current = self.current()
        lines = [f" {'>' if item is current else ' '} {item.n} {item.text}" + ("   (now)" if item is current else "")
                 for item in self.open_items()]
        kept = [note for item in self.items for note in item.notes][-3:]
        if current:
            nxt = f"Next: finish step {current.n}, then task_list done={current.n}."
        else:
            nxt = "Next: every step is done; check the work and answer."
        return count, lines, kept, nxt

    # ── the tool ───────────────────────────────────────────────────────
    def run(self, args: Optional[dict[str, Any]]) -> str:
        args = dict(args or {})
        tasks = next((args[k] for k in TASK_KEYS if k in args and args[k] not in (None, "", [])), None)
        done = next((args[k] for k in DONE_KEYS if k in args and args[k] not in (None, "", [], False)), None)
        note = clean(args.get("note") or args.get("notes") or "", NOTE_CHARS)
        texts, marked_done = self._parse_tasks(tasks) if tasks is not None else ([], [])
        replies = []
        if done is not None:
            replies.append(self._tick(done, note))
            note = ""                                      # used by the tick
        if tasks is not None:
            replies.append(self._plan(texts))
            if marked_done:                                # another tool's {status: "completed"} items
                replies.append(self._tick(marked_done, ""))
        if note:
            replies.append(self._note(note))
        if not replies:
            return self._show()
        return " ".join(r for r in replies if r)

    def _parse_tasks(self, raw: Any) -> tuple[list[str], list[str]]:
        if isinstance(raw, str):
            raw = [line for line in raw.splitlines() if line.strip()]
        if not isinstance(raw, list):
            raw = [raw]
        texts, done = [], []
        for entry in raw:
            if isinstance(entry, dict):
                text = next((entry[k] for k in TEXT_KEYS if isinstance(entry.get(k), str) and entry[k].strip()), "")
                status = str(entry.get("status") or "").lower()
            else:
                text, status = str(entry), ""
            text = clean(_LEAD.sub("", clean(text, 400)), STEP_CHARS)
            if not text:
                continue
            texts.append(text)
            if status in ("done", "completed", "complete"):
                done.append(text)
        return texts, done

    def _ordered(self, texts: list[str], room: int = 1) -> tuple[list[tuple[str, str]], str]:
        """[(text, added_by)] in the order the harness keeps, and the line saying what it changed (SPEC §3.7)."""
        said: list[str] = []
        if self.reorder and len(texts) > 1:
            placed, said = order(texts)
            texts = [texts[i] for i in placed]
        steps = [(t, "model") for t in texts]
        kinds = [kind(t) for t in texts]
        changes = [i for i, k in enumerate(kinds) if k == "change"]
        if room > 0 and self.reorder and changes and not any(k == "check" for k in kinds[changes[-1] + 1:]):
            check = clean(f"Run '{self.check_command}'", STEP_CHARS) if self.check_command else "Check that it works"
            at = next((i for i in range(changes[-1] + 1, len(steps)) if kinds[i] == "report"), len(steps))
            steps.insert(at, (check, "harness"))
            said.append(f"Added a step: {check}.")
        return steps, " ".join(said)

    def _plan(self, texts: list[str]) -> str:
        replanning = self.state == "active" and bool(self.open_items())
        frozen = {i.text.lower() for i in self.done_items()} if self.state == "active" else set()
        texts = [t for t in dict.fromkeys(texts) if t.lower() not in frozen]  # a finished step resent is not duplicated
        if not replanning and len(texts) < 2:
            return "No checklist needed for one step."
        if replanning and self.replans >= MAX_REPLANS:
            return "Finish the steps you have."
        kept = {i.text.lower(): i for i in self.open_items()} if replanning else {}
        cut = ""
        if len(texts) > MAX_OPEN:
            texts, cut = texts[:MAX_OPEN], f" {MAX_OPEN} is the most; kept the first {MAX_OPEN}. Plan the rest when these are done."
        new = [t for t in texts if t.lower() not in kept]
        if self.created_total + len(new) > MAX_CREATED:
            return "Finish the steps you have."
        # The harness's own check step counts against the caps: it is added only while there is room for it.
        room = min(MAX_OPEN - len(texts), MAX_CREATED - self.created_total - len(new))
        steps, said = self._ordered(texts, room)
        said = f" {said}" if said else ""
        now = self.clock()
        if not replanning:
            # A new plan; on a list whose steps are all done, the finished ones stay and the numbers carry on.
            self.items = list(self.done_items()) if self.state == "active" else []
            start = max((i.n for i in self.items), default=0)
            self.items += [Item(n=start + k, text=t, added_by=by) for k, (t, by) in enumerate(steps, 1)]
            self.created_total += len(steps)
            self.state, self.reason = "active", ""
            self._advance(now)
            self._changed("created")
            return f"Checklist saved ({len(self.open_items())} steps).{cut}{said} {self.now()}".strip()
        self.replans += 1
        ordered = [(kept.get(t.lower()), t, by) for t, by in steps]
        keep = {id(item) for item, _, _ in ordered if item is not None}
        dropped = []
        for item in self.open_items():
            if id(item) not in keep:
                item.status, item.reason, item.ended_at = "dropped", item.reason or "left out of a re-plan", now
                dropped.append(item.n)
        number = max((i.n for i in self.items), default=0)
        opened = []
        for item, text, by in ordered:
            if item is None:
                number += 1
                item = Item(n=number, text=text, added_by=by)
                self.created_total += 1
            elif item.status == "in_progress":
                item.status = "pending"
            opened.append(item)
        self.items = [i for i in self.items if i.status in ("done", "dropped")] + opened
        self._advance(now)
        ended = not self.open_items()
        if ended:
            self.state = "finished"          # only finished steps were sent: nothing is left to do
        self._changed("finished" if ended else "replanned", reason="left out of a re-plan" if dropped else "")
        gone = f" Dropped: {', '.join(map(str, dropped))}." if dropped else ""
        return f"Plan changed: {len(opened)} steps left.{gone}{cut}{said} {self.now()}".strip()

    def _resolve(self, done: Any) -> list[Any]:
        if isinstance(done, list):
            return [d for value in done for d in self._resolve(value)]
        if isinstance(done, bool):
            return []
        if isinstance(done, (int, float)):
            return [int(done)]
        text = str(done).strip()
        number = re.fullmatch(r"(?:step\s*)?#?\s*(\d+)\.?", text, re.I)
        if number:
            return [int(number.group(1))]
        wanted = clean(_LEAD.sub("", text), STEP_CHARS).lower()
        match = next((i.n for i in self.items if i.text.lower() == wanted), None)
        return [match if match is not None else text]

    def _check_failing(self) -> str:
        """The ledger's words when its last check, after the last change, failed; '' otherwise."""
        ledger = self.ledger
        checks = list(getattr(ledger, "checks", None) or [])
        if not checks or int(getattr(ledger, "changes_since_check", 0) or 0) > 0 or checks[-1].ok:
            return ""
        last = checks[-1]
        if last.failed > 0:
            names = ", ".join(list(last.failing or [])[:3])
            return f"{last.failed} failed" + (f": {names}" if names else "")
        return f"exit {last.exit_code}"

    def _check_passed(self) -> bool:
        """The ledger holds a passing check after the last change."""
        checks = list(getattr(self.ledger, "checks", None) or [])
        return bool(checks) and not int(getattr(self.ledger, "changes_since_check", 0) or 0) and bool(checks[-1].ok)

    def _tick(self, done: Any, note: str) -> str:
        if not self.live():
            return "There is no checklist yet: send tasks to make one."
        replies = []
        for target in self._resolve(done):
            item = next((i for i in self.items if i.n == target), None) if isinstance(target, int) else None
            if item is None:
                open_numbers = ", ".join(str(i.n) for i in self.open_items()) or "none"
                replies.append(f"No step {target}. Open steps: {open_numbers}.")
                continue
            if item.status == "done":
                replies.append(f"Step {item.n} was already done. {self.now()}".strip())
                continue
            if item.status == "dropped":
                replies.append(f"Step {item.n} was dropped from the plan. {self.now()}".strip())
                continue
            if self.ticks >= self.work_calls:
                # Evidence rule (SPEC §3.4): accepted ticks never outnumber the other tools' successful calls.
                replies.append(f"Not marked: nothing has run for step {item.n} yet. Do it, then mark it.")
                continue
            unverified = False
            failing = self._check_failing() if kind(item.text) == "check" else ""
            if failing:
                if item.refusals < GATE_REFUSALS:
                    item.refusals += 1
                    replies.append(f"Not marked: the last check failed ({failing}). Fix it, or re-plan.")
                    continue
                unverified = True
            elif kind(item.text) == "check" and self.ledger is not None and not self._check_passed():
                unverified = True            # no passing check after the last change: it shows as not verified
            self.ticks += 1
            replies.append(self._finish(item, "model", note, unverified))
            note = ""
        return " ".join(replies)

    def _finish(self, item: Item, by: str, note: str = "", unverified: bool = False) -> str:
        now = self.clock()
        item.status, item.ended_at, item.by, item.unverified = "done", now, by, unverified
        item.started_at = item.started_at or now
        if note:
            item.notes = (item.notes + [note])[-NOTES_KEPT:]
        self.accepted += 1
        self._advance(now)
        finished = not self.open_items()
        if finished:
            self.state = "finished"
        self._changed("finished" if finished else "ticked")
        total = self.counted()
        line = f"Step {item.n} done ({len(self.done_items())} of {total})" + (", not verified." if unverified else ".")
        if not finished:
            return f"{line} {self.now()}"
        failing = self._check_failing()
        if failing:
            return (f"{line} All {total} steps are marked done, but the last check failed ({failing}). Fix it, or say "
                    "plainly in your reply what is not verified.")
        return f"{line} All {total} steps are done."

    def _note(self, note: str) -> str:
        if not self.live():
            return "There is no checklist yet: send tasks to make one."
        target = self.current() or self.items[-1]
        target.notes = (target.notes + [note])[-NOTES_KEPT:]
        self._changed("noted")
        return "Kept."

    def _show(self) -> str:
        if not self.live() and self.parked is not None:
            self._adopt(self.parked)
            return "Carried on the earlier checklist.\n" + self._show()
        if not self.live():
            return "There is no checklist yet: send tasks (3 to 10 steps) to make one."
        count, lines, kept, nxt = self.note_parts()
        return "\n".join([count] + lines + ([f"Kept: {' · '.join(kept)}"] if kept else []) + [nxt])

    def _adopt(self, other: "TaskList") -> None:
        """Take up a stopped list from an earlier request (SPEC §3.4, new requests)."""
        self.list_id, self.items, self.revision = other.list_id, other.items, other.revision
        self.replans, self.created_total, self.request = other.replans, other.created_total, other.request
        self.state, self.parked = "stopped", None
        self.resume()

    def _advance(self, now: float) -> None:
        """Exactly one step in progress while any is open: the first open one."""
        current = self.current()
        for item in self.open_items():
            if item is current:
                if item.status != "in_progress":
                    item.status, item.started_at = "in_progress", item.started_at or now
                    item.open_since = self.step
            elif item.status == "in_progress":
                item.status = "pending"

    def _changed(self, change: str, reason: str = "") -> None:
        self.revision += 1
        if self.save is not None:
            try:
                self.save(self.to_dict())
            except Exception:
                pass
        try:
            self.emit(self.snapshot(change, reason))
        except Exception:
            pass

    # ── the loop's and the runtime's hooks ─────────────────────────────
    def on_check(self) -> str:
        """A check step ticks itself when the ledger records a passing check after the last change (SPEC §3.4)."""
        current = self.current()
        ledger = self.ledger
        checks = list(getattr(ledger, "checks", None) or [])
        if (current is None or self.state != "active" or kind(current.text) != "check" or not checks
                or int(getattr(ledger, "changes_since_check", 0) or 0) > 0 or not checks[-1].ok):
            return ""
        return self._finish(current, "harness")

    def on_answer(self) -> None:
        """The answer is delivered: a report step that is the only one left ticks itself."""
        left = self.open_items()
        if self.state == "active" and len(left) == 1 and kind(left[0].text) == "report":
            self._finish(left[0], "harness")

    def stale_line(self, step: int) -> str:
        """One line when the current step has been open for 16, 32 or 64 steps with no tick; then silence."""
        current = self.current()
        if current is None or self.state != "active" or current.nudges >= len(STALE_AT):
            return ""
        if step - current.open_since < STALE_AT[current.nudges]:
            return ""
        current.nudges += 1
        self._changed("nudged")
        return (f"Step {current.n} has been open for {step - current.open_since} steps. If it is finished, call "
                "task_list with done. If the plan changed, send the steps still to do.")

    def open_steps_line(self) -> str:
        left = self.open_items() if self.state == "active" else []
        if not left:
            return ""
        span = f"Step {left[0].n} is" if len(left) == 1 else f"Steps {left[0].n} to {left[-1].n} are"
        return f"{span} still open. Carry on with step {left[0].n}, or say plainly why you are stopping."

    def stop(self, reason: str) -> None:
        """The request ended with open steps (SPEC §3.4 list states)."""
        if self.state == "active" and self.open_items():
            self.state, self.reason = "stopped", reason
            self._changed("stopped", reason)

    def resume(self) -> None:
        if self.state == "stopped":
            self.state, self.reason, self.untouched = "active", "", 0
            self._advance(self.clock())
            self._changed("resumed")

    def step_line(self) -> str:
        """The 8-step line that replaces the goal reminder while a step is open (SPEC §3.5)."""
        current = self.current()
        if not current or self.state != "active":
            return ""
        return (f"Step {current.n} of {self.counted()} is open: {current.text}. Call task_list with done when it is "
                "finished.")

    def parked_line(self) -> str:
        """For another request while an earlier list is stopped: one line, and the model decides."""
        other = self.parked
        current = other.current() if other is not None else None
        if other is None or current is None:
            return ""
        return (f"[EchoSpeak: an earlier checklist in this chat has {len(other.open_items())} of {other.counted()} steps "
                f"left (next: {current.n} {current.text}). Call task_list with no arguments to carry it on, or with "
                "tasks to start a new plan.]")

    def denied(self, tool: str) -> str:
        """The clause a declined approval adds while a step is open (SPEC §3.7); the step remembers why."""
        current = self.current()
        if current is None or self.state != "active":
            return ""
        current.reason = f"you declined {tool}"
        return (f" Step {current.n} needed that. If it cannot be finished without it, send the steps still to do and "
                "leave it out.")

    def to_dict(self) -> dict[str, Any]:
        return {"list_id": self.list_id, "request_id": self.request_id, "request": self.request, "revision": self.revision,
                "state": self.state, "reason": self.reason, "replans": self.replans, "created_total": self.created_total,
                "untouched": self.untouched, "items": [i.as_dict(full=True) for i in self.items]}

    @classmethod
    def from_dict(cls, data: dict[str, Any], **kwargs: Any) -> "TaskList":
        tl = cls(str(data.get("request") or ""), **kwargs)
        tl.list_id = str(data.get("list_id") or tl.list_id)
        tl.revision = int(data.get("revision") or 0)
        tl.state = str(data.get("state") or "none")
        tl.reason = str(data.get("reason") or "")
        tl.replans = int(data.get("replans") or 0)
        tl.created_total = int(data.get("created_total") or 0)
        tl.untouched = int(data.get("untouched") or 0)
        names = set(Item.__dataclass_fields__)
        tl.items = [Item(**{k: v for k, v in row.items() if k in names}) for row in data.get("items") or []
                    if isinstance(row, dict) and "n" in row and "text" in row]
        return tl

    def tool(self):
        from agent.lean.toolbox import NativeTool

        return NativeTool(name=NAME, description=DESCRIPTION, parameters=SCHEMA, func=self.run, always=True)


# ── the session's list, on its thread state ────────────────────────────
def load(session_id: str) -> dict[str, Any]:
    try:
        from agent.state import get_state_store

        state = get_state_store().peek_thread_state(session_id)   # reading never creates a thread record
        return dict(state.task_list or {}) if state is not None else {}
    except Exception:
        return {}


def saver(session_id: str) -> Callable[[dict], None]:
    def save(data: dict[str, Any]) -> None:
        from agent.state import get_state_store

        get_state_store().update_thread_state(session_id, task_list=data)
    return save


def for_request(session_id: str, request: str, continuing: bool, **kwargs: Any) -> TaskList:
    """This request's list: the stopped one carried on by a "continue", otherwise a new one that knows about a stopped
    list (parked_line) until that has gone untouched for UNTOUCHED_CLOSE requests (SPEC §3.4, new requests)."""
    data = load(session_id)
    earlier = TaskList.from_dict(data, **kwargs) if data.get("items") else None
    if earlier is not None and earlier.state == "stopped" and continuing:
        earlier.request_id = kwargs.get("request_id", earlier.request_id)
        earlier.resume()
        return earlier
    fresh = TaskList(request, **kwargs)
    if earlier is not None and earlier.state == "stopped":
        earlier.untouched += 1
        if earlier.untouched >= UNTOUCHED_CLOSE:
            earlier.state = "closed"
            earlier._changed("closed", "not carried on for 2 requests")
        else:
            if earlier.save is not None:        # counted, not an event: nothing changed that a client shows
                earlier.save(earlier.to_dict())
            fresh.parked = earlier
    return fresh


def snapshot_for(session_id: str) -> Optional[dict[str, Any]]:
    """The session's current list as a `task_list` event payload, or None (GET /lean/task-list)."""
    data = load(session_id)
    if not data or not data.get("items") or data.get("state") in ("none", "closed"):
        return None
    return TaskList.from_dict(data, request_id=str(data.get("request_id") or "")).snapshot("current")
