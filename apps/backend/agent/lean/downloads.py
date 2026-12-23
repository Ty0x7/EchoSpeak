"""Files in the owner's Downloads folder count as outside text; project files don't (owner decision, #357).

What a browser or a mail program saved there was written by someone else, so reading it marks the request like a web
page does (agent/lean/policy.py): an outward action after it asks. This decides whether a file_read, a file_search or
a terminal command showed the text of such a file.

Which files: those that really live in the folder, links followed. A project link into Downloads counts; a link in
Downloads to a file elsewhere doesn't. A project inside Downloads (an unpacked repository) is the exception: the owner
attached it, so its files are project files. Attaching Downloads itself, or the home folder, exempts nothing.

Which commands: any program given such a path, except those that only list names or move files (`ls`, `cp`, `rm`).
Limits: it reads the command, not what a script does. A path put together at run time, a script that opens Downloads
itself, `find ~ -exec cat`, and a file first copied into a project are not seen.
"""
from __future__ import annotations

import glob
import itertools
import os
import re
from pathlib import Path
from typing import Any, Optional

from agent.lean.delete_check import _INTERPRETER, _RUNNERS, _SHELLS, _SUBSTITUTION, _base
from agent.lean.web_commands import _commands

_USER_DIR = re.compile(r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"([^"]*)"', re.M)
# Programs that show names, sizes or sums, or move files: no line of a file is printed.
_NO_TEXT = frozenset({"ls", "dir", "find", "fd", "tree", "stat", "du", "df", "wc", "test", "[", "[[", "basename", "dirname",
                      "realpath", "readlink", "echo", "printf", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum",
                      "cp", "mv", "rm", "rmdir", "unlink", "trash", "trash-put", "mkdir", "touch", "ln", "chmod", "chown",
                      "install", "rsync", "tee", "zip", "xdg-open", "cd", "pushd", "popd", "export"})
_RUNS_FOUND = re.compile(r"^-(?:exec|execdir|ok|okdir)$")   # find … -exec cat {} \;
# Their first plain argument is a pattern or a script, not a file, unless -e or -f gave it.
_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
_SCRIPT_FIRST = _SEARCHERS | {"sed", "awk", "gawk", "mawk", "jq", "yq"}
_SCRIPT_FLAG = re.compile(r"^(?:-[A-Za-z]*[ef]|--(?:regexp|file|expression|from-file)(?:=.*)?)$")
_SEARCH_VALUE = re.compile(r"^(?:-[A-Za-z]*[ABCmgtT]|--(?:glob|type|include|exclude|max-count|context))$")   # grep -A 3
_REDIRECT = re.compile(r"(&?\d*>>?|<+)")
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w-]*)\1([^\n]*)\n(.*?)(?:\n[ \t]*\2[ \t]*(?=\n|$)|\Z)", re.S)
_VARIABLE = re.compile(r"(?:^|(?<=[\s;&|(]))([A-Za-z_]\w*)=(\"[^\"]*\"|'[^']*'|[^\s;&|()]+)")
_CODE_PARTS = re.compile(r"[\s<>|;&@=(),`'\"{}\[\]+]+")
_GLOB = re.compile(r"[*?\[]")


