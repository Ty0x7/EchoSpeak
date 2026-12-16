"""Terminal commands that only print part or all of a file (Refs #348).

The re-read guard (LeanTurn._read_since_write) answers a file_read of lines already shown twice since the file last
changed with what was read and what the file still lacks. In the owner's 11.18.12 session (Qwen4, 32K) the model
went around it with `terminal sed -n 'a,bp' index.html`: 20+ such reads in 36 steps, 0 edits. This module recognizes
those commands so the guard can treat them as the file_read they are.

It is deliberately narrow. A command counts only when every part is a pipeline whose first stage reads files and
whose later stages (if any) only filter lines, joined by `;` or `&&`, with `echo` alone as a separator:
    first stage      sed -n 'A,Bp' F   sed -n 'Ap;Cp' F   sed -n -e 'Ap' -e 'C,$p' F   sed -n '$p' F
                     cat [-n|-b|-s|-A|-E|-T|-v|--]... F...   nl [-ba] F   awk 'NR>=A&&NR<=B' F   awk 'NR==A' F
                     head [-n N|-nN|-N] F   tail [-n N|-nN|-N|-n +K] F
    later stages     the same programs without a file: `| head -50`, `| tail -n 20`, `| cat`, `| sed -n '1,9p'` …
Anything else (a redirection, `||`, `&`, `|&`, a subshell, command or variable substitution, a glob, an option not
listed, another program, a filter given a file) returns None and the command runs as normal.

A pipeline's lines are computed from positions: each stage keeps some positions of the stream it is given. Lines are
numbered as sed numbers them: split on \\n only (LeanTurn checks that file_read numbers them the same way).
"""
from __future__ import annotations

import re
import shlex
from typing import Optional

# A selection of stream positions: ("range", first, last or None for the end) or ("last", n). A stage keeps the
# union of its selections, in stream order.
Spec = tuple[str, int, Optional[int]]
# One pipeline: the files its first stage reads (their lines in order form the stream), then each stage's selection.
Pipeline = tuple[tuple[str, ...], list[list[Spec]]]

WHOLE: list[Spec] = [("range", 1, None)]
_SED_EXPR = re.compile(r"\s*(\d+|\$)(?:\s*,\s*(\d+|\$))?\s*p\s*")
_AWK_PRINT = r"(?:\{\s*print(?:\s+\$0)?\s*;?\s*\})?"
_AWK_RANGE = re.compile(r"\s*NR\s*>=\s*(\d+)\s*&&\s*NR\s*<=\s*(\d+)\s*" + _AWK_PRINT + r"\s*")
_AWK_LINE = re.compile(r"\s*NR\s*==\s*(\d+)\s*" + _AWK_PRINT + r"\s*")
_CAT_OPTIONS = {"-n", "-b", "-s", "-A", "-E", "-T", "-v", "--"}
_SEPARATORS = {";", "&&"}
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


def _sed_script(script: str) -> Optional[list[Spec]]:
    specs: list[Spec] = []
    for expr in script.split(";"):
        if not expr.strip():
            continue
        m = _SED_EXPR.fullmatch(expr)
        if not m:
            return None
        first, last = m.group(1), m.group(2)
        if first == "$":
            if last is not None:
                return None
            specs.append(("last", 1, None))
            continue
        a = int(first)
        b = None if last == "$" else int(last or first)
        if a < 1 or (b is not None and b < a):
            return None
        specs.append(("range", a, b))
    return specs or None


