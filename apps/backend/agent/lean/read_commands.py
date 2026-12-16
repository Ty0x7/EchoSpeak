"""Terminal commands that only print part or all of a file (Refs #348).

The re-read guard (LeanTurn._read_since_write) answers a file_read of lines already shown twice since the file last
changed with what was read and what the file still lacks. In the owner's 11.18.12 session (Qwen4, 32K) the model
went around it with `terminal sed -n 'a,bp' index.html`: 20+ such reads in 36 steps, 0 edits. This module recognizes
those commands so the guard can treat them as the file_read they are.

It is deliberately narrow. A command counts only when EVERY part is one of:
    sed -n 'A,Bp' F   sed -n 'Ap' F   sed -n 'A,$p' F
    cat F...          cat -n F...     nl F   nl -ba F
    head F   head -n N F   head -nN F   head -N F
    tail F   tail -n N F   tail -nN F   tail -N F   tail -n +K F
    awk 'NR>=A&&NR<=B' F   awk 'NR==A' F   (optionally followed by {print} or {print $0})
    echo ...                                   (a separator; reads nothing)
joined by `;` or `&&`. Anything else (a pipe, a redirection, `||`, `&`, a subshell, command or variable substitution,
a glob, an option not listed, another program) returns None and the command runs as normal.
"""
from __future__ import annotations

import re
import shlex
from typing import Optional

# One read: (file as written, first line, last line). first/last are 1-based; last None = to the end. A negative
# first means "the last N lines" (tail): -N.
Read = tuple[str, int, Optional[int]]

_SED = re.compile(r"(\d+)(?:,(\d+|\$))?p")
_AWK_PRINT = r"(?:\{\s*print(?:\s+\$0)?\s*;?\s*\})?"
_AWK_RANGE = re.compile(r"\s*NR\s*>=\s*(\d+)\s*&&\s*NR\s*<=\s*(\d+)\s*" + _AWK_PRINT + r"\s*")
_AWK_LINE = re.compile(r"\s*NR\s*==\s*(\d+)\s*" + _AWK_PRINT + r"\s*")
_OPERATORS = {";", "&&"}
_PUNCTUATION = set(";&|<>()")
_UNSAFE_FILE = set("*?[]{}~$`\\!#")


def _unquote(token: str) -> Optional[str]:
    """The word without its outer quotes; None for anything a shell would read differently (partial or escaped
    quotes, an unclosed quote)."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        inner = token[1:-1]
        if token[0] == '"' and any(c in inner for c in '$`\\"'):
            return None
        return inner if "'" not in inner or token[0] == '"' else None
    if any(c in token for c in "'\"\\"):
        return None
    return token


def _file(word: str) -> Optional[str]:
    if not word or word.startswith("-") or any(c in _UNSAFE_FILE for c in word):
        return None
    return word


def _count(word: str) -> Optional[int]:
    return int(word) if word.isdigit() and int(word) > 0 else None


def _segment(words: list[str]) -> Optional[list[Read]]:
    """The reads of one simple command, [] for echo, None when it is anything else."""
    if not words:
        return None
    cmd, rest = words[0], words[1:]
    if cmd == "echo":
        return [] if all("$" not in w for w in rest) else None
    if cmd == "sed":
        if len(rest) != 3 or rest[0] != "-n" or not (m := _SED.fullmatch(rest[1])) or not (f := _file(rest[2])):
            return None
        first = int(m.group(1))
        last = None if m.group(2) == "$" else int(m.group(2) or first)
        return [(f, first, last)] if first > 0 and (last is None or last >= first) else None
    if cmd in {"cat", "nl"}:
        options = {"cat": [["-n"]], "nl": [["-ba"], ["-b", "a"]]}[cmd]
        for option in options:
            if rest[:len(option)] == option:
                rest = rest[len(option):]
                break
        files = [_file(w) for w in rest]
        if not files or any(f is None for f in files) or (cmd == "nl" and len(files) != 1):
            return None
        return [(f, 1, None) for f in files if f]
    if cmd in {"head", "tail"}:
        n: Optional[int] = 10
        plus = False
        if len(rest) == 3 and rest[0] == "-n":
            plus = cmd == "tail" and rest[1].startswith("+")
            n, rest = _count(rest[1][1:] if plus else rest[1]), rest[2:]
        elif len(rest) == 2 and re.fullmatch(r"-n\d+|-\d+", rest[0]):
            n, rest = _count(rest[0].lstrip("-n")), rest[1:]
        if n is None or len(rest) != 1 or not (f := _file(rest[0])):
            return None
        if cmd == "head":
            return [(f, 1, n)]
        return [(f, n, None)] if plus else [(f, -n, None)]
    if cmd == "awk":
        if len(rest) != 2 or not (f := _file(rest[1])):
            return None
        if m := _AWK_RANGE.fullmatch(rest[0]):
            first, last = int(m.group(1)), int(m.group(2))
            return [(f, first, last)] if 0 < first <= last else None
        if m := _AWK_LINE.fullmatch(rest[0]):
            first = int(m.group(1))
            return [(f, first, first)] if first > 0 else None
    return None


def parse(command: str) -> Optional[list[Read]]:
    """Every read in `command` when all of it only prints files (see the module docstring), else None."""
    command = str(command or "").strip()
    if not command or any(c in command for c in "`\n\r") or "$(" in command or "${" in command:
        return None
    try:
        lexer = shlex.shlex(command, posix=False, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:  # an unclosed quote
        return None
    reads: list[Read] = []
    segment: list[str] = []
    segments: list[list[str]] = []
    for token in tokens:
        if token and set(token) <= _PUNCTUATION:
            if token not in _OPERATORS or not segment:
                return None
            segments.append(segment)
            segment = []
            continue
        word = _unquote(token)
        if word is None:
            return None
        segment.append(word)
    if segment:
        segments.append(segment)
    elif tokens and tokens[-1] != ";":
        return None   # ends with && and nothing after it
    for words in segments:
        found = _segment(words)
        if found is None:
            return None
        reads += found
    return reads or None