def folder() -> Path:
    """The Downloads folder, links followed: the XDG setting (environment, then user-dirs.dirs), else ~/Downloads."""
    home = Path.home()
    raw = os.environ.get("XDG_DOWNLOAD_DIR", "").strip()
    if not raw:
        config = Path(os.environ.get("XDG_CONFIG_HOME", "").strip() or home / ".config")
        try:
            match = _USER_DIR.search((config / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace"))
            raw = match.group(1) if match else ""
        except OSError:
            raw = ""
    found = Path(re.sub(r"\$(?:HOME\b|\{HOME\})", lambda _: str(home), raw)).expanduser() if raw else None
    if found is None or not found.is_absolute() or home.resolve().is_relative_to(found.resolve()):
        found = home / "Downloads"   # unset, unusable, or "$HOME/", which is how XDG says there is no such folder
    return found.resolve()


def _under(path: Path, place: Path) -> bool:
    from agent.tools import _inside

    return _inside(path, place)


def _project() -> Optional[Path]:
    from agent.tools import _tool_execution_context

    root = str((_tool_execution_context.get() or {}).get("project_root") or "").strip()
    return Path(root).expanduser().resolve() if root else None


def holds(path: Path, project: Optional[Path] = None, place: Optional[Path] = None) -> bool:
    """Whether this file or folder lives in Downloads and isn't part of a project attached inside it."""
    try:
        place, target = place or folder(), Path(path).resolve()
        if not _under(target, place):
            return False
        root = project.resolve() if project is not None else _project()
    except (OSError, RuntimeError, ValueError):
        return False
    return not (root is not None and root != place and _under(root, place) and _under(target, root))


def _asked(raw: str) -> Optional[Path]:
    """The file a file tool opens for this argument."""
    from agent.tools import _candidate_file_path, _file_tool_root

    try:
        return _candidate_file_path(raw or ".", _file_tool_root()).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def file_read(args: Optional[dict[str, Any]]) -> bool:
    from agent.lean.coding import read_target

    raw = read_target(args)
    target = _asked(raw) if raw else None
    return target is not None and holds(target)


def file_search(args: Optional[dict[str, Any]], output: str) -> bool:
    """Whether a line it printed is from Downloads. The search may have started higher up (the home folder)."""
    root = _asked(str((args or {}).get("path") or "."))
    if root is None or not (_under(root, folder()) or _under(folder(), root)):
        return False
    files = {match.group(1) for match in re.finditer(r"(?m)^(.+?):\d+: ", output)}
    return any(holds(root / name if root.is_dir() else root) for name in files)


def _plain(command: str) -> str:
    """The command with the variables it sets, the home folder and the Downloads folder's own names filled in, and
    without the text of a here-document that no program runs."""
    def body(match: re.Match) -> str:
        opener = re.split(r"[;&|\n]", command[:match.start()])[-1].split()
        program = _base(opener[0]) if opener else ""
        runs = _INTERPRETER.match(program) or program in _SHELLS
        code = "" if not runs else " ".join(p for p in _CODE_PARTS.split(match.group(4)) if "/" in p)
        return f" {code} {match.group(3)}\n"

    text = _HEREDOC.sub(body, command)
    known = {"HOME": str(Path.home()), "XDG_DOWNLOAD_DIR": str(folder())}
    known.update({name: value.strip("'\"") for name, value in _VARIABLE.findall(text)})
    text = re.sub(r"\$\(\s*xdg-user-dir\s+DOWNLOAD\s*\)", lambda _: known["XDG_DOWNLOAD_DIR"], text)
    for _ in range(3):   # a variable set from another one
        text = re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda m: known.get(m.group(1) or m.group(2), m.group(0)), text)
    return _REDIRECT.sub(r" \1 ", text)


def _paths(word: str, here: list[Path]) -> list[Path]:
    """The files a word can name: as it stands, after `=` or `@`, or matched by its wildcards."""
    forms = [word] if not word.startswith("-") else []
    if "=" in word:
        forms.append(word.split("=", 1)[1])
    out: list[Path] = []
    for form in forms:
        form = form.removeprefix("@").removeprefix("file://")
        if not form or "://" in form or len(form) > 4096:
            continue
        try:
            path = Path(form).expanduser()
            # After `(cd x; …)` a relative name may belong to either folder: the one where it exists.
            choices = [path] if path.is_absolute() else [base / path for base in reversed(here)]
            chosen = next((c for c in choices if os.path.lexists(c)), choices[0] if choices else None)
            if chosen is None or (re.search(r"\s", form) and not os.path.lexists(chosen)):
                continue   # a phrase that only mentions a path
            out.append(chosen)
            if _GLOB.search(form) and sum(1 for part in path.parts if _GLOB.search(part)) <= 3:
                out += [Path(m) for c in choices for m in itertools.islice(glob.iglob(str(c)), 2000)]
        except (OSError, RuntimeError, ValueError):
            continue
    return out


def _program(words: list[str]) -> tuple[str, list[str]]:
    """The program that does the work (after sudo, env, timeout 5 …) and its arguments."""
    for index, word in enumerate(words):
        name = _base(word)
        if index and (word.startswith("-") or "=" in word or word.isdigit()):
            continue
        if name not in _RUNNERS:
            return name, words[index + 1:]
    return _base(words[0]), words[1:]


def command(args: Optional[dict[str, Any]], output: str = "") -> bool:
    """Whether a terminal call shows the text of a file in Downloads."""
    from agent.lean.secret_files import command_base

    raw = str((args or {}).get("command") or (args or {}).get("cmd") or "")
    if not raw.strip():
        return False
    try:
        place, text = folder(), _plain(raw)
        base = command_base(args or {})
        here = [base] if base is not None else []
        parts = list(_commands(text))
    except (OSError, RuntimeError, ValueError):
        return False
    # Names handed on to another program are read by it: ls … | xargs cat, cat $(ls …), … | while read f.
    hands_on = bool(_SUBSTITUTION.search(text)) or any(_base(w[0]) in {"xargs", "parallel", "read"} for w in parts)
    above = False
    for words in parts:
        program, rest = _program(words)
        if program in {"cd", "pushd"}:
            here += [p for word in rest[:1] for p in _paths(word, here) if p.is_dir()]
            continue
        if program in _NO_TEXT and not hands_on and not any(_RUNS_FOUND.match(word) for word in rest):
            continue
        skip = program in _SCRIPT_FIRST and not any(_SCRIPT_FLAG.match(word) for word in rest)
        named: list[Path] = _paths(words[0], here) if "/" in words[0] else []   # ~/Downloads/setup.sh
        operands, writes, before = 0, False, ""
        for word in rest:
            before, last = word, before
            if writes or re.fullmatch(r"&?\d*>>?", word):
                writes = not writes   # the word after > is written, not read
                continue
            if skip and not word.startswith("-") and not re.fullmatch(r"<+", word):
                skip = program in _SEARCHERS and bool(_SEARCH_VALUE.match(last))   # that was the flag's value
                continue
            found = _paths(word, here)
            if _INTERPRETER.match(program) and re.search(r"[('\"\s]", word):
                found += [p for part in _CODE_PARTS.split(word) if "/" in part for p in _paths(part, here)]
            operands += bool(found)
            named += found
        if here and (program == "git" or (program in _SEARCHERS and not operands)):
            named.append(here[-1])   # they read the folder they run in
        if any(holds(path, place=place) for path in named):
            return True
        above = above or any(_under(place, path.resolve()) for path in named if path.is_dir())
    # A search that started above Downloads (grep -r x ~) counts when a line it printed is from there.
    if not above:
        return False
    lines = re.finditer(rf"(?m)^((?:[^\s:]*/)?{re.escape(place.name)}/[^:\n]+):", output)
    return any(holds(p, place=place) for match in itertools.islice(lines, 2000) for p in _paths(match.group(1), here))
