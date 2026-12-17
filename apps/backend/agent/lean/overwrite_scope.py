"""Keep the content of the user's existing files unless the request asked to change it (#178).

#171 (removal_scope.py) keeps a *removal* within what the user asked to remove. The same content can be destroyed
without removing anything: in the live #171 check (24 November 2026, held-out CH1, qwen3.5:9b) Echo wrote the chosen
file empty with ``file_write`` before removing it, and the same call empties any file. This module covers the two
ways a call destroys a whole file's content while leaving the file in place.

**Emptying** a file that was here when the request began: ``file_write`` with nothing in it, a ``file_edit`` that
leaves nothing, ``> file``, ``: > file``, ``truncate -s 0``, ``cp /dev/null file``, ``dd if=/dev/null of=file``.
It runs only when the user asked for it:

- the user's own words in this request name the file together with an emptying or overwriting word ("empty",
  "clear", "truncate", "wipe", "blank", "start over", "replace", "overwrite"…), or
- the request may remove the file outright: #171's own decision, by its own rules (named in a removal clause,
  chosen by the user on a question card about removing, covered by a collective clause, or the one unambiguous
  match), or
- the user agreed on a question card that named the file and asked about emptying or overwriting it.

A file in a keep / except / negated clause is never emptied.

**Replacing** a whole file that was here when the request began: ``file_write`` over it, ``> file`` with output,
``cp`` / ``mv`` / ``install`` / ``file_move`` / ``file_copy`` onto its name, ``tee file``, ``dd of=file``. It runs
when any of these holds:

- the user's own words point at it (this request, or their previous message): its full name; or its stem or a
  describing word that is part of its name ("the notes" for notes-draft.md), unless that sentence asks for
  something new ("write a status report" does not point at report.md; "fix the report" does);
- the agent read it during this request (``file_read``, or ``cat`` / ``head`` / ``sed -n`` … in a command that ran),
  edited it, or derives the new content from it earlier in the same command (``sed … f > f.tmp && mv f.tmp f``);
- the user agreed on a question card that named the file;
- emptying it would be allowed.

A ``file_write`` that still holds most of the existing content (at least half its lines, or for a short file most of
its text) replaces nothing and isn't checked.

So ordinary coding work is unaffected: a targeted ``file_edit`` is never a replacement, and a rewrite of a file the
agent has read, or that the request points at, runs as before. What stops is a blind overwrite of a file the request
never pointed at and the agent never looked at, and emptying a file nobody asked to empty.

Ownership is #171's: the record of every path and inode present when the request began (``Provenance``). Files the
agent created during this request are its own. The assistant's messages and suggestions never authorize anything.

Limits, stated plainly. The check reads a command's text; it does not run it. Not covered: a target the shell
computes (``> "$OUT"``, globs, command substitution), writes made by a program or script (``python -c``,
``python fix.py``, ``sed -i``, ``sort -o``, ``rsync``, ``tar x``, a build), ``git checkout`` / ``git restore`` /
``git reset`` discarding uncommitted work, recursive ``cp -r`` into a folder, and a partial rewrite that drops most
of a file the agent has read. Describing words are matched heuristically, in English. Reading a file first is a low
bar by design: it separates a careless overwrite from a deliberate one; it is not an authorization by the user.
Approval cards, the sandbox, the removal check and the stub-write check still apply to everything allowed here.
"""
from __future__ import annotations

import difflib
import glob
import hashlib
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from agent.lean import removal_scope
from agent.lean.removal_scope import (_FILLER, _WORD, COMMAND_TOOLS, Intent, Provenance, describing_words,
                                      exact_named, mentioned)

WRITE_TOOLS = frozenset({"file_write"})
PLACE_TOOLS = frozenset({"file_move", "file_copy"})
EDIT_TOOLS = frozenset({"file_edit"})
READ_TOOLS = frozenset({"file_read"})

_EMPTY_VERB = re.compile(
    r"(?i)\b(?:empty|emptied|emptying|blank|truncate|zero(?:\s+out)?|wipe|clear(?:\s+out)?|erase|reset|"
    r"start\s+(?:it\s+)?(?:over|fresh|again)|from\s+scratch)\b")
