"""What this request has already shown the model, so a repeated read is answered without re-displaying it (#248).

Owner sessions (27–29 Nov, Bonsai 27B): 61 of 150 reads only re-displayed lines already in the conversation, the
calls that did nothing else cost 29.5% of model time, and every "continue" turn re-opened the previous turn's files.
Rewriting earlier messages to drop the duplicate (#269) broke the prompt cache (8x slower prompt reading on Bonsai's
recurrent cache), so this ledger is append-only: earlier messages are never touched. A new read whose lines are all
still on display, unchanged, gets a short "unchanged, see step N" note in place of the content; a partly new read
shows only the new lines. Content is sent again when the file changed since, or when the earlier copy left the
context (compaction, trimming, shrinking): every displayed line remembers the message that shows it, and that
message must still be in the conversation with the same content.

Covers file_read and plain terminal reads of one file (cat, cat -n, nl, head, tail, sed -n 'a,bp'). A terminal read
counts only when its output is exactly the file's lines, so a filtered or transformed view is never mistaken for one.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import stat as stat_module
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional



def stamp_of(path: str) -> Optional[tuple]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


_CONTENT: dict[str, tuple[tuple, str]] = {}
CONTENT_HASH_LIMIT = 32 * 1024 * 1024


def _read_regular(path: str, limit: int) -> Optional[bytes]:
    """The bytes of a regular file only. A pipe, a device or a socket is never opened for reading (a FIFO would
    block the turn for good, /dev/zero would never end); None for those and for anything unreadable."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    except OSError:
        return None
    try:
        if not stat_module.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks, total = [], 0
        while total <= limit:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
            total += len(chunk)
        return None
    except OSError:
        return None
    finally:
        os.close(fd)


def content_stamp(path: str) -> Optional[tuple]:
    """Who a file's contents are, for the repeat guards: a hash of the bytes, so a touch, a copy over it or a rewrite
    with the same text is not a change, and any edit (also one made through the terminal) is. "Changed" means the
    file's contents changed (the owner's rule). Cached by the file's stat, which only saves the hashing. Only regular
    files are read; anything else has a fixed stamp."""
    key = os.path.realpath(path)
    stat = stamp_of(key)
    if stat is None:
        _CONTENT.pop(key, None)
        return None
    try:
        if not stat_module.S_ISREG(os.stat(key).st_mode):
            return ("special",)
    except OSError:
        return None
    if stat[2] > CONTENT_HASH_LIMIT:
        return ("stat", stat)   # too big to hash on every look: the file's stat stands for it
    cached = _CONTENT.get(key)
    if cached is not None and cached[0] == stat:
        return ("sha", cached[1])
    data = _read_regular(key, CONTENT_HASH_LIMIT)
    if data is None:
        return ("special",)
    digest = hashlib.sha256(data).hexdigest()
    if len(_CONTENT) >= 8192:
        _CONTENT.pop(next(iter(_CONTENT)))
    _CONTENT[key] = (stat, digest)
    return ("sha", digest)


def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=8).hexdigest()


