"""Does a shell command delete files, however the delete is spelled?

The approval check matched `rm` only as a bare word, so `/bin/rm`, `\\rm`, `"rm"`, `r''m`, an alias, `sh -c 'rm …'`,
`python -c "shutil.rmtree(…)"` and `rsync --delete` deleted the owner's files with no card (#452). This reads the
command the way a shell does: split into simple commands, quotes and backslashes removed, the program's folder
dropped. It then looks at which program each one runs, and inside strings that a shell or an interpreter will run.

Text that only mentions a delete (`grep "shutil.rmtree" src`) is not a delete: inline-code patterns count only when
an interpreter is given code on the command line or on its input.

Limits: it reads the command, not the files it runs, so `python cleanup.py`, `make clean` and a program name
decoded at run time (`echo cm0= | base64 -d | sh`) are not seen. Overwriting files is overwrite_scope.py's job.
"""
from __future__ import annotations

import re
import shlex
from typing import Iterator

REMOVERS = frozenset({"rm", "rmdir", "unlink", "shred", "truncate", "rimraf", "trash", "trash-put", "del-cli"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "eval", "su", "watch"})
# Programs that run the program named in their arguments.
_RUNNERS = frozenset({
    "sudo", "doas", "env", "nohup", "nice", "ionice", "stdbuf", "setsid", "command", "builtin", "exec", "time", "uv", "poetry", "pipx",
    "timeout", "xargs", "parallel", "busybox", "toybox", "chroot", "strace", "npx", "bunx", "pnpx", "pnpm", "yarn", "bun", "shx",
})
_KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "{"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")
_INTERPRETER = re.compile(r"(?i)^(?:python[\d.]*|pypy[\d.]*|node|nodejs|deno|bun|perl[\d.]*|ruby[\d.]*|php[\d.]*)$")
# The flag that puts code on the command line, per interpreter; "-" (and a here-document) is code on its input.
_INLINE_FLAGS = (
    (("python", "pypy"), re.compile(r"^-[a-zA-Z]*c$")),
    (("node", "deno", "bun"), re.compile(r"^(?:-[a-z]*[ep]|--eval|--print|eval)$")),
    (("perl", "ruby"), re.compile(r"^-[a-zA-Z0-9]*[eE]$")),
    (("php",), re.compile(r"^-[a-z]*r$")),
)
_INLINE_DELETE = re.compile(
    r"""(?x)
    \brmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs|system|popen)\b|\.(?:unlink|rmdir)\s*\(|\bsend2trash\b
    |\bsubprocess\b[^\n]*\b(?:rm|rmdir|unlink|shred)\b
    |\bfrom\s+os\s+import\b[^\n;]*\b(?:remove|unlink|rmdir|removedirs|system|popen)\b
    |\b(?:rmSync|rmdirSync|unlinkSync|rimraf)\b|\bfs(?:\.promises)?\.(?:rm|rmdir|unlink)\b
    |\brequire\(\s*['"](?:node:)?child_process|\bexecSync\b
    |\bFileUtils\.(?:rm|remove)\w*|\b(?:File|Dir|Pathname)\.(?:delete|unlink|rmdir)\b
    """
)
# Perl and Ruby call these with no module name; Python and JavaScript use the words for other things.
_PERL_RUBY_DELETE = re.compile(r"\b(?:unlink|rmdir|remove_tree|system|exec)\b|`|%x")
# `const {rm} = require('fs/promises'); rm('src')`, and Deno's own.
_JS_DELETE = re.compile(r"(?<![\w$])(?:rm|rmdir|unlink)\s*\(|\bDeno\.remove(?:Sync)?\b")
_PHP_DELETE = re.compile(r"\b(?:unlink|rmdir)\s*\(|\b(?:system|exec|shell_exec|passthru|popen)\s*\([^)]*\b(?:rm|rmdir|unlink|shred)\b")
_AWK = frozenset({"awk", "gawk", "mawk", "nawk"})
_AWK_SYSTEM = re.compile(r"\bsystem\s*\(\s*\"((?:[^\"\\]|\\.)*)")
_FD_EXEC = frozenset({"-x", "--exec", "-X", "--exec-batch"})
_RSYNC_DELETE = re.compile(r"^--(?:delete|del$|remove-source-files)")
_GIT_VALUE_FLAGS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_SEPARATORS = set(";&|()\n")
_SUBSTITUTION = re.compile(r"\$\(|`")
_MAX_DEPTH = 5


