"""Is a long turn getting closer to what was asked? Record only: nothing here is said, shown or acted on.

The stuck check (stuck.py) asks whether a step brought something new. Work that is new every time but never gets closer
to the request passes it: ever more helper files, a file polished without end, features nobody asked for. Before
anything is built that speaks up about that, this writes down what it *would* have said during ordinary use, so the
owner can judge from real turns whether it would have been right (owner decision, 22 December 2026).

It counts the steps since the turn last came closer to the request: a checklist step was finished, a check improved, a
file named in the request changed, or the owner said something. It watches four signs of spreading out:

- unused: new files that nothing written, run or asked for since has mentioned;
- polishing: one file changed again and again with no check in between;
- elsewhere: changes far from every file or folder the request names (never when it names none);
- growing: a checklist that gains steps faster than it finishes them.

After LONG steps with at least TWO signs it records "note" (it would have reminded the agent of the request); LONG
steps later, still so, "ask" (it would have asked the owner whether to go on). No sign counts alone: a large honest
build makes many files.

The record is one line per turn in <data folder>/lean/busywork-record/, on this machine only. It holds counts and the
paths of changed files, never the words of a message: of the names in the request only how many there were, and those
that are the name of a changed file or its folder. Recording ends by itself after DAYS days with use.
`python -m agent.lean.drift` prints a summary; LEAN_BUSYWORK_RECORD=0 turns it off.

Limits: files made by shell commands are not seen, and "named in the request" is a match on names, not on meaning.
"""
from __future__ import annotations

import functools
import json
import re
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Optional

from loguru import logger

LONG = 40               # steps without coming closer
SIGNS = 2               # signs needed together
UNUSED = 5              # new files nothing has mentioned, and at least half of the new files
SETTLED = 8             # steps before a new file can count as unused
POLISH = 6              # changes to one file with no check in between
ELSEWHERE = 5           # files changed outside everything the request names, and at least half of the changed ones
GROWING = 5             # checklist steps added after the first plan, and more than were finished
DAYS = 7                # days with use before recording ends by itself
MAX_FILES, MAX_TEXT, MAX_NAMES = 400, 60_000, 12

_FILE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w-][\w.-]*\.[A-Za-z][A-Za-z0-9]{0,7}\b")
_FOLDER = re.compile(r"(?<![\w/.-])(?:[\w-][\w.-]*/)+[\w.-]*")
# Read as a file name by its shape, but a library or an abbreviation.
_NOT_FILES = frozenset("three.js node.js next.js vue.js nuxt.js react.js express.js d3.js p5.js chart.js socket.io e.g i.e".split())
_FAILED = re.compile(r"(?i)(\d+)\s+(?:tests?\s+)?(?:failed|failures?|failing|errors?)\b")
_write_lock = threading.Lock()


def targets(request: str) -> tuple[set[str], set[str]]:
    """(file names, folder names) the request mentions, in lower case."""
    text = re.sub(r"\w+://\S+", " ", str(request or "")).replace("\\", "/")
    files = {Path(match).name.lower() for match in _FILE.findall(text)} - _NOT_FILES
    folders = {part.lower() for match in _FOLDER.findall(text) for part in match.split("/")[:-1] if part not in {"", ".", ".."}}
    folders |= {match.split("/")[-1].lower() for match in _FOLDER.findall(text)
                if match.split("/")[-1] and "." not in match.split("/")[-1]}
    return files, folders


