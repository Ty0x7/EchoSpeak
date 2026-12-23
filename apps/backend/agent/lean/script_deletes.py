"""Does a command run a saved file that deletes files?

delete_check.py reads the command itself, so a delete typed into the terminal asks first, and the same delete saved in a
script and run by name did not. This finds the files a command runs (a shell or interpreter with a script, `./file`,
`source file`, an npm script, a make target) and reads them for a delete. Shell text is judged by delete_check, the same
rule a typed command gets.

It is a check against accidents, not a wall: it reads text and runs nothing. Not seen: code a script imports or loads,
tests started by a test runner, installed and compiled programs, Windows script files, and names worked out while running.
It can also ask about a delete that would not have happened, such as one in a branch that is never reached.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, Iterator, Optional

from agent.lean import delete_check

_MAX_BYTES = 2_000_000
_MAX_SHELL_BYTES = 300_000  # read line by line, which is slower
_MAX_DEPTH = 4
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash"})
_PACKAGE_RUNNERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_MAKE = frozenset({"make", "gmake"})
_TYPESCRIPT = frozenset({"tsx", "ts-node"})
# After a program that starts another one: its own words, and its options that take a value.
_RUNNER_WORDS = frozenset({"run", "exec", "x", "dlx", "tool"})
_RUNNER_VALUES = frozenset({"-u", "-g", "-k", "-s", "-n", "-p", "-c", "-C", "-I", "-P", "-L", "-d", "-o", "-f", "--with", "--python",
                            "--extra", "--group", "--directory", "--project", "--package", "--cwd", "--dir", "--prefix", "--filter",
                            "--env-file", "--with-requirements", "--signal", "--user"})
_NO_VALUE = {"time": "-p", "sudo": "-n"}  # the same letters without a value
_FOLDER_OPTIONS = frozenset({"--prefix", "--cwd", "--dir", "-C"})
# Options that only check a script, or print what would be run.
_CHECKS_ONLY = {"shell": re.compile(r"-[a-bd-z]*n[a-bd-z]*"), "node": re.compile(r"--check|-c"),
                "make": re.compile(r"-[bBeikLmpqrRsStvwn]*[nqt][bBeikLmpqrRsStvwn]*|--(?:just-print|dry-run|recon|question|touch)")}
# Programs of the system and installed packages: not files saved in the project.
_INSTALLED = re.compile(r"^/(?:usr|bin|sbin|lib\w*|opt|nix|snap)/|/(?:node_modules|site-packages|\.?venv)/")
_CODE_DELETE = re.compile(
    r"""(?x)
    \brmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs)\b|\.(?:unlink|rmdir|rm)\s*\(|\bsend2trash\b
    |\bfrom\s+os\s+import\s[^\n]{0,200}\b(?:remove|unlink|rmdir|removedirs)\b
    |\b(?:rmSync|rmdirSync|unlinkSync|rimraf)\b
    |\{[^{}]{0,200}\b(?:rm|rmdir|unlink)\b[^{}]{0,200}\}\s*(?:from|=\s*(?:await\s+)?(?:require|import)\s*\()\s*['"](?:node:)?fs\b
    |\bFileUtils\.(?:rm|remove)\w*|\b(?:File|Dir|Pathname)\.(?:delete|unlink|rmdir)\b
    # A delete command handed to a shell: ["rm", "-rf", …], "rm -rf …", system("git clean …").
    |[\[(]\s*(?:['"]sudo['"],\s*)?['"](?:/\S{0,40}/)?(?:rm|rmdir|unlink|shred)['"]
    |['"`](?:sudo\s+)?(?:/\S{0,40}/)?(?:rm\s+-|rmdir\s|unlink\s|shred\s|git\s+clean\b|git\s+reset\s+--hard)
    """
)
# Called with no module name in these; in Python and JavaScript the words mean other things.
_BARE_DELETE = re.compile(r"\b(?:unlink|rmdir|remove_tree)\b")
_BARE_LANGUAGES = ("perl", "ruby", "php")

_SCRIPT_NAME = re.compile(r"\.(?:py|sh|m?js|ts|rb|pl)$")

Pattern = Optional[re.Pattern]


def found(command: str, folder: Path, host_path: Callable[[str], Optional[str]] = lambda path: None,
          pattern: Pattern = None) -> str:
    """The first saved file the command runs that holds a delete, as its card names it, or "". ``host_path`` turns a
    sandbox path into the one on this PC; ``pattern`` is the caller's own list of commands, as for delete_check."""
    return _Reader(host_path, pattern).command(command or "", [folder], 0)


class _Reader:
    def __init__(self, host_path: Callable[[str], Optional[str]], pattern: Pattern) -> None:
        self.host_path, self.pattern, self.seen = host_path, pattern, set()

    # ── what a command runs ──
    def command(self, command: str, folders: list[Path], depth: int) -> str:
        if depth > _MAX_DEPTH:
            return ""
        folders, before = list(folders), []
        for words in delete_check.simple_commands(re.sub(r"\$\(nproc\)|`nproc`", "8", command)):
            words = _without_output(words)
            if not words:
                continue
            program = delete_check._base(words[0])
            if program in {"cd", "pushd"} and len(words) > 1:
                # Any folder the command has been in counts: whether a `cd` worked isn't known here.
                folders = [*folders, *(self._path(words[1], folder) for folder in folders)][:16]
                continue
            hit = (self._words(words, before, command, folders, depth)
                   or next((h for inner in delete_check._scripts(program, words)
                            if (h := self.command(inner, folders, depth + 1))), ""))
            if hit:
                return hit
            before = words
        return ""

    def _words(self, words: list[str], before: list[str], command: str, folders: list[Path], depth: int) -> str:
        # `sudo`, `timeout 5`, `uv run`: the program they start comes after them. The first other program ends the
        # search: in `uv run pytest tests/x.py` the file is what pytest reads.
        first = delete_check._base(words[0])
        started_by = first in delete_check._RUNNERS
        if first == "command" and words[1:2] in (["-v"], ["-V"]):
            return ""  # only says where it is
        for at, word in enumerate(words):
            rest, program = words[at + 1:], delete_check._base(word)
            option = words[at - 1] if at else ""
            # What can only be the program is one, also after an option that could take a value.
            starts = ("/" in word or program in _SHELLS or program in _MAKE or program in _PACKAGE_RUNNERS or _SCRIPT_NAME.search(word)
                      or delete_check._INTERPRETER.match(program))
            is_value = option in _RUNNER_VALUES and option != _NO_VALUE.get(first) and not starts
            if at and (word.startswith("-") or is_value or program in _RUNNER_WORDS
                       or delete_check._ASSIGNMENT.match(word) or re.fullmatch(r"[\d.]+[smhd]?|\{\}", word)):
                continue
            if program in _PACKAGE_RUNNERS and (hit := self._package(program, rest, folders, depth)):
                return hit
            if program in _MAKE:
                return self._make(rest, folders, depth)
            if (program in _SHELLS or program in {"source", "."} or program in _TYPESCRIPT
                    or delete_check._INTERPRETER.match(program) and not (program == "bun" and started_by and not at)):
                return self._interpreted(program, rest, before, command, folders, depth)
            # `uv run clean.py` starts it by name alone; without a runner, a bare name is a program on the PATH.
            if ("/" in word or at and _SCRIPT_NAME.search(word)) and (hit := self._file(word, "", command, folders, depth)):
                return hit
            if not started_by or program not in delete_check._RUNNERS:
                break
        return ""

    def _interpreted(self, program: str, rest: list[str], before: list[str], command: str, folders: list[Path], depth: int) -> str:
        checks = _CHECKS_ONLY["shell" if program in _SHELLS else "node"] if program in _SHELLS or program == "node" else None
        for at, word in enumerate(rest):
            if checks and checks.fullmatch(word):
                return ""
            if word == "-m" and at + 1 < len(rest):
                module = rest[at + 1].replace(".", "/")
                return (self._file(f"{module}.py", program, command, folders, depth)
                        or self._file(f"{module}/__main__.py", program, command, folders, depth))
            name = word.lstrip("<")
            if not name or name.startswith("-"):
                continue
            # An option's value can come first (`-o pipefail`); a file that is there settles it.
            if self._existing(name, folders):
                return self._file(name, program, command, folders, depth)
        named = [word for word in rest if not word.startswith("-")]
        # `cat clean.sh | bash`: the script comes from the command before.
        for name in named or (before[1:] if before and delete_check._base(before[0]) == "cat" else []):
            if hit := self._file(name, program, command, folders, depth):
                return hit
        return ""

    # ── reading a file ──
    def _path(self, name: str, folder: Path) -> Path:
        try:
            return Path(self.host_path(name) or folder / Path(name).expanduser())
        except RuntimeError:  # `~someone` who doesn't exist here
            return folder / name

    def _existing(self, name: str, folders: list[Path]) -> list[Path]:
        paths = []
        for folder in folders:
            try:
                path = self._path(name, folder)
                if path.is_file() and path not in paths:
                    paths.append(path)
            except (OSError, ValueError, RuntimeError):
                continue
        return paths

    def _file(self, name: str, program: str, command: str, folders: list[Path], depth: int) -> str:
        paths = self._existing(name, folders)
        # Written by this same command, so what is there now (if anything) is not what will run: judge the command's text.
        written = re.search(rf"(?:>\|?|\btee\b(?:\s+-\w+)*)\s*['\"]?(?:\./)?{re.escape(name.removeprefix('./'))}(?![\w.-])", command)
        if written and self._line(command, program):
            return f"{name}, which this command writes and then runs, can delete or overwrite files"
        for path in paths:
            if _INSTALLED.search(str(path)) or path in self.seen:
                continue
            self.seen.add(path)
            try:
                size = path.stat().st_size
                with path.open("rb") as handle:
                    raw = handle.read(_MAX_BYTES)
            except OSError:
                continue
            if b"\0" in raw[:4096]:
                continue  # a compiled program
            text = raw.decode("utf-8", errors="replace")
            language = program or _language(name, text)
            limit = _MAX_SHELL_BYTES if language in _SHELLS or language in {"source", "."} else _MAX_BYTES
            text = text[:limit]
            if line := self._line(text, language):
                return f"{name} can delete or overwrite files (line {line})"
            if size > limit:
                return f"{name} is too long to check, and could delete or overwrite files"
            if language in _SHELLS or language in {"source", "."}:
                for part in _shell_lines(text):
                    if hit := self.command(part[1], [*folders, path.parent][:16], depth + 1):
                        return hit
        return ""

    def _line(self, text: str, language: str) -> int:
        """The number of the first line that deletes, or 0."""
        if language in _SHELLS or language in {"source", "."}:
            from agent.lean.approvals import catastrophic_command

            for number, line in _shell_lines(text):
                if delete_check.deletes(line, self.pattern) or catastrophic_command(line):
                    return number
            # Code given to an interpreter over several lines is only seen as a whole.
            return 1 if "<<" in text and delete_check.deletes(text, self.pattern) else 0
        code = re.sub(r"(?m)^[ \t]*(?:#|//)[^\n]*", "", text)  # a comment only mentions it; the lines stay in place
        hits = [m.start() for p in (_CODE_DELETE, _BARE_DELETE if language.startswith(_BARE_LANGUAGES) else None)
                if p and (m := p.search(code))]
        return code.count("\n", 0, min(hits)) + 1 if hits else 0

    # ── named scripts ──
    def _package(self, program: str, rest: list[str], folders: list[Path], depth: int) -> str:
        names: list[str] = []
        words = iter(rest)
        for word in words:
            option, _, value = word.partition("=")
            if option in _FOLDER_OPTIONS:
                value = value or next(words, "")
                folders = [self._path(value, folder) for folder in folders]
            elif word == "--":
                break  # the rest is for the script itself
            elif word == "--filter":
                next(words, "")
            elif not word.startswith("-"):
                names.append(word)
        if names and names[0] in {"run", "run-script"}:
            names = names[1:]
        if not names:
            return ""
        name = {"t": "test", "tst": "test", "i": "install", "ci": "install"}.get(names[0], names[0])
        for path in self._existing("package.json", folders):
            try:
                scripts = json.loads(_start(path))["scripts"]
                wanted = [n for n in (f"pre{name}", name, f"post{name}", *(["prepare"] if name == "install" else []))
                          if isinstance(scripts.get(n), str)]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            for each in wanted:
                if (path, each) in self.seen:
                    continue
                self.seen.add((path, each))
                if delete_check.deletes(scripts[each], self.pattern):
                    return f'the "{each}" script in package.json can delete or overwrite files'
                if hit := self.command(scripts[each], [path.parent], depth + 1):
                    return hit
        return ""

    def _make(self, rest: list[str], folders: list[Path], depth: int) -> str:
        files, goals, words = ["GNUmakefile", "makefile", "Makefile"], [], iter(rest)
        for word in words:
            if _CHECKS_ONLY["make"].fullmatch(word):
                return ""
            if word in {"-C", "-f"}:
                value = next(words, "")
                if word == "-f":
                    files = [value]
                else:
                    folders = [self._path(value, folder) for folder in folders]
            elif not word.startswith("-") and "=" not in word:
                goals.append(word)
        for path in [p for file in files for p in self._existing(file, folders)][:1]:
            try:
                rules = _rules(_start(path))
            except OSError:
                return ""
            goals = goals or [next((name for name in rules if not name.startswith(".")), "")]
            while goals:
                goal = goals.pop(0)
                if (path, goal) in self.seen or goal not in rules:
                    continue
                self.seen.add((path, goal))
                needs, recipe = rules[goal]
                goals += needs
                for line in recipe:
                    if delete_check.deletes(line, self.pattern):
                        return f'"{goal}" in {path.name} can delete or overwrite files'
                    if hit := self.command(line, folders, depth + 1):
                        return hit
        return ""


def _start(path: Path) -> str:
    with path.open(encoding="utf-8", errors="replace") as handle:
        return handle.read(_MAX_BYTES)


def _without_output(words: list[str]) -> list[str]:
    """The words without where output goes (`> log.txt`, `./clean.sh>log.txt`), and `bash<clean.sh` as two words."""
    out: list[str] = []
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if re.search(r"\s", word):  # quoted text, not a redirection
            out.append(word)
            continue
        name, sign, target = re.fullmatch(r"([^<>]*)([<>]*)(.*)", word, re.S).groups()
        if name and not (sign and name.isdigit()):
            out.append(name)
        if sign.startswith("<") and target:
            out.append(target)
        skip = sign.startswith(">") and not target
    return out


def _language(name: str, text: str) -> str:
    """What `./name` is run by: its first line says, else its ending, else a shell."""
    first = text.split("\n", 1)[0]
    if first.startswith("#!"):
        words = [delete_check._base(w) for w in first[2:].split() if not w.startswith("-") and "=" not in w]
        return next((w for w in words if w != "env"), "sh")
    ending = name.rsplit(".", 1)[-1].lower()
    return {"py": "python", "js": "node", "mjs": "node", "cjs": "node", "ts": "node", "pl": "perl", "rb": "ruby",
            "php": "php"}.get(ending, "sh")


def _shell_lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line with its number, continued lines joined. By line, because an apostrophe in a comment would
    otherwise hide everything up to the next one."""
    held, start = "", 0
    for number, line in enumerate(text.splitlines(), 1):
        start = start or number
        if line.endswith("\\"):
            held += line[:-1] + " "
            continue
        line, held = held + line, ""
        if line.strip() and not line.lstrip().startswith("#"):
            yield start, line
        start = 0
    if held.strip():
        yield start, held


def _rules(text: str) -> dict[str, tuple[list[str], list[str]]]:
    """A makefile's targets: what each needs, and its commands."""
    rules: dict[str, tuple[list[str], list[str]]] = {}
    text = re.sub(r"\$[({]MAKE[)}]", "make", re.sub(r"\$[({]RM[)}]", "rm -f", text))
    current: list[str] = []
    for _number, line in _shell_lines(text):
        if line.startswith("\t"):
            for name in current:
                rules[name][1].append(line.strip().lstrip("@-+ "))
        elif match := re.match(r"([^\s:=#][^:=#]*)::?(?!=)([^=]*)$", line):
            needs, _, inline = match[2].partition(";")
            current = match[1].split()
            for name in current:
                rules.setdefault(name, ([], []))
                rules[name][0].extend(needs.split())
                if inline.strip():
                    rules[name][1].append(inline.strip())
        elif not line[0].isspace():
            current = []
    return rules
