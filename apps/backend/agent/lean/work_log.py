"""What this task has finished, written by the harness from tool results and never by the model.

Context has three layers. The conversation is the first and gets trimmed. This record is the second: the files changed
and what changed in them, the last result of each check, and what the owner decided. It is saved with the conversation
after every entry, so it survives a compaction, a "continue" and a restart, and a compacted conversation is rebuilt from
it (LeanTurn._compact_turn) instead of from a model's memory of what it did. Past chats and saved outputs are the third.

Each file keeps a stamp of its contents after its last change here. When the file no longer matches, the record says so
rather than calling the work intact. Only facts go in: paths, names of definitions, counts, results. No file text, which
could carry instructions into a note that speaks with EchoSpeak's authority.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from agent.lean import read_ledger, read_outline, task_note

MAX_FILES, MAX_CHECKS, MAX_DECISIONS = 60, 6, 8
SHOWN_FILES = 12            # with details; older ones are named
RECORD_CHARS = 2600         # about 760 tokens
HEADING = "Finished work in this task, recorded by EchoSpeak from tool results"
VERBS = {"file_write": "written", "file_edit": "edited", "file_delete": "deleted", "file_move": "moved",
         "file_copy": "copied", "file_mkdir": "made", "checkpoint_undo": "restored"}


def _names(text: str, path: str) -> list[str]:
    """Definitions in the text, without line numbers: 'class Engine', 'update()'."""
    found = read_outline.outline(list(enumerate(str(text or "").splitlines(), 1)), path, limit=12)
    return [entry.partition(" ")[2][:50] for entry in found if entry.startswith("L")]


def _enclosing(text: str, piece: str, path: str) -> str:
    """The definition an edited piece sits in, '' when there is none."""
    at = text.find(piece) if piece else -1
    names = _names(text[:at], path) if at > 0 else []
    return names[-1] if names else ""


class WorkLog:
    def __init__(self, project: str = "", save: Optional[Callable[[dict], None]] = None) -> None:
        self.project = project
        self.files: dict[str, dict[str, Any]] = {}      # path -> verb, edits, what, stamp, at
        self.checks: dict[str, dict[str, Any]] = {}     # command -> result, ok, at
        self.decisions: list[str] = []
        self.clock = 0                                  # orders changes and checks
        self._save = save

    # ── entries ─────────────────────────────────────────────────────────
    def changed(self, name: str, args: dict[str, Any], path: str) -> None:
        """A file tool succeeded on `path` (absolute)."""
        self.clock += 1
        entry = self.files.pop(path, None) or {"verb": VERBS.get(name, "changed"), "edits": 0, "what": []}
        if name == "file_edit":
            entry["edits"] += 1
            new = str(args.get("new_text") if args.get("new_text") is not None else args.get("new_string") or "")
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    inside = _enclosing(handle.read(400_000), new, path)
            except OSError:
                inside = ""
            what = _names(new, path) or ([inside] if inside else [])
        else:
            entry["verb"] = VERBS.get(name, "changed")
            what = _names(str(args.get("content") or ""), path)
        entry["what"] = list(dict.fromkeys([*entry["what"], *what]))[-10:]
        stamp = read_ledger.content_stamp(path)
        entry.update(stamp=repr(stamp) if stamp else "", at=self.clock)
        self.files[path] = entry                        # newest last
        while len(self.files) > MAX_FILES:
            self.files.pop(next(iter(self.files)))
        self._store()

    def checked(self, command: str, result: str, ok: bool) -> None:
        self.clock += 1
        self.checks.pop(command, None)
        self.checks[command] = {"result": str(result)[:120], "ok": bool(ok), "at": self.clock}
        while len(self.checks) > MAX_CHECKS:
            self.checks.pop(next(iter(self.checks)))
        self._store()

    def decided(self, question: str, answer: str) -> None:
        line = f"{task_note._flat(question, 120)} → {task_note._flat(answer, 120)}"
        self.decisions = [*[d for d in self.decisions if d != line], line][-MAX_DECISIONS:]
        self._store()

    # ── the record as the model reads it ────────────────────────────────
    def render(self, root: str = "", limit: int = RECORD_CHARS) -> str:
        """'' when nothing is finished."""
        if not (self.files or self.checks or self.decisions):
            return ""
        lines = [f"{HEADING}. It is done: don't do it again, and don't read a file again only to confirm it. If this "
                 "disagrees with a summary, this is right."]
        if self.decisions:
            lines.append("The owner decided: " + "; ".join(self.decisions))
        for command, check in reversed(self.checks.items()):
            later = sum(1 for f in self.files.values() if f["at"] > check["at"])
            lines.append(f"Check `{task_note._flat(command, 100)}`: {task_note._flat(check['result'], 100)}"
                         + (f" (before the last change to {later} file{'s' if later != 1 else ''}: run it again)" if later else ""))
        passed = max((c["at"] for c in self.checks.values() if c["ok"]), default=0)
        newest = list(reversed(self.files.items()))
        used = sum(len(line) + 1 for line in lines)
        named: list[str] = []
        for index, (path, entry) in enumerate(newest):
            line = "- " + self._file(path, entry, root, passed)
            if index < SHOWN_FILES and used + len(line) < limit - 300:
                lines.append(line)
                used += len(line) + 1
            else:
                named.append(task_note._path(path, root))
        if named:
            shown = ", ".join(named)[: max(0, limit - used - 60)]
            lines.append(f"- also changed ({len(named)}): {shown}")
        return "\n".join(lines)

    @staticmethod
    def _file(path: str, entry: dict[str, Any], root: str, passed: int) -> str:
        edits = int(entry.get("edits") or 0)
        verb = entry["verb"]
        done = verb if verb != "edited" or edits < 2 else f"edited {edits} times"
        if verb != "edited" and edits:
            done += f", then edited {edits} time{'s' if edits != 1 else ''}"
        what = task_note._flat(", ".join(entry.get("what") or []), 160)
        stamp = read_ledger.content_stamp(path)
        now = repr(stamp) if stamp else ""
        if now != entry.get("stamp", ""):
            state = ("CHANGED since then by a command or someone else: read it before you change it" if now
                     else "NOT THERE any more")
        elif verb == "deleted" or not now:
            state = ""
        else:
            state = "a check passed after it" if passed > entry["at"] else "not checked since"
        return f"{task_note._path(path, root)}: {done}" + (f" ({what})" if what else "") + (f"; {state}" if state else "")

    # ── saved with the conversation ─────────────────────────────────────
    def to_dict(self) -> dict[str, Any]:
        return {"project": self.project, "clock": self.clock, "decisions": self.decisions,
                "files": [[p, e] for p, e in self.files.items()], "checks": [[c, e] for c, e in self.checks.items()]}

    def _store(self) -> None:
        if self._save is not None:
            try:
                self._save(self.to_dict())
            except Exception:
                from loguru import logger
                logger.debug("Work record not saved", exc_info=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any], **kwargs: Any) -> "WorkLog":
        log = cls(str(data.get("project") or ""), **kwargs)
        try:
            log.files = {str(p): dict(e) for p, e in data.get("files") or [] if "at" in e and "verb" in e}
            log.checks = {str(c): dict(e) for c, e in data.get("checks") or [] if "at" in e and "result" in e and "ok" in e}
            log.decisions = [str(d) for d in data.get("decisions") or []]
            log.clock = int(data.get("clock") or 0)
        except (TypeError, ValueError):
            return cls(log.project, **kwargs)           # unreadable: start clean, never fail the turn
        return log


def for_request(session_id: str, project: str, continuing: bool) -> WorkLog:
    """This request's record: the stored one carried on by a "continue" in the same project, otherwise a new one."""
    from agent.state import get_state_store

    def save(data: dict[str, Any]) -> None:
        get_state_store().update_thread_state(session_id, work_log=data)

    if continuing:
        try:
            state = get_state_store().peek_thread_state(session_id)
            data = dict(getattr(state, "work_log", None) or {})
        except Exception:
            data = {}
        if data and str(data.get("project") or "") == project:
            return WorkLog.from_dict(data, save=save)
    return WorkLog(project, save=save)