def spans(numbers: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for n in sorted(numbers):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def span_text(numbers: list[int]) -> str:
    return ", ".join(f"{a}" if a == b else f"{a}–{b}" for a, b in spans(numbers))


class ReadLedger:
    def __init__(self) -> None:
        self._files: dict[str, dict[str, Any]] = {}
        self._holders: dict[str, tuple[dict[str, Any], str, str]] = {}  # id -> (message, content digest, label)

    @staticmethod
    def _key(path: str) -> str:
        return os.path.realpath(path)

    def forget(self, path: str = "") -> None:
        if path:
            path = self._key(path)
            self._files.pop(path, None)
        else:
            self._files.clear()

    def attach(self, holder: str, message: dict[str, Any], label: str) -> None:
        """The message that now shows lines registered under ``holder``."""
        self._holders[holder] = (message, _digest(str(message.get("content") or "")), label)

    def _intact(self, holder: str, messages: list[dict[str, Any]]) -> bool:
        entry = self._holders.get(holder)
        if entry is None:
            return False
        message, digest, _ = entry
        return any(m is message for m in messages) and _digest(str(message.get("content") or "")) == digest

    def register(self, path: str, stamp: Optional[tuple], numbered: list[tuple[int, str]], holder: str) -> None:
        path = self._key(path)
        if stamp is None:
            self._files.pop(path, None)
            return
        entry = self._files.get(path)
        if entry is None or entry["stamp"] != stamp:
            entry = self._files[path] = {"stamp": stamp, "lines": {}}
        for number, line in numbered:
            entry["lines"][number] = (_digest(line), holder)

    def shown(self, path: str, stamp: Optional[tuple], numbered: list[tuple[int, str]],
              messages: list[dict[str, Any]]) -> tuple[list[int], list[str]]:
        """(line numbers of ``numbered`` still on display unchanged, labels of the messages showing them)."""
        entry = self._files.get(self._key(path))
        if stamp is None or entry is None or entry["stamp"] != stamp:
            return [], []
        found, labels = [], []
        intact: dict[str, bool] = {}
        for number, line in numbered:
            seen = entry["lines"].get(number)
            if seen and seen[1] not in intact:
                intact[seen[1]] = self._intact(seen[1], messages)
            if seen and seen[0] == _digest(line) and intact[seen[1]]:
                found.append(number)
                label = self._holders[seen[1]][2]
                if label not in labels:
                    labels.append(label)
        return found, labels


# ── terminal reads ─────────────────────────────────────────────────────────
_READERS = {"cat", "nl", "head", "tail", "sed"}


def terminal_read(command: str) -> Optional[tuple[str, str, int, int]]:
    """(program, file, first, last) for a command that only displays lines of one file, else None.

    first/last are 1-based and inclusive; last = 0 means "to the end", first < 0 means "the last -first lines".
    """
    text = str(command or "").strip()
    match = re.match(r"""^cd\s+("[^"]+"|'[^']+'|[^\s;&|]+)\s*&&\s*""", text)
    if match:
        text = text[match.end():]
    if re.search(r"[|;&<>`$]", text):
        return None
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    if not words or words[0].rsplit("/", 1)[-1] not in _READERS:
        return None
    program, args = words[0].rsplit("/", 1)[-1], words[1:]
    files = [a for a in args if not a.startswith("-") and not re.fullmatch(r"\+?\d+|\d+(,\d+)?p", a)]
    if len(files) != 1:
        return None
    flags = [a for a in args if a not in files]
    if program == "cat":
        return (program, files[0], 1, 0) if set(flags) <= {"-n"} else None
    if program == "nl":
        return (program, files[0], 1, 0) if not flags or flags == ["-ba"] else None
    if program == "sed":
        script = " ".join(flags)
        m = re.fullmatch(r"-n\s+'?(\d+)(?:,(\d+))?p'?", script)
        if not m:
            return None
        first = int(m.group(1))
        return program, files[0], first, int(m.group(2) or first)
    m = re.fullmatch(r"(?:-n\s*(\d+)|-(\d+))?", " ".join(flags))
    if not m:
        return None
    n = int(m.group(1) or m.group(2) or 10)
    return (program, files[0], 1, n) if program == "head" else (program, files[0], -n, 0)


def terminal_lines(program: str, body: str, file_lines: list[str], first: int, last: int) -> Optional[list[tuple[int, str]]]:
    """The numbered file lines the output shows, when the output is exactly them (in this reader's format)."""
    total = len(file_lines)
    if first < 0:
        first, last = max(1, total + first + 1), total
    last = total if last == 0 else min(last, total)
    if first < 1 or first > max(total, 1):
        return None
    wanted = [(n, file_lines[n - 1]) for n in range(first, last + 1)]
    shown = body.rstrip("\n").split("\n") if body.strip() else []
    if len(shown) != len(wanted):
        return None
    for (number, line), out in zip(wanted, shown):
        if program in ("cat", "nl") and re.match(r"^\s*\d+\t", out):
            if not re.fullmatch(rf"\s*{number}\t" + re.escape(line), out):
                return None
        elif out != line:
            return None
    return wanted


def read_terminal(command: str, output: str, cwd: str,
                  resolve: Callable[[str], Optional[Path]]) -> Optional[tuple[str, list[tuple[int, str]]]]:
    """(absolute path, numbered lines) when a terminal result is a plain read of one file the policy lets EchoSpeak
    read; None otherwise. ``output`` is the tool result: a "[ok · …]" header line, then the command's output."""
    parsed = terminal_read(command)
    if parsed is None or not output.startswith("[ok"):
        return None
    program, name, first, last = parsed
    candidate = name if os.path.isabs(name) else os.path.join(cwd, name)
    target = resolve(candidate)
    if target is None or not target.is_file():
        return None
    try:
        file_lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    body = output.split("\n", 1)[1] if "\n" in output else ""
    lines = terminal_lines(program, body, file_lines, first, last)
    return (str(target), lines) if lines else None


_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "target", ".cache",
              ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".vscode", "coverage"}
