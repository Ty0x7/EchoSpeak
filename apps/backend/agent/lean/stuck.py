"""Is a long turn working, or stuck? (Replaces the token, time and step ceilings on the owner's own chats.)

A ceiling can't tell a long task from a loop: it cut off turns that were doing the right thing. This judges each step by
what it brought, from the tools' own results and never from what the model says about itself. A step is progress when at
least one of its calls did one of these:

- changed a file in a new way: lines the file has not had in this request, compared with numbers, quoted text, spacing
  and comments masked. Rewording a line the agent itself wrote is churn, not a change. Two kinds of real work look the
  same every time once masked, so they are judged by the exact lines instead. Replacing a line that was there when the
  request first touched the file counts, once for each such line: a translation, a renumbering, one setting changed in
  many places. A line added on top counts when its words are new, or when its numbers are more than a counter: a row of
  a table does, "debug 17" after "debug 16" does not. Any line counts once above each line that was there, such as the
  same comment above every function. While the same failing check keeps coming back unchanged
  (SAME_FAILURES times), more edits to the files already tried stop counting;
- moved a check: fewer failures or more passes than the best so far, or output not seen before;
- showed something new: output lines not seen before in this request. A call that is a small variation of earlier calls
  must bring mostly new lines; the same lines under another query, offset or flag bring none;
- finished a checklist step the harness accepted, or followed a new instruction from the owner.

Waiting on a running process is neither progress nor a lack of it: it never stops a turn, and the agent is told after
every WAIT_NOTE checks in a row that showed nothing new. A server never ends, so checking on one does not excuse
another call of the same step that brought nothing, and neither does a sleep. A call that was not run (the same one again, arguments nobody
can read) or that only updates the checklist is a step without progress. A call the owner stopped, or a question they
left unanswered, says nothing about the agent and is not counted. A turn is stuck after STOP_AT steps in a row without
progress (LOOKUP_STOP while it only looks things up: that ends in an answer), or when a window of WINDOW steps held
fewer than WINDOW_MIN of them. The agent is told at each of NOTE_AT, with the evidence, so it can change course first:
in a private replay of recorded turns one circled for 26 steps, then made the fix, so the stop is set above that. There is no total: a turn that keeps progressing is never stopped here.

What it can't see: work that is new every time but pointless (reading ever more unrelated pages, or adding real but
unneeded code). That needs judgement about the goal, not evidence about repetition. Nor that a number tuned over and
over is paying off: nothing says which way a printed measurement should move, so that still counts as churn.
"""
from __future__ import annotations

import hashlib
import re
import shlex
import threading
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Optional

from agent.lean import repeat_guard

NOTE_AT = (8, 18)       # steps in a row without progress: tell the agent
STOP_AT = 30            # ... and then stop
LOOKUP_STOP = 12        # a turn that only looks things up: it ends in an answer from what it found
WINDOW, WINDOW_MIN = 60, 6
WAIT_NOTE = 10          # checks in a row on something still running, with nothing new: tell the agent
SAME_FAILURES = 4       # the same failing result this often: more edits to the same files don't count until it moves
VARIATION = 0.6         # word overlap with an earlier call that makes a call "a small variation" of it
VARIATIONS = 3          # this many earlier look-alikes before a variation has to bring mostly new lines
NEW_SHARE, VARIATION_SHARE = 0.1, 0.5
THEIRS, ABOVE = 2, 1    # marks in _File.theirs
MAX_TEXT = 200_000      # characters of one output or file looked at
MAX_CALLS = 400         # earlier calls remembered for look-alikes