def _quiet(method):
    """Record only: a fault here must never reach the turn. It ends this turn's record instead."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        if self.broken:
            return
        try:
            with self._lock:
                method(self, *args, **kwargs)
        except Exception:
            self.broken = True
            logger.debug("The busywork record of this turn stopped", exc_info=True)
    return run


class Recorder:
    """One per turn of the owner's own chats."""

    def __init__(self, request: str) -> None:
        self._lock = threading.Lock()
        self.broken = False
        self.files, self.folders = targets(request)
        self.steps = self.distance = self.longest = 0
        self.closer: Counter[str] = Counter()               # what brought the turn closer, and how often
        self.would: list[dict[str, Any]] = []
        self._made: dict[str, int] = {}                     # new file -> the step it appeared
        self._used: set[str] = set()                        # new files something has mentioned since
        self._changed: set[str] = set()
        self._since_check: Counter[str] = Counter()         # changes to each file since the last check
        self._fewest: Optional[int] = None
        self._failing = False
        self._accepted = self._planned = self._listed = 0
        self._noted_at = 0                                  # the distance at which "note" was recorded
        self._asked = False
        self._calls = 0

    # ── evidence ────────────────────────────────────────────────────────
    @_quiet
    def call(self, args: dict[str, Any], ok: bool, output: str, files: dict[str, str], *, created: Iterable[str] = (),
             check: bool = False, new: bool = False) -> None:
        """One finished call. `files`: the text now in each file it changed; `created`: those that are new in this
        turn; `new`: the stuck check found something new in it."""
        self._calls += 1
        said = json.dumps(args, ensure_ascii=False, default=str)[:MAX_TEXT] if not files else ""
        self._mention(said, ())
        for path, text in files.items():
            self._mention(str(text)[:MAX_TEXT], (path,))
            if len(self._changed) < MAX_FILES:
                self._changed.add(path)
            self._since_check[path] += 1
            if new and self._named(path) and self._since_check[path] <= POLISH:
                self._closer("a file the request names changed")
        for path in created:
            if path not in self._made and len(self._made) < MAX_FILES:
                self._made[path] = self.steps
        if check:
            self._since_check.clear()
            found = [int(n) for n in _FAILED.findall(str(output or "")[-MAX_TEXT:])]
            if found and self._fewest is not None and found[-1] < self._fewest or ok and self._failing:
                self._closer("a check improved")
            if found:
                self._fewest = found[-1] if self._fewest is None else min(self._fewest, found[-1])
            self._failing = not ok

    def _mention(self, text: str, own: Iterable[str]) -> None:
        for path in self._made:
            if path not in self._used and path not in own and text:
                name = Path(path)
                if name.name in text or len(name.stem) >= 4 and re.search(rf"\b{re.escape(name.stem)}\b", text):
                    self._used.add(path)

    def _named(self, path: str) -> bool:
        name = Path(path)
        return name.name.lower() in self.files or any(p.lower() in self.folders for p in name.parts[-6:-1])

    def _names_changed(self) -> list[str]:
        """The names from the request that a changed file bears out. The others stay out of the record: part of a
        password or an address has the shape of a name too."""
        on_disk = {part.lower() for path in self._changed for part in Path(path).parts[-6:]}
        return sorted((self.files | self.folders) & on_disk)[:MAX_NAMES]

    @_quiet
    def owner_spoke(self) -> None:
        self._closer("you said something")

    def _closer(self, why: str) -> None:
        self.closer[why] += 1
        self.distance = self._noted_at = 0
        self._asked = False

    # ── the step ────────────────────────────────────────────────────────
    @_quiet
    def end_step(self, listed: int = 0, accepted: int = 0) -> None:
        """Close a step. `listed`, `accepted`: checklist steps written and finished so far."""
        if not self._calls:
            return
        self._calls = 0
        self.steps += 1
        self.distance += 1
        if listed and not self._planned:
            self._planned = listed
        self._listed = max(self._listed, listed)
        if accepted > self._accepted:
            self._accepted = accepted
            self._closer("a checklist step was finished")
        self.longest = max(self.longest, self.distance)
        signs = self._signs() if self.distance >= LONG else {}
        if len(signs) < SIGNS:
            return
        if not self._noted_at:
            self._record("note", signs)
            self._noted_at = self.distance
        elif not self._asked and self.distance >= self._noted_at + LONG and (self.files or self.folders or self._listed):
            # With no named file and no checklist there is no finish line to point at: only the quiet note.
            self._record("ask", signs)
            self._asked = True

    def _signs(self) -> dict[str, Any]:
        signs: dict[str, Any] = {}
        unused = [p for p, step in self._made.items() if p not in self._used and self.steps - step >= SETTLED]
        if len(unused) >= UNUSED and len(unused) * 2 >= len(self._made):
            signs["unused"] = unused[:MAX_NAMES]
        polished = [p for p, times in self._since_check.items() if times >= POLISH]
        if polished:
            signs["polishing"] = polished[:MAX_NAMES]
        if self.files or self.folders:
            elsewhere = [p for p in sorted(self._changed) if not self._named(p)]
            if len(elsewhere) >= ELSEWHERE and len(elsewhere) * 2 >= len(self._changed):
                signs["elsewhere"] = elsewhere[:MAX_NAMES]
        added = self._listed - self._planned
        if added >= GROWING and added > self._accepted:
            signs["growing"] = [f"{added} added, {self._accepted} finished"]
        return signs

    def _record(self, would: str, signs: dict[str, Any]) -> None:
        self.would.append({"would": would, "step": self.steps, "distance": self.distance, "signs": signs})

    def result(self) -> dict[str, Any]:
        with self._lock:
            return {"steps": self.steps, "longest": self.longest, "closer": dict(self.closer),
                    "new_files": len(self._made), "changed_files": len(self._changed),
                    "names_in_request": len(self.files | self.folders), "named": self._names_changed(),
                    "checklist": [self._planned, self._listed, self._accepted], "would": self.would}