def _tokens(command: str) -> list[str]:
    """The command's words with quoting removed, and its separators as words of their own."""
    text = command.replace("\\\n", " ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        # An unclosed quote (an apostrophe in a here-document, say): drop the quoting and split plainly.
        bare = re.sub(r"['\"\\]", "", text)
        return [part for part in re.split(r"([;&|()\n]+)|[ \t\r]+", bare) if part]


def _base(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def simple_commands(command: str) -> Iterator[list[str]]:
    """Each simple command as [program, arguments…]: assignments and shell keywords before it are dropped."""
    words: list[str] = []
    for token in [*_tokens(command), ";"]:
        if token and set(token) <= _SEPARATORS:
            if words:
                yield words
            words = []
        elif words or not (token in _KEYWORDS or _ASSIGNMENT.match(token)):
            words.append(token)


def normalized(command: str) -> str:
    """The command with quoting and program folders removed, for patterns that expect plain spelling. Strings that
    a shell would run are added after it."""
    parts: list[str] = []
    _collect(command or "", parts, 0)
    return " ; ".join(parts)


def _collect(command: str, parts: list[str], depth: int) -> None:
    for words in simple_commands(command):
        program = _base(words[0])
        parts.append(" ".join([program, *words[1:]]))
        if depth < _MAX_DEPTH:
            for inner in _scripts(program, words):
                _collect(inner, parts, depth + 1)


def _scripts(program: str, words: list[str]) -> Iterator[str]:
    """Strings among a simple command's words that a shell will run."""
    shell = program in _SHELLS or (program in _RUNNERS | {"find", "fd", "fdfind"} and any(_base(w) in _SHELLS for w in words[1:]))
    for word in words:
        if program in _AWK:
            for match in _AWK_SYSTEM.finditer(word):
                yield match[1]
        if shell and word is not words[0] and re.search(r"\s", word):
            yield word
        elif program == "alias" and "=" in word:
            yield word.split("=", 1)[1]
        for match in _SUBSTITUTION.finditer(word):
            yield word[match.end():].rstrip(")`")
            break  # what follows the first one includes the rest


def _git_words(words: list[str]) -> list[str]:
    """`git -C sub -c a=b clean` as `git clean`."""
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in _GIT_VALUE_FLAGS else rest[1:]
    return ["git", *rest]


def _inline_interpreter(words: list[str], command: str) -> str:
    """The interpreter this simple command gives code to directly, or "". `python -m pytest -p x` and
    `python script.py -c` run files: only the options before the script or module count."""
    start = 0 if _base(words[0]) not in _RUNNERS or _base(words[0]) == "bun" else 1
    for at, word in enumerate(words[start:], start):
        name = _base(word).lower()
        if not _INTERPRETER.match(name):
            if start:
                continue
            return ""
        flag = next(pattern for names, pattern in _INLINE_FLAGS if name.startswith(names))
        bare = True  # no script or module named: the code comes from the input
        for arg in words[at + 1:]:
            if flag.match(arg) or arg == "-":
                return name
            if not arg.startswith("-") or arg == "-m":
                bare = arg.startswith(("<", ">")) or arg.isdigit()
                break
        return name if bare and "<<" in command else ""
    return ""


def _computed(words: list[str], command: str) -> bool:
    """A remover whose name the shell works out: `x=rm; $x -rf src`, `$(which rm) -rf src`."""
    variable = re.fullmatch(r"\$\{?(\w+)\}?", words[0])
    if variable and re.search(rf"\b{variable[1]}=['\"]?(?:\S*/)?(?:rm|rmdir|unlink|shred)\b", command):
        return True
    return (_base(words[0]) in {"which", "type", "command"} and "$(" in command
            and any(_base(arg) in REMOVERS for arg in words[1:]))


def computed_remover(command: str) -> bool:
    """Some part of the command runs a remover whose name the shell works out."""
    return "$" in command and any(_computed(words, command) for words in simple_commands(command))


def _moves_away(program: str, args: list[str]) -> bool:
    """Everyday tools that delete, or overwrite a file, through one of their options."""
    if program in {"fd", "fdfind"}:
        return any(flag in _FD_EXEC and _base(target) in REMOVERS for flag, target in zip(args, args[1:]))
    if program == "find":  # writes its list over the file named next
        return any(re.fullmatch(r"-fprint(?:0|f)?|-fls", flag) and not target.startswith("/dev/")
                   for flag, target in zip(args, args[1:]))
    if program == "gio":
        return args[:1] in (["trash"], ["remove"]) and not {"--list", "--restore"} & set(args)
    if program == "npm":
        return args[:1] in (["exec"], ["x"]) and any(_base(arg) in REMOVERS for arg in args)
    if program == "tar":
        return any(arg.startswith("--remove-f") for arg in args)
    if program == "zip":
        return any(re.fullmatch(r"-[A-Za-z]*m[A-Za-z]*|--move", arg) for arg in args)
    return False


def _removes(words: list[str], command: str) -> bool:
    program, args = _base(words[0]), words[1:]
    if program in REMOVERS and words[0] != f"./{program}":
        return True
    if program in _RUNNERS and any(_base(arg) in REMOVERS for arg in args):
        return True
    if program == "find" and ("-delete" in args or any(
            flag in {"-exec", "-execdir", "-ok", "-okdir"} and _base(target) in REMOVERS
            for flag, target in zip(args, args[1:]))):
        return True
    if program == "rsync" and any(_RSYNC_DELETE.match(arg) for arg in args):
        return True
    if _computed(words, command) or _moves_away(program, args):
        return True
    interpreter = _inline_interpreter(words, command)
    if interpreter:
        return bool(_INLINE_DELETE.search(command)
                    or interpreter.startswith(("node", "deno", "bun")) and _JS_DELETE.search(command)
                    or interpreter.startswith("php") and _PHP_DELETE.search(command)
                    or interpreter.startswith(("perl", "ruby")) and _PERL_RUBY_DELETE.search(command))
    return False


def deletes(command: str, pattern: re.Pattern | None = None, _depth: int = 0) -> bool:
    """True when some part of the command deletes files. `pattern` adds the caller's own list of commands: it is
    matched against the start of each simple command, plainly spelled."""
    command = command or ""
    for words in simple_commands(command):
        if _removes(words, command):
            return True
        if pattern is not None:
            plain = _git_words(words) if _base(words[0]) == "git" else [_base(words[0]), *words[1:]]
            if pattern.match(" ".join(plain) + " "):
                return True
        if _depth < _MAX_DEPTH:
            if any(deletes(inner, pattern, _depth + 1) for inner in _scripts(_base(words[0]), words)):
                return True
        elif any(_SUBSTITUTION.search(word) for word in words) and re.search(r"\b(?:rm|rmdir|unlink|shred)\b", command):
            return True  # nested too deeply to read: a remover is named in it, so ask
    return False