_STRING = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`[^`\n]*`")
_COMMENT = re.compile(r"^\s*(?:#(?!!|include|define|if|endif|pragma)|//|/\*|\*(?:\s|/|$)|<!--|--\s|;;)|^\s*(?:\"\"\"|''')")
_TRAILING = re.compile(r"\s+(?:#|//)\s.*$")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# A time of day with its date, or an epoch.
_CLOCK = re.compile(r"(?<!\d)(?:\d{4}-\d\d-\d\d[T ]?)?\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?(?!\d)|\b1[5-9]\d{8}(?:\d{3})?\b")
_WORD = re.compile(r"[A-Za-z_]{2,}|\d+")
_PROSE = (".md", ".txt", ".rst", ".adoc", ".tex", ".csv", ".json", ".yaml", ".yml", ".toml", ".ini")
_FAILED = re.compile(r"(?i)(\d+)\s+(?:tests?\s+)?(?:failed|failures?|failing|errors?)\b|\b(?:failed|failures|errors)\s*[=:]\s*(\d+)")
_PASSED = re.compile(r"(?i)(\d+)\s+(?:tests?\s+)?(?:passed|passing)\b|\bpassed\s*[=:]\s*(\d+)")
_ONLY_SAYS = re.compile(r"(?i)^\s*(?:(?:echo|printf|true|:|sleep|date)\b[^|;&<>]*(?:&&|;|$)\s*)+$")
_SECONDS = re.compile(r"(\d+(?:\.\d+)?)([smh]?)")
_NO_FILE = re.compile(r"\s(?:[12]?>>?|&>)\s*/dev/null(?=\s|$|[;&|])|\s2>&1(?=\s|$|[;&|])")   # output thrown away or joined
_LOOKS = frozenset("cat cd cut du echo egrep fgrep grep head jq ls nl pgrep printf ps pwd sleep stat tail test tr true wc [".split())
_CURL_FLAGS = re.compile(r"-[sSfLIikv]+|--(?:silent|show-error|fail|location|head|include|insecure|verbose)")


def _only_looks(words: list[str]) -> bool:
    """One simple command that shows something and can't write a file, send anything or start another program."""
    name, rest = words[0], words[1:]
    if name == "date":
        return all(word.startswith("+") for word in rest)
    if name == "sed":
        return (len(rest) > 1 and rest[0] == "-n" and bool(re.fullmatch(r"[\d$]+(?:,[\d$]+)?p", rest[1]))
                and not any(word.startswith("-") for word in rest[2:]))
    if name == "tail" and any(re.match(r"-[a-z]*f|--(?:follow|retry)", word, re.I) for word in rest):
        return False                                # it never ends, so each one would stay behind in the background
    if name != "curl":
        return name in _LOOKS
    if any("$" in word for word in rest):           # it could hold more options
        return False
    words, urls = iter(rest), 0
    for word in words:                              # a plain GET: every option is one of these, or it isn't one
        if word in {"-m", "--max-time", "--connect-timeout"}:
            if not _SECONDS.fullmatch(next(words, "")):
                return False
        elif word in {"-o", "--output"}:
            if next(words, "") != "/dev/null":
                return False
        elif word in {"-w", "--write-out"}:
            if re.match(r"@|.*%output", next(words, "@"), re.S):
                return False
        elif re.match(r"(?i)https?://|(?:localhost|127\.0\.0\.1)\b", word):
            urls += 1
        elif not _CURL_FLAGS.fullmatch(word):
            return False
    return urls > 0


def sleeps_then_looks(command: str) -> bool:
    """A command that waits a second or more and then at most looks: `sleep 60`, `sleep 30 && tail build.log`. It may run
    as often as the agent likes, so anything not known to be harmless is not one of these."""
    text = str(command or "")
    if any(mark in text for mark in ("`", "$(", "${", "$'", "#", "\r")):    # runs something, or shlex reads it differently
        return False
    lexer = shlex.shlex(_NO_FILE.sub(" ", text.replace("\n", " ; ")), posix=True, punctuation_chars=";&|<>()")
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        words = list(lexer)
    except ValueError:                              # an unclosed quote
        return False
    parts: list[list[str]] = [[]]
    joins: list[str] = []
    for word in words:
        if word and set(word) <= set(";&|<>()"):
            if word not in {";", "&&", "||", "|"}:
                return False
            joins.append(word)
            parts.append([])
        else:
            parts[-1].append(word)
    if parts and not parts[-1] and joins and joins[-1] == ";":
        parts.pop()
    if not all(parts):
        return False
    first = next((at for at, part in enumerate(parts) if part[0] != "cd"), 0)
    wait = _SECONDS.fullmatch(parts[first][1]) if parts[first][0] == "sleep" and len(parts[first]) == 2 else None
    if wait is None or float(wait[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[wait[2]] < 1:
        return False
    return not set(joins[:first + 1]) - {";", "&&"} and all(_only_looks(part) for part in parts)


def _count(pattern: re.Pattern, text: str) -> Optional[int]:
    found = [int(a or b) for a, b in pattern.findall(text)]
    return found[-1] if found else None         # the last count is the run's summary line


def shape(line: str, prose: bool = False) -> str:
    """A file line without what a useless edit varies: spacing, numbers, quoted text and comments. '' when that is all."""
    if not prose:
        if _COMMENT.match(line):
            return ""
        line = _TRAILING.sub("", _STRING.sub("''", line))
    text = "".join(_NUMBER.sub("0", line).split()).lower()
    return text if re.search(r"\w", text) else ""


def _key(line: str) -> str:
    """A file line as written, without its spacing and the comma after a row."""
    return " ".join(line.split()).rstrip(" ,;")


def _exact(line: str, prose: bool = False) -> str:
    """The same without a comment. '' for a line that says nothing else."""
    if not prose:
        if _COMMENT.match(line):
            return ""
        if comment := _TRAILING.search(_STRING.sub(lambda s: "'" * len(s.group()), line)):
            line = line[:comment.start()]
    return _key(line) if re.search(r"\w", line) else ""


def _lines(text: str) -> set[str]:
    """An output's lines, with times, ids, ports and counts masked, as identities."""
    out = set()
    for raw in str(text or "")[:MAX_TEXT].splitlines():
        line = _NUMBER.sub("0", re.sub(r"^\s*\d+[|:]\s?", "", repeat_guard.normalise(raw)))
        if len(line) >= 3 and re.search(r"\w", line) and not line.startswith("[EchoSpeak"):
            out.add(hashlib.sha1(line.lower().encode("utf-8", "replace")).hexdigest())     # the whole line: long ones differ late
    return out


@dataclass
class _File:
    lines: Counter = field(default_factory=Counter)     # its shapes after the last change seen
    ever: set[str] = field(default_factory=set)         # every shape it has had in this request
    own: set[str] = field(default_factory=set)          # shapes the agent added in this request
    keys: list[str] = field(default_factory=list)       # its lines as written, after the last change seen
    # ... and which of them were there at the first change seen: THEIRS, ABOVE once a line was put above it, or 0.
    theirs: list[int] = field(default_factory=list)
    texts: set[str] = field(default_factory=set)        # every line as written it has had in this request
    most: int = 0                                       # the most lines of the agent's own it has held at once
    # A line without its numbers -> the numbers of the last such line, and how far each had moved from the one before.
    rows: dict[str, tuple[list[float], list[float]]] = field(default_factory=dict)

    def carry(self, keys: list[str], cut: bool) -> tuple[int, list[int]]:
        """Take over the file's new lines. Returns how many lines that were there before the agent have gone or got
        their first line above them, and where the lines are that this change added. `cut`: only the start of the file
        was read, so what left or appeared at its end says nothing."""
        old, theirs = self.keys, self.theirs
        head = 0
        while head < min(len(old), len(keys)) and old[head] == keys[head]:
            head += 1
        tail = 0
        while tail < min(len(old), len(keys)) - head and old[-1 - tail] == keys[-1 - tail]:
            tail += 1
        middle, new = old[head:len(old) - tail], keys[head:len(keys) - tail]
        left: dict[str, list[int]] = {}
        for key, before in zip(middle, theirs[head:]):
            if before:
                left.setdefault(key, []).append(before)
        stayed = Counter(middle)
        kept, added = [], []
        for at, key in enumerate(new, head):
            kept.append(left[key].pop(0) if left.get(key) else 0)
            if stayed[key] > 0:
                stayed[key] -= 1
            else:
                added.append(at)
        if cut:
            for key in reversed(middle):
                if not left.get(key):
                    break
                left[key].pop()
            known = set(middle)
            for at in range(len(new) - 1, -1, -1):
                if new[at] in known:
                    break
                kept[at] = ABOVE
                added.pop()                             # it is the last one
        self.keys, self.theirs = keys, theirs[:head] + kept + theirs[len(old) - tail:]
        done = sum(len(gone) for key, gone in left.items() if re.search(r"\w", key))
        for at in added:
            if at + 1 < len(keys) and self.theirs[at + 1] == THEIRS:
                self.theirs[at + 1] = ABOVE
                done += bool(re.search(r"\w", keys[at]))
        return done, added

    def says_more(self, texts: list[str]) -> bool:
        """Whether the lines one change added are more than the last ones counted on: new words, numbers that move apart
        (a row of data), or one number that doesn't move at a steady pace. Remembers them for the next time."""
        words, irregular, moved = False, False, set()
        for text in texts:
            text = _CLOCK.sub("", text)
            numbers = [float(n) for n in _NUMBER.findall(text)]
            row = _NUMBER.sub("0", text)
            last, pace = self.rows.get(row, ([], []))
            step = [round(b - a, 6) for a, b in zip(last, numbers)]
            words = words or row not in self.rows
            irregular = irregular or (any(step) and step != pace)
            moved |= {by for by in step if by}
            self.rows[row] = (numbers, step)
        return words or irregular or len(moved) > 1


class Progress:
    """The turn's evidence of progress. `call` after every tool call, `end_step` after every step."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: dict[str, _File] = {}
        self._seen: set[str] = set()     # digests of output lines
        self._calls: deque[tuple[str, frozenset[str]]] = deque(maxlen=MAX_CALLS)
        self._quiet_done: set[str] = set()
        self._failure, self._failures = "", 0
        self._fewest_failed: Optional[int] = None
        self._most_passed: Optional[int] = None
        self._step_good = self._step_waiting = self._step_ends = self._step_idle = False
        self._step_calls = 0
        self._why: deque[str] = deque(maxlen=STOP_AT)
        self._window: deque[bool] = deque(maxlen=WINDOW)
        self.idle = 0                   # steps in a row without progress
        self.waits = 0                  # steps that only waited since the last progress
        self.last = ""                  # the step just closed: "progress", "waiting", "idle" or "" (it ran nothing)
        self.steps = self.useful = 0

    # ── evidence ────────────────────────────────────────────────────────
    def call(self, name: str, args: dict[str, Any], ok: bool, output: str, *, files: Optional[dict[str, str]] = None,
             check: bool = False, refused: bool = False, waiting: bool = False, tree_changed: bool = False,
             skipped: str = "", ends: bool = False) -> bool:
        """Judge one finished call. `files`: the text now in each file it changed. `check`: it ran a command.
        `tree_changed`: the project's files differ from before it (a command that edits files says so nowhere else).
        `skipped`: it brought nothing because it was not run or is bookkeeping, and this says so to the owner.
        `ends`: what a waiting call waits for is a job that will end, not a server."""
        with self._lock:
            self._step_calls += 1
            good, why = (False, skipped) if skipped else self._judge(
                name, args, ok, str(output or ""), files or {}, check, refused, tree_changed)
            if waiting and not refused and not good:
                self._step_waiting, self._step_ends = True, self._step_ends or ends
            elif not good:
                self._step_idle = True
                self._why.append(why)
            self._step_good = self._step_good or good
            return good

    def _judge(self, name: str, args: dict[str, Any], ok: bool, output: str, files: dict[str, str], check: bool,
               refused: bool, tree_changed: bool) -> tuple[bool, str]:
        if refused:
            return False, "calls that were refused"
        # Every file is recorded, whatever the verdict.
        changed = [self._changed(path, text) for path, text in files.items()]
        moved = self._check_moved(output, ok) if check else False
        if any(changed):
            return True, ""
        words = frozenset(w.lower() for w in _WORD.findall(" ".join(str(v)[:2000] for v in args.values())))
        alike = sum(1 for tool, other in self._calls if tool == name and words and
                    len(words & other) / len(words | other) >= VARIATION)
        self._calls.append((name, words))
        if moved or (tree_changed and alike < VARIATIONS and self._failures < SAME_FAILURES):
            return True, ""
        if files and not check:
            return False, ("edits while the same check keeps failing the same way" if self._failures >= SAME_FAILURES
                           else "edits that put back or reword what was already there")
        command = str(args.get("command") or args.get("cmd") or "")
        if check and _ONLY_SAYS.match(command):
            return False, "commands that only print or wait"
        lines = _lines(output)
        new = lines - self._seen
        self._seen |= lines
        if not lines:
            # Silent success (mkdir, git add): the first of its kind only.
            kind = name + ":" + shape(command or " ".join(str(v) for v in args.values()))
            if ok and kind not in self._quiet_done:
                self._quiet_done.add(kind)
                return True, ""
            return False, "repeated calls that returned nothing"
        share = len(new) / len(lines)
        if new and share >= (VARIATION_SHARE if alike >= VARIATIONS else NEW_SHARE):
            return True, ""
        return False, ("small variations of the same call that brought back what was already seen" if alike >= VARIATIONS
                       else "results that were already seen")

    def _changed(self, path: str, text: str) -> bool:
        prose = path.lower().endswith(_PROSE)
        written = str(text or "")[:MAX_TEXT].splitlines()
        now = Counter(s for s in (shape(line, prose) for line in written) if s)
        written = [line for line in written if line.strip()]
        keys, cut = [_key(line) for line in written], len(text or "") >= MAX_TEXT
        record = self._files.get(path)
        if record is None:
            record = self._files[path] = _File(now, set(now), set(), keys, [THEIRS] * len(keys))
            texts = [t for t in (_exact(line, prose) for line in written) if t]
            record.texts.update(texts)
            record.says_more(texts)
            return True                                     # the first change to a file in this request
        added, removed = now - record.lines, record.lines - now
        fresh = [s for s in added if s not in record.ever]
        churn = bool(removed) and all(s in record.own for s in removed)
        record.lines = now
        record.ever |= set(now)
        record.own |= set(added)                            # also a line it took out and put back
        done, added_at = record.carry(keys, cut)
        exact = [_exact(line, prose) for line in written]
        own = {t for t, before in zip(exact, record.theirs) if t and not before}
        more = record.says_more([exact[at] for at in added_at if exact[at]]) and not own <= record.texts \
            and len(own) > record.most                      # on top, not in place of another of its own
        record.texts |= own
        record.most = max(len(own), record.most)
        if self._failures >= SAME_FAILURES:
            return False
        if done or more:
            return True
        if cut or not (fresh or removed):                   # cut: what a line pushed out at the end is no change
            return False
        if churn:                                           # rewording its own lines: only real growth counts
            return len(fresh) - sum(removed.values()) >= 3
        return bool(fresh) or (bool(removed) and not added)  # removing lines it did not write is a change

    def _check_moved(self, output: str, ok: bool) -> bool:
        """Whether a run's result is better than the best so far. Also keeps count of the same failure coming back."""
        text = output[-MAX_TEXT:]
        failed, passed = _count(_FAILED, text), _count(_PASSED, text)
        better = False
        if failed is not None or passed is not None:
            failed_now = failed or 0
            if self._fewest_failed is not None and failed_now < self._fewest_failed:
                better = True
            if self._most_passed is not None and (passed or 0) > self._most_passed:
                better = True
            self._fewest_failed = failed_now if self._fewest_failed is None else min(self._fewest_failed, failed_now)
            self._most_passed = (passed or 0) if self._most_passed is None else max(self._most_passed, passed or 0)
        if ok or better:
            self._failure, self._failures = "", 0
        else:
            result = "\n".join(sorted(_lines(text)))
            same = bool(result) and result == self._failure
            self._failures = self._failures + 1 if same else 1
            self._failure = result
        return better

    def moved(self) -> None:
        """An accepted checklist step."""
        with self._lock:
            self._step_good = True

    def fresh_start(self) -> None:
        """A new instruction from the owner: what came before no longer counts against the turn."""
        with self._lock:
            self.idle = self.waits = 0
            self._window.clear()
            self._why.clear()

    # ── verdict ─────────────────────────────────────────────────────────
    def end_step(self, lookup: bool = False) -> str:
        """Close the step. "stuck", "note" (at each of NOTE_AT) or "". `lookup`: the turn has only looked things up."""
        with self._lock:
            good, calls = self._step_good, self._step_calls
            waiting = self._step_waiting and (self._step_ends or not self._step_idle)
            self._step_good = self._step_waiting = self._step_ends = self._step_idle = False
            self._step_calls = 0
            self.last = "progress" if good else "waiting" if waiting else "idle" if calls else ""
            if not calls and not good:
                return ""
            self.steps += 1
            if waiting and not good:
                self.waits += 1
                return ""
            self._window.append(good)
            if good:
                self.idle = self.waits = 0
                self.useful += 1
                self._why.clear()
            else:
                self.idle += 1
            thin = len(self._window) == WINDOW and sum(self._window) < WINDOW_MIN
            if self.idle >= (LOOKUP_STOP if lookup else STOP_AT) or (thin and self.idle):
                return "stuck"
            return "note" if not good and self.idle in NOTE_AT else ""

    def reason(self) -> str:
        """What the steps without progress were, for the agent and the owner."""
        with self._lock:
            common = [why for why, _ in Counter(w for w in self._why if w).most_common(2)]
        return " and ".join(common) or "steps that brought nothing new"


def summary(progress: Progress) -> str:
    if progress.idle < LOOKUP_STOP and progress.steps >= WINDOW:
        return f"almost none of the last {WINDOW} steps made progress: mostly {progress.reason()}"
    return f"the last {progress.idle} steps made no progress: {progress.reason()}"