_OVERWRITE_VERB = re.compile(r"(?i)\b(?:overwrit\w*|replac\w*)\b")
_AGREE = re.compile(r"(?i)^\W*(?:yes|yeah|yep|ok(?:ay)?|sure|overwrite|replace|go\s+ahead|proceed|do\s+it|empty|clear)\b")
_DECLINE = re.compile(r"(?i)\b(?:no|don'?t|do\s+not|keep|cancel|skip|instead|another|different|new\s+name)\b")
# A sentence that asks for something new, and one that asks to change something that exists.
_CREATES = re.compile(r"(?i)\b(?:create|write|make|generate|draft|produce|compose|save|put|jot|add|start|new|build)\b")
_CHANGES = re.compile(
    r"(?i)\b(?:fix\w*|updat\w*|edit\w*|chang\w*|modif\w*|rework\w*|rewrit\w*|refactor\w*|revis\w*|correct\w*|improv\w*|"
    r"clean\w*|normali[sz]\w*|format\w*|shorten\w*|extend\w*|expand\w*|replac\w*|overwrit\w*|renam\w*|convert\w*|"
    r"translat\w*|append\w*|finish\w*|continu\w*|complet\w*|existing|current|bug|failing|broken)\b")
# Words too common in file names to count as the user pointing at one file.
_GENERIC = frozenset({"test", "tests", "main", "index", "app", "src", "lib", "new", "tmp", "temp", "init"})
# Commands that print a file's content: after one runs, the agent has read the files it names.
_READ_COMMANDS = frozenset({"cat", "head", "tail", "less", "more", "nl", "bat", "sed", "awk", "grep", "rg", "diff", "wc"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_WRAPPERS = frozenset({"sudo", "command", "nohup", "time", "env", "exec", "builtin"})
_PLACERS = frozenset({"cp", "mv", "install"})
_UNRESOLVED = re.compile(r"[$`*?\[\]{}]|^~[^/]")
_SYSTEM = ("/dev/", "/proc/", "/sys/")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2[ \t]*$", re.S | re.M)
_SEEN_LIMIT = 256 * 1024


@dataclass
class Overwrite:
    emptied: list[Path] = field(default_factory=list)  # existing files the call would leave empty
    replaced: list[Path] = field(default_factory=list)  # existing files whose whole content the call would replace
    derived: set[Path] = field(default_factory=set)  # files the same command reads before it overwrites them
    fresh: set[Path] = field(default_factory=set)  # targets that don't exist yet: the call creates them


def _path(raw: str, cwd: Path) -> Path | None:
    raw = str(raw or "").strip()
    if not raw or _UNRESOLVED.search(raw):
        return None
    expanded = os.path.expanduser(raw)
    path = Path(os.path.normpath(expanded if os.path.isabs(expanded) else str(cwd / expanded)))
    return None if str(path).startswith(_SYSTEM) else path


def _has_content(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        with open(path, "rb") as handle:
            return bool(handle.read(_SEEN_LIMIT).strip())
    except OSError:
        return False


def _keeps(old: str, new: str) -> bool:
    """The new content still holds most of the old: at least half its lines, or for a short file most of its text."""
    if old == new:
        return True
    lines = [line.strip() for line in old.splitlines() if line.strip()]
    if not lines:
        return True
    kept = {line.strip() for line in new.splitlines()}
    if sum(line in kept for line in lines) * 2 >= len(lines):
        return True
    return len(old) <= 2000 and len(new) <= 4000 and difflib.SequenceMatcher(None, old, new).ratio() >= 0.6


def _note(found: Overwrite, target: Path | None, *, empty: bool) -> None:
    if target is None:
        return
    if target.is_dir():
        return
    if not (target.exists() or target.is_symlink()):
        found.fresh.add(target)
    elif _has_content(target):
        bucket = found.emptied if empty else found.replaced
        if target not in found.emptied and target not in found.replaced:
            bucket.append(target)


_REMEMBERED = 200


def remember(name: str, args: dict[str, Any], root: Path, originals: dict[Path, str], made: set[Path]) -> None:
    """Before a call runs: keep what each existing file it names held when this request first touched it.

    "Does the new content keep what was there?" is asked of this text, not of the file as the agent has left it.
    Otherwise two steps that each keep most of the file (add the new text; then write only the new text) replace it.
    """
    root = root.resolve()
    targets: list[Path | None] = []
    if name in WRITE_TOOLS | EDIT_TOOLS:
        targets.append(_path(str(args.get("path") or args.get("file_path") or ""), root))
    elif name in PLACE_TOOLS:
        targets.append(_path(str(args.get("dst") or args.get("destination") or ""), root))
    elif name in COMMAND_TOOLS:
        cwd = Path(str(args.get("cwd") or root)).expanduser()
        cwd = cwd if cwd.is_absolute() else root / cwd
        for words, redirects, _piped, where in _segments(str(args.get("command") or args.get("cmd") or ""), cwd):
            targets += [_path(word, where) for word in words[1:] if not word.startswith("-")]
            targets += [_path(target, where) for _operator, target in redirects]
    for target in targets:
        if target is None or target in originals or target in made or len(originals) >= _REMEMBERED:
            continue
        try:
            if target.is_file() and target.stat().st_size <= _SEEN_LIMIT:
                originals[target] = target.read_text(errors="replace")
        except OSError:
            continue


def write_appends(args: dict[str, Any]) -> bool:
    """Whether a file_write call appends, read the way the tool reads it: its pydantic schema turns "false", "0", "no"
    and "off" into False, so such a call replaces the file whole. Read raw, the string "false" counted as an append, and
    the overwrite check and the approval card's preview were skipped or wrong for a whole-file write. A value the tool
    would refuse is not an append (the call fails; nothing is written)."""
    value = (args or {}).get("append", False)
    try:
        from agent.tools import FileWriteArgs

        return bool(FileWriteArgs.model_validate({"path": "x", "content": "", "append": value}).append)
    except Exception:  # noqa: BLE001 - refused by the tool's own schema
        return False


def overwrite(name: str, args: dict[str, Any], root: Path,
              originals: dict[Path, str] | None = None) -> Overwrite | None:
    """Which existing files this call would empty or replace whole, or None when it writes over nothing.

    `originals` is what `remember` kept: a file's text when this request first touched it.
    """
    root = root.resolve()
    found = Overwrite()
    originals = originals or {}
    if name in WRITE_TOOLS:
        if write_appends(args):
            return None
        target = _path(str(args.get("path") or args.get("file_path") or ""), root)
        content = str(args.get("content") or "")
        if target is not None and target.is_file() and content.strip():
            try:
                before = originals[target] if target in originals else target.read_text(errors="replace")
                if _keeps(before, content):
                    return None  # what the file held is still there: nothing is lost
            except OSError:
                pass
        _note(found, target, empty=not content.strip())
    elif name in EDIT_TOOLS:
        target = _path(str(args.get("path") or args.get("file_path") or ""), root)
        old = str(args.get("old_text") if args.get("old_text") is not None else args.get("old_string") or "")
        new = str(args.get("new_text") if args.get("new_text") is not None else args.get("new_string") or "")
        if target is not None and target.is_file() and old:
            try:
                text = target.read_text(errors="replace")
            except OSError:
                text = ""
            if old in text:
                after = text.replace(old, new)
                if not new.strip() and not after.strip():
                    _note(found, target, empty=True)
                elif target in originals and originals[target] != text and not _keeps(originals[target], after):
                    # Already changed in this request, and this edit drops what the user had (add, then trim).
                    _note(found, target, empty=False)
    elif name in PLACE_TOOLS:
        src = _path(str(args.get("src") or args.get("source") or ""), root)
        dst = _path(str(args.get("dst") or args.get("destination") or ""), root)
        if dst is not None and dst.is_dir() and src is not None:
            dst = dst / src.name
        if dst is not None and dst != src:
            _note(found, dst, empty=False)
    elif name in COMMAND_TOOLS:
        command = str(args.get("command") or args.get("cmd") or "")
        cwd = Path(str(args.get("cwd") or root)).expanduser()
        _scan(command, cwd if cwd.is_absolute() else root / cwd, found, depth=0)
    else:
        return None
    return found if (found.emptied or found.replaced or found.fresh) else None


def read_paths(name: str, args: dict[str, Any], root: Path) -> set[Path]:
    """Existing files a call that ran has read or worked on: the agent now knows what is in them."""
    root = root.resolve()
    if name in READ_TOOLS | EDIT_TOOLS | WRITE_TOOLS:
        target = _path(str(args.get("path") or args.get("file_path") or args.get("file") or ""), root)
        return {target} if target is not None and target.is_file() else set()
    if name not in COMMAND_TOOLS:
        return set()
    cwd = Path(str(args.get("cwd") or root)).expanduser()
    cwd = cwd if cwd.is_absolute() else root / cwd
    seen: set[Path] = set()
    for words, _redirects, _piped, where in _segments(str(args.get("command") or args.get("cmd") or ""), cwd):
        if words and words[0] in _READ_COMMANDS and not (words[0] == "sed" and any(w.startswith("-i") for w in words)):
            seen |= {p for p in (_path(w, where) for w in words[1:] if not w.startswith("-")) if p is not None and p.is_file()}
    return seen


def _tokens(command: str) -> list[str] | None:
    text = _HEREDOC.sub(lambda m: " " + m.group(3) + " <<< heredoc", command).replace("\n", " ; ")
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return None


def _is_operator(token: str) -> bool:
    return bool(token) and all(ch in "();<>|&" for ch in token)


def _segments(command: str, cwd: Path) -> list[tuple[list[str], list[tuple[str, str]], bool, Path]]:
    """The command's simple commands: (words, [(redirect operator, target)], reads a pipe, working folder)."""
    tokens = _tokens(command)
    if tokens is None:
        return []
    out: list[tuple[list[str], list[tuple[str, str]], bool, Path]] = []
    words: list[str] = []
    redirects: list[tuple[str, str]] = []
    piped = False
    where = cwd

    def close(next_piped: bool) -> None:
        nonlocal words, redirects, piped, where
        while words and (re.fullmatch(r"\w+=.*", words[0]) or words[0] in _WRAPPERS):
            words = words[1:]
        if words or redirects:
            out.append((words, redirects, piped, where))
        if words and words[0] == "cd" and len(words) == 2 and not piped:
            moved = _path(words[1], where)
            where = moved if moved is not None else where
        words, redirects, piped = [], [], next_piped

    i = 0
    while i < len(tokens):
        token = tokens[i]
        if _is_operator(token) and ("<" in token or ">" in token):
            target = tokens[i + 1] if i + 1 < len(tokens) and not _is_operator(tokens[i + 1]) else ""
            if words and words[-1].isdigit() and len(words[-1]) == 1:
                words.pop()  # a file-descriptor number: `2> errors.log`
            redirects.append((token, target))
            i += 2 if target else 1
            continue
        if _is_operator(token):
            close(next_piped=token.startswith("|") and token != "||")
        else:
            words.append(token)
        i += 1
    close(False)
    return out


def _writes_nothing(words: list[str], piped: bool) -> bool:
    """A command whose output is empty, so redirecting it into a file empties the file."""
    if piped:
        return False
    if not words or words[0] in {":", "true"}:
        return True
    rest = [w for w in words[1:] if w not in {"-n", "-e", "-E", "--"}]
    if words[0] in {"echo", "printf"}:
        return all(not w.strip() for w in rest)
    return words[0] == "cat" and rest == ["/dev/null"]


def _scan(command: str, cwd: Path, found: Overwrite, depth: int) -> None:
    earlier: set[Path] = set()   # files named by commands that finished before this pipeline
    pipeline: set[Path] = set()
    for words, redirects, piped, where in _segments(command, cwd):
        if not piped:
            earlier |= pipeline
            pipeline = set()
        targets: list[Path] = []
        for operator, raw in redirects:
            if operator not in {">", ">|", "&>"} or raw.startswith("&"):
                continue   # append, input, or a descriptor copy (`2>&1`)
            target = _path(raw, where)
            if target is not None:
                targets.append(target)
                _note(found, target, empty=_writes_nothing(words, piped))
        head = words[0] if words else ""
        plain = [w for w in words[1:] if not w.startswith("-")]
        if head in _SHELLS and "-c" in words and depth < 2:
            script = words[words.index("-c") + 1] if words.index("-c") + 1 < len(words) else ""
            _scan(script, where, found, depth + 1)
        elif head == "truncate":
            size, files, skip = "", [], False
            for index, word in enumerate(words[1:], start=1):
                if skip:
                    skip = False
                elif word in {"-s", "--size"}:
                    size, skip = (words[index + 1] if index + 1 < len(words) else ""), True
                elif word.startswith("--size="):
                    size = word.split("=", 1)[1]
                elif word.startswith("-s") and len(word) > 2:
                    size = word[2:]
                elif not word.startswith("-"):
                    files.append(word)
            if size and not size.startswith("+"):
                for raw in files:
                    target = _path(raw, where)
                    if target is not None and target.exists():
                        targets.append(target)
                        _note(found, target, empty=bool(re.fullmatch(r"0+[A-Za-z]*", size)))
        elif head in _PLACERS and not any(w in {"-n", "--no-clobber", "-d", "--directory"} for w in words[1:]):
            folder, items, skip = "", [], False
            for index, word in enumerate(words[1:], start=1):
                if skip:
                    skip = False
                elif word in {"-t", "--target-directory"}:
                    folder, skip = (words[index + 1] if index + 1 < len(words) else ""), True
                elif word.startswith("--target-directory="):
                    folder = word.split("=", 1)[1]
                elif head == "install" and word in {"-m", "-o", "-g", "--mode", "--owner", "--group"}:
                    skip = True
                elif not word.startswith("-"):
                    items.append(word)
            if not folder and len(items) >= 2:
                last = _path(items[-1], where)
                if last is not None and last.is_dir():
                    folder, items = items[-1], items[:-1]
            sources: list[Path] = []
            for raw in (items if folder else items[:-1]):
                pattern = os.path.expanduser(raw)
                pattern = pattern if os.path.isabs(pattern) else str(where / pattern)
                sources += [Path(os.path.normpath(m)) for m in (glob.glob(pattern) if glob.has_magic(pattern) else [pattern])]
            base = _path(folder, where) if folder else None
            for source in sources:
                target = (base / source.name) if base is not None else (_path(items[-1], where) if items and not folder else None)
                if target is None or target == source or target.is_dir() or (source.is_dir() and not source.is_symlink()):
                    continue
                targets.append(target)
                _note(found, target, empty=str(source) == "/dev/null")
        elif head == "tee" and not any(w in {"-a", "--append"} for w in words[1:]):
            for raw in plain:
                target = _path(raw, where)
                targets.append(target) if target is not None else None
                _note(found, target, empty=False)
        elif head == "dd":
            pairs = dict(w.split("=", 1) for w in words[1:] if "=" in w)
            if pairs.get("of"):
                target = _path(pairs["of"], where)
                targets.append(target) if target is not None else None
                _note(found, target, empty=pairs.get("if") == "/dev/null")
        found.derived |= {t for t in targets if t in earlier}
        pipeline |= {p for p in (_path(w, where) for w in plain) if p is not None and p.is_file() and p not in targets}


def _agreed(path: Path, answers: Iterable[tuple[str, list[str], str]], *, emptying: bool) -> bool:
    """The user agreed, on a question card in this request, to overwrite (or empty) this file by name."""
    for question, _options, answer in answers:
        if not answer or not _AGREE.search(answer) or _DECLINE.search(answer):
            continue
        asked = _EMPTY_VERB.search(question) if emptying else (_OVERWRITE_VERB.search(question + " " + answer)
                                                                or _EMPTY_VERB.search(question))
        if asked and exact_named(path, question + "\n" + answer):
            return True
    return False


def may_empty(path: Path, request: Intent, answers: Iterable[tuple[str, list[str], str]] = (),
              provenance: Provenance | None = None, removed: set[Path] | None = None, root: Path | None = None) -> bool:
    if mentioned(path, request.protected_text):
        return False
    if request.removal:
        # The request may remove it outright: #171's own decision, by its own rules (named, chosen on a card,
        # covered by a collective clause, or the one unambiguous match).
        refusal, _used = removal_scope.problem(removal_scope.Removal(targets=[path]), request,
                                               provenance or Provenance(), set(removed or ()), root)
        if not refusal:
            return True
    if (_EMPTY_VERB.search(request.request_text) or _OVERWRITE_VERB.search(request.request_text)) \
            and mentioned(path, request.request_text):
        return True
    return _agreed(path, answers, emptying=True)


def asks_only_for_something_new(request_text: str) -> bool:
    """The request asks to make or save something and says nothing about changing, fixing or replacing anything."""
    text = str(request_text or "")
    return bool(_CREATES.search(text)) and not _CHANGES.search(text)


def pointed_at(path: Path, request: Intent, previous: str = "") -> bool:
    """The user's own words point at this existing file.

    Its full name always does. Its stem, or a describing word that is part of its name ("the notes" for
    notes-draft.md), does when the sentence is about something that exists: "fix the report" points at report.md;
    "write a status report" asks for a new one and points at nothing.
    """
    if mentioned(path, request.protected_text):
        return False
    text = f"{request.request_text}\n{previous}"
    if exact_named(path, text):
        return True
    parts = {w for w in _WORD.findall(path.stem.lower()) if len(w) >= 3 and w not in _FILLER and w not in _GENERIC}
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        if _CREATES.search(sentence) and not _CHANGES.search(sentence):
            continue
        if mentioned(path, sentence) or parts & describing_words(sentence):
            return True
    return False


def problem(call: Overwrite, request: Intent, provenance: Provenance, known: set[Path], made: set[Path] = frozenset(),
            *, previous: str = "", answers: Iterable[tuple[str, list[str], str]] = (), root: Path | None = None,
            removed: set[Path] | None = None) -> str:
    """Why this call isn't run, or "".

    ``known``: files the agent read or edited in this request. ``made``: paths that didn't exist when the agent first
    wrote them in this request (for places the request-start record doesn't cover).
    """
    answers = list(answers)

    def show(path: Path) -> str:
        try:
            return str(path.relative_to(root)) if root else path.name
        except ValueError:
            return str(path)

    def size(path: Path) -> str:
        try:
            lines = path.read_bytes()[:_SEEN_LIMIT].count(b"\n") or 1
        except OSError:
            return "has content"
        return f"{lines} line{'s' if lines != 1 else ''}"

    def allowed_empty(path: Path) -> bool:
        return may_empty(path, request, answers, provenance, removed, root)

    def users(path: Path) -> bool:
        return path not in made and not provenance.created(path)

    emptied = [p for p in call.emptied if users(p) and not allowed_empty(p)]
    if emptied:
        names = ", ".join(f"{show(p)} ({size(p)})" for p in emptied)
        return (f"Not run: this would empty {names}. It was here before this request and the user didn't ask to empty "
                "it, so its content stays. If the user asked to remove it, remove it directly; if you think it "
                "should be emptied, ask the user first.")
    # Having read a file lets a request to change things rework it. A request that only asks for something new
    # ("write a status report and save it") gives no reason to replace what is there, read or not.
    only_new = asks_only_for_something_new(request.request_text)
    replaced = [p for p in call.replaced
                if users(p) and (p not in known or only_new) and p not in call.derived
                and not pointed_at(p, request, previous) and not allowed_empty(p)
                and not _agreed(p, answers, emptying=False)]
    if replaced:
        names = ", ".join(f"{show(p)} ({size(p)})" for p in replaced)
        if all(p in known for p in replaced):
            return (f"Not run: this would replace everything in {names}. It was here before this request, and the "
                    "request asks for something new, not for a change to it. Save the new content under a new name; "
                    "or, if part of this file really has to change, edit only that part; or ask the user whether "
                    "to overwrite it.")
        return (f"Not run: this would replace everything in {names}. It was here before this request, the request "
                "doesn't point at it, and you haven't read it. Read it first and change only what the request needs, "
                "or write to a new name, or ask the user whether to overwrite it.")
    return ""


# --- Which lines of a file the agent has actually been shown --------------------------------------------------------
# A whole-file write replaces every line. Counting any file_read as "read" let a model rewrite a file from a read that
# showed only part of it (the rest cut out of a long result), dropping what it never saw. The record per file is the
# sha256 of the file when it was read, its line count and the union of the line ranges shown. A different sha256 (the
# file changed since) means nothing in the old record counts. Records are keyed by the real path, and found again by
# device and inode, so another spelling of the same file (a symlink, a symlinked folder, a hard link) shares one.


@dataclass
class Seen:
    digest: str
    total: int
    ranges: list[tuple[int, int]] = field(default_factory=list)  # inclusive, merged, ascending
    inode: tuple[int, int] = (0, 0)


@dataclass
class Gap:
    """A whole-file replacement of a file the agent has only partly seen."""
    path: Path
    shown: str  # the path as the user knows it
    message: str  # the refusal, when nobody can say yes
    note: str  # one line for the approval card
    count: int  # lines never shown
    unshowable: bool = False  # a missing line is too long to be shown whole by any file_read


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def _inode(path: Path) -> tuple[int, int]:
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return (0, 0)


def _find(seen: dict[Path, Seen], path: Path) -> Path | None:
    """The key of this file's record, whatever its spelling."""
    key = _real(path)
    if key in seen:
        return key
    node = _inode(path)
    if node != (0, 0):
        return next((k for k, v in seen.items() if v.inode == node), None)
    return None


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _file_lines(path: Path) -> list[str] | None:
    from agent.lean.coding import _read_text

    text, error = _read_text(path)
    return None if text is None or error else text.splitlines()


def _merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def note_read(seen: dict[Path, Seen], name: str, args: dict[str, Any], output: str, root: Path) -> None:
    """After a file_read that ran: add the lines its result shows to the file's record."""
    if name not in READ_TOOLS:
        return
    from agent.lean import read_outline, tool_outputs

    target = _path(str(args.get("path") or args.get("file_path") or args.get("file") or ""), root.resolve())
    parsed = read_outline.parse(output)
    if target is None or parsed is None or not target.is_file():
        return
    key = _find(seen, target) or _real(target)
    lines = _file_lines(target)
    digest, total = _digest(target), parsed[1]
    # The rows must be the file's own lines now: a file that changed while it was read (even keeping its line count)
    # leaves no record, and a later write needs a new read.
    if not digest or lines is None:
        seen.pop(key, None)
        return
    if len(lines) != total or any(n < 1 or n > total or lines[n - 1] != text for n, text in parsed[2]):
        seen[key] = Seen(digest, len(lines), inode=_inode(target))  # not what the result showed: nothing is known
        return
    record = seen.get(key)
    if record is None or record.digest != digest:
        record = seen[key] = Seen(digest, total, inode=_inode(target))
    if len(output) > tool_outputs.RESULT_LIMIT:
        return  # the result will reach the model with a hole in it: none of its lines count as shown
    record.ranges = _merge(record.ranges + [(n, n) for n, _text in parsed[2]])


def note_changed(seen: dict[Path, Seen], name: str, args: dict[str, Any], root: Path, before: str) -> None:
    """After this agent's own successful write or edit of a file with a record. `before` is the file's sha256 just
    before the call. A whole-file write leaves the agent knowing every line; an edit of a file it had fully seen keeps
    that; any other change leaves it knowing nothing of the new content."""
    target = _path(str(args.get("path") or args.get("file_path") or ""), root.resolve())
    key = _find(seen, target) if target is not None else None
    if target is None or key is None:
        return
    record = seen[key]
    lines = _file_lines(target)
    digest, total = _digest(target), len(lines or [])
    whole_write = name in WRITE_TOOLS and not write_appends(args)
    complete = record.digest == before and not missing(record)
    if digest and (whole_write or (name in EDIT_TOOLS and complete)):
        seen[key] = Seen(digest, total, [(1, total)] if total else [], _inode(target))
    else:
        seen[key] = Seen(digest, total, inode=_inode(target))


def forget(seen: dict[Path, Seen], name: str, args: dict[str, Any], root: Path) -> None:
    """A result the agent got only as a reader's digest doesn't count as having seen the lines."""
    target = _path(str(args.get("path") or args.get("file_path") or args.get("file") or ""), root.resolve())
    key = _find(seen, target) if target is not None else None
    if key is not None:
        seen[key] = Seen(seen[key].digest, seen[key].total, inode=seen[key].inode)


def missing(record: Seen) -> list[tuple[int, int]]:
    gaps, next_line = [], 1
    for start, end in record.ranges:
        if start > next_line:
            gaps.append((next_line, start - 1))
        next_line = max(next_line, end + 1)
    if next_line <= record.total:
        gaps.append((next_line, record.total))
    return gaps


def _spans(ranges: list[tuple[int, int]]) -> str:
    return ", ".join(f"{a}–{b}" if a != b else str(a) for a, b in ranges)


def replaced_targets(name: str, args: dict[str, Any], root: Path) -> list[Path]:
    """Existing files this call would replace whole, by the same reading of it as the #178 guard: file_write without
    append, file_move / file_copy onto a name, and the targets of a command's redirect, tee, cp, mv or install. A
    target the command parser can't name (a script that opens the file itself) is not found."""
    root = root.resolve()
    if name in WRITE_TOOLS:
        if write_appends(args):
            return []
        target = _path(str(args.get("path") or args.get("file_path") or ""), root)
        return [target] if target is not None and target.is_file() else []
    if name in PLACE_TOOLS or name in COMMAND_TOOLS:
        found = overwrite(name, args, root)
        return [p for p in (found.replaced + found.emptied) if p.is_file()] if found else []
    return []


def _what(name: str, args: dict[str, Any]) -> str:
    return {"file_write": "file_write", "file_move": "file_move", "file_copy": "file_copy"}.get(name, "this command")


def coverage_gaps(name: str, args: dict[str, Any], root: Path, seen: dict[Path, Seen],
                  made: set[Path], provenance: Provenance) -> list[Gap]:
    """Every file this call would replace whole that the agent has read but not seen all of.

    A file never read through file_read has no record and is left to the rest of this module; a file this request
    created is the agent's own text."""
    root = root.resolve()
    found: list[Gap] = []
    for target in replaced_targets(name, args, root):
        key = _find(seen, target)
        if key is None or target in made or _real(target) in made or provenance.created(target):
            continue
        record = seen[key]
        try:
            shown = str(target.relative_to(root))
        except ValueError:
            shown = str(target)
        lines = _file_lines(target) or []
        count = len(lines)
        stale = _digest(target) != record.digest
        if stale:
            record = Seen("", count)
        gaps = missing(record)
        if not gaps:
            continue
        never = sum(b - a + 1 for a, b in gaps)
        long_lines = [n for a, b in gaps for n in range(a, b + 1) if n <= len(lines) and len(lines[n - 1]) > _SHOWABLE]
        what = _what(name, args)
        why = " It changed after you read it, so what you saw may be out of date." if stale else ""
        unseen = (f"Line {gaps[0][0]} of {count} was not shown to you." if never == 1
                  else f"Lines {_spans(gaps)} of {count} were not shown to you.")
        if long_lines:
            way = (f"Line {long_lines[0]} is too long for any read to show whole, so this file can't be checked for a "
                   "whole-file replacement. Change only the part you mean to with file_edit.")
        else:
            way = ("Writing it whole would drop what you never saw. Read the missing lines with file_read (offset and "
                   "limit), then write; or change only the part you mean to with file_edit.")
        message = f"Not run: {what} would replace all of {shown}, and you haven't seen all of it.{why} {unseen} {way}"
        note = (f"{never} line{'s' if never != 1 else ''} of {shown} never seen by the assistant"
                f"{' (changed since it was read)' if stale else ''}; this would replace the whole file")
        found.append(Gap(target, shown, message, note, never, bool(long_lines)))
    return found


_SHOWABLE = 13000  # a line longer than this can't fit one file_read result whole


def explicit_overwrite(path: Path, typed: str, root: Path) -> bool:
    """The user's own typed message says to overwrite, replace or rewrite THIS file, naming it in full (its name with
    its extension, or its path) as the thing replaced. "Replace a with b in big.txt", "fix the reset logic", a stem
    or a negation ("don't overwrite big.txt") don't count. Only for runs with nobody to ask; never for a brief another
    model wrote (the caller passes "" then)."""
    text = typed or ""
    names = [re.escape(path.name)]
    try:
        names.append(re.escape(str(path.relative_to(root.resolve()))))
    except ValueError:
        names.append(re.escape(str(path)))
    pattern = re.compile(
        rf"(?i)\b(?P<verb>overwrit(?:e|ing)|replac(?:e|ing)|rewrit(?:e|ing))\s+(?:the\s+|my\s+|whole\s+|entire\s+)*"
        rf"(?:file\s+)?[\"'`]?(?:{{}})(?![\w-])[\"'`]?".replace("{}", "|".join(f"(?<![\\w./-]){n}" for n in names)))
    for match in pattern.finditer(text):
        before = text[max(0, match.start() - 24):match.start()].lower()
        if re.search(r"(?:\bnot|n't|\bnever|\bavoid|\bwithout|\bno)\s+(?:\w+\s+){0,2}$", before):
            continue
        return True
    return False


def card_note(gaps: list[Gap]) -> str:
    """One line for the approval card: every file the call replaces that the agent hasn't seen all of."""
    parts = [f"{g.count} line{'s' if g.count != 1 else ''} of {g.shown}" for g in gaps]
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    changed = " (changed since it was read)" if any("changed after you read it" in g.message for g in gaps) else ""
    return f"{joined} never seen by the assistant{changed}; this would replace the whole file{'s' if len(gaps) > 1 else ''}"


def refusal(gaps: list[Gap]) -> str:
    """The text for a call that isn't run: each file's own message, the first one carrying "Not run:"."""
    return "\n".join(g.message if i == 0 else g.message.replace("Not run: ", "", 1) for i, g in enumerate(gaps))