# ── the record ──────────────────────────────────────────────────────────

def folder() -> Path:
    from config import DATA_DIR
    return Path(DATA_DIR) / "lean" / "busywork-record"


def recording(root: Optional[Path] = None) -> bool:
    """On until DAYS days with use are recorded, unless it is switched off."""
    from agent.lean import settings

    if not settings.busywork_record():
        return False
    days = {p.stem for p in (root or folder()).glob("*.jsonl")}
    return time.strftime("%Y-%m-%d") in days or len(days) < DAYS


def start(request: str) -> Optional[Recorder]:
    """A recorder for a turn, or None when nothing is being recorded."""
    try:
        return Recorder(request) if recording() else None
    except Exception:
        logger.debug("The busywork record could not start", exc_info=True)
        return None


def save(recorder: Recorder, *, session_id: str = "", request_id: str = "", ended: str = "", root: Optional[Path] = None) -> None:
    """One line for a finished turn that ran tools. Never raises: a record must not cost the owner a reply."""
    try:
        if recorder.broken or not recorder.steps or not recording(root):
            return
        place = root or folder()
        place.mkdir(parents=True, exist_ok=True)
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": session_id, "request": request_id,
                "ended": ended or "answered", **recorder.result()}
        with _write_lock, open(place / f"{time.strftime('%Y-%m-%d')}.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        logger.debug("Could not save the busywork record", exc_info=True)


def report(root: Optional[Path] = None) -> str:
    """The record in plain words, for deciding whether to build the part that speaks up."""
    days = sorted((root or folder()).glob("*.jsonl"))
    turns = []
    for day in days:
        for raw in day.read_text(encoding="utf-8").splitlines():
            try:
                turns.append(json.loads(raw))
            except ValueError:
                continue
    if not turns:
        return "Nothing recorded yet."
    notes = [t for t in turns if any(w["would"] == "note" for w in t["would"])]
    asks = [t for t in turns if any(w["would"] == "ask" for w in t["would"])]
    long = [t for t in turns if t["longest"] >= LONG]
    out = [f"{len(turns)} turns on {len(days)} of {DAYS} days. {len(long)} went {LONG} or more steps without coming closer "
           f"to the request.", f"It would have reminded the agent in {len(notes)} and asked you in {len(asks)}."]
    for turn in notes:
        out.append(f"\n{turn['at']} · {turn['steps']} steps · ended: {turn['ended']} · chat {turn['session']}")
        for would in turn["would"]:
            signs = "; ".join(f"{name}: {', '.join(Path(str(v)).name for v in values)}" for name, values in would["signs"].items())
            out.append(f"  step {would['step']}, {would['distance']} steps away: would {would['would']} ({signs})")
    return "\n".join(out)


if __name__ == "__main__":
    print(report())
