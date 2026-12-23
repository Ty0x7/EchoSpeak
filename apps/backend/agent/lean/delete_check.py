"""Does a shell command delete files, however the delete is spelled?

The approval check matched `rm` only as a bare word, so `/bin/rm`, `\\rm`, `"rm"`, `r''m`, an alias, `sh -c 'rm …'`,
`python -c "shutil.rmtree(…)"` and `rsync --delete` deleted the owner's files with no card (#452). This reads the
command the way a shell does: split into simple commands, quotes and backslashes removed, the program's folder
dropped. It then looks at which program each one runs, and inside strings that a shell or an interpreter will run.

Text that only mentions a delete (`grep "shutil.rmtree" src`) is not a delete: inline-code patterns count only when
an interpreter is given code on the command line or on its input. `acting` leaves such text out for the checks that
search a command's raw words: a grep for a delete, a commit message about one and a dry run are not refused or asked
about. It only leaves out what it can read completely; anything else is searched whole, as before.

Limits: it reads the command, not the files it runs, so `python cleanup.py`, `make clean` and a program name
decoded at run time (`echo cm0= | base64 -d | sh`) are not seen. Overwriting files is overwrite_scope.py's job.
"""
from __future__ import annotations

import os
import re
import shlex
from typing import Iterator

REMOVERS = frozenset({"rm", "rmdir", "unlink", "shred", "truncate", "rimraf", "trash", "trash-put"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "eval", "su", "watch"})
# Programs that run the program named in their arguments.
_RUNNERS = frozenset({
    "sudo", "doas", "env", "nohup", "nice", "ionice", "stdbuf", "setsid", "command", "builtin", "exec", "time", "uv", "poetry", "pipx",
    "timeout", "xargs", "parallel", "busybox", "toybox", "chroot", "strace", "npx", "bunx", "pnpx", "pnpm", "yarn", "bun",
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
    |\b(?:rmSync|rmdirSync|unlinkSync|rimraf)\b|\bfs(?:\.promises)?\.(?:rm|rmdir|unlink)\b
    |\brequire\(\s*['"](?:node:)?child_process|\bexecSync\b
    |\bFileUtils\.(?:rm|remove)\w*|\b(?:File|Dir|Pathname)\.(?:delete|unlink|rmdir)\b
    """
)
# Perl and Ruby call these with no module name; Python and JavaScript use the words for other things.
_PERL_RUBY_DELETE = re.compile(r"\b(?:unlink|rmdir|remove_tree|system|exec)\b|`|%x")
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
    shell = program in _SHELLS or (program in _RUNNERS and any(_base(w) in _SHELLS for w in words[1:]))
    for word in words:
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
    start = 0 if _base(words[0]) not in _RUNNERS else 1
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


def _removes(words: list[str], command: str) -> bool:
    program, args = _base(words[0]), words[1:]
    if program in REMOVERS and words[0] != f"./{program}":
        return True
    if program in _RUNNERS and any(_base(arg) in REMOVERS for arg in args) and not _only_names(words):
        return True
    if program == "find" and ("-delete" in args or any(
            flag in {"-exec", "-execdir", "-ok", "-okdir"} and _base(target) in REMOVERS
            for flag, target in zip(args, args[1:]))):
        return True
    if program == "rsync" and any(_RSYNC_DELETE.match(arg) for arg in args):
        return True
    # A program name the shell works out: `x=rm; $x -rf src`, `$(which rm) -rf src`.
    variable = re.fullmatch(r"\$\{?(\w+)\}?", words[0])
    if variable and re.search(rf"\b{variable[1]}=['\"]?(?:\S*/)?(?:rm|rmdir|unlink|shred)\b", command):
        return True
    if program in {"which", "type", "command"} and "$(" in command and any(_base(arg) in REMOVERS for arg in args):
        return True
    interpreter = _inline_interpreter(words, command)
    if interpreter:
        return bool(_INLINE_DELETE.search(command)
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


# ── text that only mentions a delete ───────────────────────────────────

# Programs that print, search or store their arguments and input and never run them.
_TEXT = frozenset({
    "grep", "egrep", "fgrep", "rg", "echo", "printf", "cat", "head", "tail", "wc", "ls", "cut", "tr", "sort", "uniq", "nl",
    "tee", "diff", "cmp", "cd", "pwd", "true", "stat", "basename", "dirname", "mkdir", "touch", "which", "type",
})
_TEXT_GIT = frozenset({"grep", "log", "show", "diff", "status", "commit", "tag", "blame", "shortlog", "add", "rev-parse"})
# Options that make one of them run a program after all, or write a file (printf -v evaluates its variable name).
_RUNS_ONE = {
    "rg": re.compile(r"--pre(?:=|$)|--hostname-bin"), "sort": re.compile(r"--c|-[a-zA-Z]*o|--o"), "printf": re.compile(r"-v"),
    "git": re.compile(r"-[A-Za-z]*O|--o[pu]|--ext"), "pytest": re.compile(r"--b|-o|--ov"),
}
_FIND_ACTS = re.compile(r"-(?:delete|ok|okdir|fprint0?|fprintf|fls)")
_XARGS_PLAIN = re.compile(r"-0|-r|-t|--null|--no-run-if-empty|-[nPL]\d+")
# Words that open or close a block: the output of everything inside one can go to a shell (`{ …; } | sh`).
_BLOCK = frozenset("! [[ ]] { } case coproc do done elif else esac fi for function if in select then time until while".split())
_READ_SEPARATOR = re.compile(r"\|\||&&|\|&|;;?|[|&\n]")
_READ_REDIRECT = re.compile(r"<<<|<<-?|<&|>&|>>|>\||<>|<|>")
_HERE_WORD = re.compile(r"[ \t]*(['\"]?)(\w+)\1(?=[\s;&|<>]|$)")
# `"$(cat <<'EOF' … EOF\n)"`, the usual way to pass a long commit message: a substitution that is only text.
_HERE_TEXT = re.compile(r"\$\(cat <<[ \t]?'(\w+)'\n(.*?)^\1\n[ \t]*\)", re.S | re.M)
_EXPANDS = re.compile(r"`|\$[({\[]|\\\n")  # a joined line can also end the document early


def _read_plainly(command: str) -> tuple[list[tuple[str, list[list[str]]]], bool, bool] | None:
    """The command's pipelines as (text, simple commands), whether it writes a file, and whether it has a
    here-document. None when any part could mean something else to a shell than what is read here: a substitution, a
    group, a comment, an unclosed quote."""
    pipelines: list[tuple[str, list[list[str]]]] = []
    commands: list[list[str]] = []
    words: list[str] = []
    word: str | None = None
    quote = redirect = ""
    here: tuple[str, bool, bool] | None = None  # delimiter, tabs stripped, literal body
    writes = documents = piped = False  # piped: the last separator was a pipe, which goes on after a line end
    start = at = 0

    def end_word() -> None:
        nonlocal word, redirect, writes
        if word is None:
            return
        if redirect:
            writes = writes or ">" in redirect and not (word.isdigit() or word in {"-", "/dev/null"})
            redirect = ""
        else:
            words.append(word)
        word = None

    while at < len(command):
        char = command[at]
        if char == "\n" and quote and here:
            return None
        if quote == "'":
            if char == "'":
                quote = ""
            else:
                word += char
            at += 1
        elif char == "`" or char == "$" and command[at + 1:at + 2] in {"(", "{", "["}:
            text = _HERE_TEXT.match(command, at)
            if not text or text[1] in text[2].split("\n"):
                return None
            word = (word or "") + text[2]
            at = text.end()
        elif char == "\\":
            after = command[at + 1:at + 2]
            if not after:
                return None
            if after != "\n":
                word = (word or "") + (char if quote and after not in '"\\$`' else "") + after
            at += 2
        elif quote:
            if char == '"':
                quote = ""
            else:
                word += char
            at += 1
        elif char == "$" and command[at + 1:at + 2] in {"'", '"'} or char in "()" or char == "#" and word is None:
            return None
        elif char in "'\"":
            quote, word = char, word or ""
            at += 1
        elif char in " \t":
            end_word()
            at += 1
        elif char in "<>" or command.startswith("&>", at):
            if word is not None and word.isdigit():
                word = None  # `2>`: the number is a descriptor
            end_word()
            if redirect:
                return None
            operator = _READ_REDIRECT.match(command, at + (char == "&"))
            at = operator.end()
            if operator[0] in {"<<", "<<-"}:
                name = _HERE_WORD.match(command, at)
                if not name or here:
                    return None
                here, documents = (name[2], operator[0] == "<<-", bool(name[1])), True
                at = name.end()
            else:
                redirect = operator[0]
        elif separator := _READ_SEPARATOR.match(command, at):
            end_word()
            if redirect:
                return None
            piped = separator[0] in {"|", "|&"} or piped and not words and char == "\n"
            if words:
                commands.append(words)
                words = []
            if not piped:
                if commands:
                    pipelines.append((command[start:at], commands))
                    commands = []
                start = separator.end()
            at = separator.end()
            if char == "\n" and here:
                delimiter, tabs, literal = here
                here, body = None, at
                while True:
                    if at >= len(command):
                        return None
                    line_end = command.find("\n", at)
                    line_end = len(command) if line_end < 0 else line_end
                    line = command[at:line_end]
                    at = min(line_end + 1, len(command))
                    if (line.lstrip("\t") if tabs else line) == delimiter:
                        break
                if not literal and _EXPANDS.search(command, body, at):
                    return None
                start = start if piped else at
        else:
            word = (word or "") + char
            at += 1
    end_word()
    if quote or redirect or here:
        return None
    if words:
        commands.append(words)
    if commands:
        pipelines.append((command[start:], commands))
    for words in (words for _, commands in pipelines for words in commands):
        writes = writes or "tee" in words or words[0] == "uniq" and len([w for w in words if not w.startswith("-")]) > 2
    return pipelines, writes, documents


def _plain_name(word: str) -> str:
    return re.sub(r"^(?:/usr)?/bin/", "", word)


def _unwrapped(words: list[str]) -> list[str]:
    """`timeout 60 pytest`, `time pytest`, `uv run pytest` and `python -m pytest` as `pytest`."""
    if words[0] == "time":
        words = words[1:]
    elif words[0] == "timeout" and len(words) > 1 and re.fullmatch(r"\d+[smhd]?", words[1]):
        words = words[2:]
    if words[:2] in (["uv", "run"], ["poetry", "run"]):
        words = words[2:]
    if len(words) > 2 and re.fullmatch(r"python[\d.]*", _base(words[0])) and words[1:3] == ["-m", "pytest"]:
        words = words[2:]
    return words


def _only_names(words: list[str]) -> bool:
    """A program that runs another one, where the remover's name is only an argument: `timeout 60 pytest -k rm`,
    `time make rm`, `uv add rm`, `command -v rm`."""
    if words[0] in {"uv", "poetry", "pnpm", "yarn", "bun"} and words[1:2] in (["add"], ["remove"]):
        return True
    return _unwrapped(words)[:1] == ["make"] or _only_text(words, False, 0)


def _dry_run(words: list[str]) -> bool:
    """`git clean -n` and `rsync -n --delete`, with only options known to leave it a dry run."""
    dry, value = False, False
    git = words[0] == "clean"
    for word in words[1:]:
        if value:
            value = False
        elif not word.startswith("-"):
            continue
        elif word == "--" and git:
            break
        elif word == "--dry-run" or re.fullmatch(r"-[ndxXfq]+" if git else r"-[nabcghiloprtuvxzhACDHPSWX]+", word):
            dry = dry or word == "--dry-run" or "n" in word
        elif git or not re.fullmatch(r"--(?:delete(?:-\w+)*|itemize-changes|stats|progress|verbose|archive|(?:ex|in)clude(?:=.*)?)", word):
            return False
        else:
            value = word in {"--exclude", "--include"}
    return dry


def _only_text(words: list[str], writes: bool, depth: int) -> bool:
    """This simple command prints, searches or stores text, or is a dry run: nothing in its words is run."""
    if words[:1] == ["command"] and words[1:2] in (["-v"], ["-V"]):
        return True
    words = _unwrapped(words) or words
    if words[0] == "pytest":  # runs the project's tests: fine unless this same command just wrote one
        return not writes and not any(_RUNS_ONE["pytest"].match(word) for word in words)
    program, args = _plain_name(words[0]), words[1:]
    if program in {"sh", "bash", "dash", "zsh"}:
        return (not writes and len(args) == 2 and args[0] in {"-c", "-lc"} and depth < _MAX_DEPTH
                and acting(args[1], depth + 1) == "")
    if program == "git":
        while args[:1] == ["--no-pager"] or args[:1] == ["-C"]:
            args = args[1:] if args[0] == "--no-pager" else args[2:]
        # A file this command wrote could be a hook or git's own settings, which git then runs.
        if writes or not args:
            return False
        sub, flags = args[0], {word for word in args[1:] if word.startswith("-")}
        if sub == "clean":
            return _dry_run(args)
        if sub == "rm":  # --cached: only out of git, the file stays
            return "--cached" in flags and flags <= {"--cached", "-r", "-f", "-q", "--quiet", "--force", "--ignore-unmatch"}
        if sub == "restore":  # --staged: only the index
            return bool(flags & {"--staged", "-S"}) and flags <= {"--staged", "-S", "-q", "--quiet"}
        return sub in _TEXT_GIT and not any(_RUNS_ONE["git"].match(word) for word in args[1:])
    if program == "rsync":
        return _dry_run(words)
    if program == "xargs":
        while args and _XARGS_PLAIN.fullmatch(args[0]):
            args = args[1:]
        return bool(args) and _plain_name(args[0]) in _TEXT - _RUNS_ONE.keys() - {"tee"}
    if program == "find":
        at = 0
        while at < len(args):
            if _FIND_ACTS.fullmatch(args[at]):
                return False
            if args[at] in {"-exec", "-execdir"}:
                end = next((n for n in range(at + 1, len(args)) if args[n] == ";" or args[n - 1:n + 1] == ["{}", "+"]), 0)
                if not end or _plain_name(args[at + 1]) not in _TEXT - _RUNS_ONE.keys() - {"tee"}:
                    return False
                at = end
            at += 1
        return True
    return program in _TEXT and not (program in _RUNS_ONE and any(_RUNS_ONE[program].match(word) for word in args))


def acting(command: str, _depth: int = 0) -> str:
    """The command without the parts that only print, search or store text: "" when that is all it does. Returned
    whole when it can't be read plainly, or when such text could reach a shell (a pipe, a block, a file it writes)."""
    command = command or ""
    read = _read_plainly(command) if os.name == "posix" else None  # PowerShell quotes differently
    if read is None:
        return command
    pipelines, writes, documents = read
    left = [text for text, commands in pipelines if not all(_only_text(words, writes, _depth) for words in commands)]
    if not left:
        return ""
    if writes or documents or any(words[0] in _BLOCK for _, commands in pipelines for words in commands):
        return command
    return " ; ".join(left)