TREE_FILE_LIMIT = 4000
TREE_BYTES_LIMIT = 16 * 1024 * 1024   # most bytes hashed in one call; past it a file's stat stands for it
TREE_FILE_BYTES = 1024 * 1024


def _entry_stamp(path: str, budget: list) -> str:
    """One project entry, by lstat: a symlink is its link text (never followed), a pipe, device or socket is
    skipped, a regular file is its content hash (within the call's byte budget)."""
    try:
        st = os.lstat(path)
    except OSError:
        return "gone"
    if stat_module.S_ISLNK(st.st_mode):
        try:
            return "link:" + os.readlink(path)
        except OSError:
            return "link"
    if not stat_module.S_ISREG(st.st_mode):
        return "special"
    if st.st_size > TREE_FILE_BYTES or st.st_size > budget[0]:
        return f"stat:{st.st_size}:{st.st_mtime_ns}"
    budget[0] -= st.st_size
    data = _read_regular(path, TREE_FILE_BYTES)
    return "sha:" + hashlib.sha256(data).hexdigest() if data is not None else "special"


def _git_paths(base: str) -> Optional[tuple[bytes, list[str]]]:
    """(porcelain output, changed and untracked paths) from git, or None when this is not a readable git work tree.
    No repository hooks or fsmonitor commands are run."""
    if not os.path.exists(os.path.join(base, ".git")):
        return None
    flags = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", base]
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        status = subprocess.run(["git", *flags, "status", "--porcelain", "-z", "--untracked-files=all"],
                                capture_output=True, timeout=10, env=env, stdin=subprocess.DEVNULL)
        head = subprocess.run(["git", *flags, "rev-parse", "HEAD"], capture_output=True, timeout=10, env=env,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if status.returncode != 0:
        return None
    paths = []
    for token in status.stdout.split(b"\0"):
        text = token.decode("utf-8", "replace")
        if text:
            paths.append(text[3:] if len(text) > 3 and text[2] == " " else text)
    return status.stdout + head.stdout, paths


def tree_state(root: str) -> tuple[Optional[str], bool]:
    """(digest, truncated) of the contents of the project's files, however they were changed (file tools, `sed -i`,
    a formatter, a script). A write that leaves the bytes as they were is no change. In a git work tree only what git
    reports as changed or untracked is hashed (respecting .gitignore), so big projects are cheap; other folders are
    walked up to a file limit, leaving out folders that tools and caches churn. Only regular files are read.
    `truncated` says some files were not looked at; (None, True) when the folder can't be read."""
    base = str(root)
    if not os.path.isdir(base):
        return None, True
    digest, budget, truncated = hashlib.sha256(), [TREE_BYTES_LIMIT], False
    found = _git_paths(base)
    if found is not None:
        raw, paths = found
        digest.update(raw)
        if len(paths) > 500:
            paths, truncated = paths[:500], True
        for rel in sorted(paths):
            digest.update(f"{rel}\0{_entry_stamp(os.path.join(base, rel), budget)}\0".encode("utf-8", "replace"))
        return digest.hexdigest(), truncated
    seen = 0
    for folder, names, files in os.walk(base):
        names[:] = sorted(n for n in names if n not in _SKIP_DIRS)
        for name in sorted(files):
            if name.endswith((".pyc", ".log")):
                continue
            seen += 1
            if seen > TREE_FILE_LIMIT:
                return digest.hexdigest(), True
            path = os.path.join(folder, name)
            digest.update(f"{os.path.relpath(path, base)}\0{_entry_stamp(path, budget)}\0".encode("utf-8", "replace"))
    return digest.hexdigest(), truncated