def _stage(words: list[str]) -> Optional[tuple[tuple[str, ...], list[Spec]]]:
    """(files read, the positions kept) for one stage; files is () for a filter. None for anything else."""
    cmd, rest = words[0], list(words[1:])
    if cmd == "sed":
        quiet, scripts = False, []
        while rest and rest[0].startswith("-"):
            option = rest.pop(0)
            if option == "-n":
                quiet = True
            elif option in {"-e", "-ne"} and rest:
                quiet = quiet or option == "-ne"
                scripts.append(rest.pop(0))
            else:
                return None
        if not scripts:
            if not rest:
                return None
            scripts.append(rest.pop(0))
        specs: list[Spec] = []
        for script in scripts:
            found = _sed_script(script)
            if found is None:
                return None
            specs += found
        files = [_file(w) for w in rest]
        if not quiet or len(files) > 1 or any(f is None for f in files):
            return None
        return tuple(f for f in files if f), specs
    if cmd == "cat":
        options = []
        while rest and rest[0] in _CAT_OPTIONS:
            options.append(rest.pop(0))
            if options[-1] == "--":
                break
        files = [_file(w) for w in rest]
        if any(f is None for f in files):
            return None
        return tuple(f for f in files if f), WHOLE
    if cmd == "nl":
        if rest[:1] == ["-ba"]:
            rest = rest[1:]
        elif rest[:2] == ["-b", "a"]:
            rest = rest[2:]
        files = [_file(w) for w in rest]
        if len(files) > 1 or any(f is None for f in files):
            return None
        return tuple(f for f in files if f), WHOLE
    if cmd in {"head", "tail"}:
        n: Optional[int] = 10
        plus = False
        if len(rest) >= 2 and rest[0] == "-n":
            plus = cmd == "tail" and rest[1].startswith("+")
            n, rest = _count(rest[1][1:] if plus else rest[1]), rest[2:]
        elif rest and re.fullmatch(r"-n\d+|-\d+", rest[0]):
            n, rest = _count(rest[0].lstrip("-n")), rest[1:]
        files = [_file(w) for w in rest]
        if n is None or len(files) > 1 or any(f is None for f in files):
            return None
        files_t = tuple(f for f in files if f)
        if cmd == "head":
            return files_t, [("range", 1, n)]
        return files_t, [("range", n, None)] if plus else [("last", n, None)]
    if cmd == "awk":
        if not rest or len(rest) > 2:
            return None
        files = [_file(w) for w in rest[1:]]
        if any(f is None for f in files):
            return None
        files_t = tuple(f for f in files if f)
        if m := _AWK_RANGE.fullmatch(rest[0]):
            first, last = int(m.group(1)), int(m.group(2))
            return (files_t, [("range", first, last)]) if 0 < first <= last else None
        if m := _AWK_LINE.fullmatch(rest[0]):
            first = int(m.group(1))
            return (files_t, [("range", first, first)]) if first > 0 else None
    return None


def _pipeline(stages: list[list[str]]) -> Optional[list[Pipeline]]:
    """[] for a lone echo, one Pipeline for a read, None for anything else."""
    if any(not words for words in stages):
        return None
    if stages[0][0] == "echo":
        return [] if len(stages) == 1 and all("$" not in w for w in stages[0][1:]) else None
    if len(stages) > 1 and stages[0][0] == "cat" and "-s" in stages[0][1:]:
        return None   # squeezing blank lines moves the positions the later stages count
    parsed = [_stage(words) for words in stages]
    if any(p is None for p in parsed):
        return None
    first = parsed[0]
    assert first is not None
    if not first[0] or any(p[0] for p in parsed[1:] if p):
        return None   # the first stage must read files; a later one given a file would ignore its input
    return [(first[0], [p[1] for p in parsed if p])]


def parse(command: str) -> Optional[list[Pipeline]]:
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
    segments: list[list[list[str]]] = [[[]]]
    for token in tokens:
        if token and set(token) <= _PUNCTUATION:
            current = segments[-1]
            if not current[-1] or token not in _SEPARATORS | {"|"}:
                return None
            if token == "|":
                current.append([])
            else:
                segments.append([[]])
            continue
        word = _unquote(token)
        if word is None:
            return None
        segments[-1][-1].append(word)
    if segments[-1] == [[]]:
        if len(segments) == 1 or tokens[-1] != ";":
            return None   # empty, or ends with && or |
        segments.pop()
    reads: list[Pipeline] = []
    for stages in segments:
        found = _pipeline(stages)
        if found is None:
            return None
        reads += found
    return reads or None


def positions(specs: list[Spec], length: int) -> list[int]:
    """The 1-based stream positions a stage keeps, in stream order."""
    keep: set[int] = set()
    for kind, a, b in specs:
        if kind == "last":
            keep.update(range(max(1, length - a + 1), length + 1))
        else:
            keep.update(range(a, min(b if b is not None else length, length) + 1))
    return sorted(keep)


def sed_lines(text: str) -> list[str]:
    """The file's lines as sed numbers them: split on \\n only; a final newline ends the last line."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines
