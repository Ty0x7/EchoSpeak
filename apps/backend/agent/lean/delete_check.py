"""Does a shell command delete files, however the delete is spelled?

The approval check matched `rm` only as a bare word, so `/bin/rm`, `\\rm`, `"rm"`, `r''m`, an alias, `sh -c 'rm …'`,
`python -c "shutil.rmtree(…)"` and `rsync --delete` deleted the owner's files with no card (#452). This reads the
command the way a shell does: split into simple commands, quotes and backslashes removed, the program's folder
dropped. It then looks at which program each one runs, and inside strings that a shell or an interpreter will run.

Text that only mentions a delete (`grep "shutil.rmtree" src`) is not a delete: inline-code patterns count only when
an interpreter is given code on the command line or on its input. Other checks search a command's raw words. They skip
that only when `only_text` can prove that the whole command prints, searches or stores text.

Limits: it reads the command, not the files it runs (script_deletes.py does that), and a program name decoded at run
time (`echo cm0= | base64 -d | sh`) is not seen. Overwriting files is overwrite_scope.py's job, except git commands that
throw away uncommitted work (`git checkout .`), which count here as deletes: git keeps no copy. `git checkout name`
counts when the name is written like a path, not like a branch.
"""
from __future__ import annotations

import os
import re
import shlex
from typing import Any, Iterator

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
_GIT_VALUE_FLAGS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"})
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


# Short options whose value can be attached (`-bfix`): the letters after one are its value, not options.
_GIT_ATTACHED = {"checkout": "bBU", "switch": "cC", "stash": "mS", "reset": "U", "branch": "u"}
_GIT_VALUES = {"checkout": frozenset({"-b", "-B", "--orphan", "--conflict", "-U", "--unified", "--inter-hunk-context"})}
_REDIRECT = re.compile(r"\d*(?:>>?|<|>\|)")
# One name given to `git checkout`: a path when it is ".", ends in "/", has a wildcard or a file extension.
_LOOKS_LIKE_PATH = re.compile(r"\.{1,2}(?:/.*)?|/.*|:[/(!].*|.*/|.*[*?\[].*|(?:.*/)?[^/]*\.(?!x$)[A-Za-z]\w*")
_VERSION = re.compile(r"(?:.*/)?[vV]?\d+(?:\.\d+)*\.(?:x|rc|alpha|beta|dev|pre|post)\w*")


def has_long(options: list[str], *names: str) -> bool:
    """One of these long options is given. Git also takes the start of one: `--forc`, `--ha`. A redirect can be attached."""
    return any(len(o) > 2 and name.startswith(o) for o in (re.split("[=<>]", o)[0] for o in options) for name in names)


def _without_redirects(words: list[str], kept: frozenset[str] = frozenset()) -> list[str]:
    plain: list[str] = []
    skip = False
    for word in words:
        redirect = None if word in kept else _REDIRECT.match(word)
        if not skip and not redirect:
            name = word if word in kept else re.split(r"[<>]", word, maxsplit=1)[0]
            plain.append(name)
            redirect = _REDIRECT.match(word, len(name))  # `stash>log`: attached to the word before it
        skip = bool(redirect and redirect.end() == len(word))  # `> file`: the next word is its target
    return plain


def _git_discards(words: list[str], piped: bool = False, command: str = "") -> bool:
    """`git …` that discards uncommitted work, read both ways when a word may have its `>` inside quotes: as a
    redirect, and as part of the name."""
    bare = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.", "''", command, flags=re.S)
    quoted = frozenset(word for word in words if re.search("[<>]", word) and word not in bare)
    return _discards(_without_redirects(words), piped) or bool(quoted) and _discards(
        _without_redirects(words, quoted), piped)


def _discards(plain: list[str], piped: bool) -> bool:
    """`git …` that throws away uncommitted work, or takes it out of the folder (`git stash`), whatever the order of
    its options. Making or switching a branch, and commands that only touch the index, are not. ``piped``: xargs adds
    paths at the end."""
    sub, *args = _git_words(plain)[1:] or [""]
    cut = args.index("--") if "--" in args else len(args)
    options, names, paths = [], [], args[cut + 1:]
    for at, arg in enumerate(args[:cut]):
        if arg.startswith("-") and arg != "-":
            options.append(arg)
        elif not (at and args[at - 1] in _GIT_VALUES.get(sub, ())):
            names.append(arg)
    letters = ""
    for option in options:
        if not option.startswith("--"):
            letters += re.split(f"[{_GIT_ATTACHED.get(sub, '=')}]", option[1:])[0]

    def has(*long: str) -> bool:
        return has_long(options, *long)

    forced = "f" in letters or has("--force")
    if sub == "checkout":
        if forced or paths or "p" in letters or has("--patch", "--ours", "--theirs", "--pathspec-from-file"):
            return True
        if any(re.match(r"-[a-zA-Z]*[bB]", o) for o in options if not o.startswith("--")) or has("--orphan"):
            return False  # makes a branch: the name after it is where it starts
        # `git checkout HEAD src` names a commit and then paths.
        return piped or len(names) > 1 or any(
            _LOOKS_LIKE_PATH.fullmatch(n) and not _VERSION.fullmatch(n) for n in names)
    if sub == "switch":
        return forced or has("--discard-changes")
    if sub == "reset":
        return has("--hard", "--merge")
    if sub == "stash":
        return not args or args[0].startswith("-") or args[0] in {"push", "save", "drop", "clear"}
    if sub == "worktree":
        return names[:1] == ["remove"] and forced
    if sub == "branch":
        return "D" in letters or forced and ("d" in letters or has("--delete"))
    return False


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
    """Some part of the command runs a remover whose name the shell works out. `which rm` alone only says where it is."""
    looked_up = re.search(r"\$\([^)]*\b(?:which|type|command)\b", command)
    return "$" in command and any(_computed(words, command) and (looked_up or words[0].startswith("$"))
                                  for words in simple_commands(command))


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


def _removes(words: list[str], command: str, git_discards: bool = True) -> bool:
    program, args = _base(words[0]), words[1:]
    if program in REMOVERS and words[0] != f"./{program}":
        return True
    if program in _RUNNERS and any(_base(arg) in REMOVERS for arg in args):
        return True
    if program == "find" and ("-delete" in args or any(
            flag in {"-exec", "-execdir", "-ok", "-okdir"} and _base(target) in REMOVERS
            for flag, target in zip(args, args[1:]))):
        return True
    if git_discards and (program == "git" or program in _RUNNERS):
        git = next((at for at, word in enumerate(words) if _base(word) == "git"), None)
        if git is not None and _git_discards(words[git:], piped=program in {"xargs", "parallel"}, command=command):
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


def deletes(command: str, pattern: re.Pattern | None = None, _depth: int = 0, git_discards: bool = True) -> bool:
    """True when some part of the command deletes files. `pattern` adds the caller's own list of commands: it is
    matched against the start of each simple command, plainly spelled. ``git_discards``: throwing away uncommitted work
    counts (`git stash`)."""
    command = command or ""
    for words in simple_commands(command):
        if _removes(words, command, git_discards):
            return True
        if pattern is not None:
            plain = _git_words(words) if _base(words[0]) == "git" else [_base(words[0]), *words[1:]]
            if pattern.match(" ".join(plain) + " "):
                return True
        if _depth < _MAX_DEPTH:
            if any(deletes(inner, pattern, _depth + 1, git_discards) for inner in _scripts(_base(words[0]), words)):
                return True
        elif any(_SUBSTITUTION.search(word) for word in words) and re.search(r"\b(?:rm|rmdir|unlink|shred)\b", command):
            return True  # nested too deeply to read: a remover is named in it, so ask
    return False


# ── commands that only mention a delete ────────────────────────────────
#
# Everything here is a list of what is known to be plain. Whatever isn't on it is searched for deletes as before.

# Programs that print or search their arguments and input: no option of theirs runs a program or writes a file.
_READERS = frozenset({"grep", "egrep", "fgrep", "echo", "cat", "head", "tail", "wc", "ls", "cut", "tr", "nl", "pwd", "true",
                      "stat", "basename", "dirname", "which", "type", "diff", "cmp"})
# Programs that are plain with these arguments only.
_READS_WITH = {
    "rg": re.compile(r"(?!--pre(?:=|$)|--hostname-bin).*", re.S),
    "printf": re.compile(r"(?!-).*", re.S),  # -v evaluates the variable's name
    "sort": re.compile(r"-[bdfghinrsuVz]+|-k[\d.,bdfghinr]+|[^-].*"),
    "uniq": re.compile(r"-[cdiuz]+"),  # a second file name is one it writes
    "mkdir": re.compile(r"-[pv]+|[^-].*"), "touch": re.compile(r"[^-].*"), "cd": re.compile(r"[^-].*"),
}
_GIT_READS = frozenset({"grep", "log", "show", "diff", "status", "commit", "tag", "blame", "shortlog", "add", "rev-parse"})
_GIT_RUNS_OR_WRITES = re.compile(r"-[A-Za-z]*O|--o[pu]|--ext")  # git grep -O and --ext-diff run a program, --output writes
_FIND_ACTS = re.compile(r"-(?:delete|ok|okdir|fprint0?|fprintf|fls)")
_XARGS_PLAIN = re.compile(r"-0|-r|--null|--no-run-if-empty|-[nPL]\d+")
_PYTEST_PLAIN = re.compile(r"-[qvxs]+|-n\d+|--lf|--co|--tb=\w+|--maxfail=\d+|[\w./][\w./:\[\]-]*")
_TIMEOUT = re.compile(r"\d+[smhd]?")
_PYTHON = re.compile(r"(?:\.?venv/bin/|/usr/bin/)?python[\d.]*")

# A file the text may be saved in: source code or a document, on a path with nothing hidden. That leaves out every
# file that is run by itself later: git hooks, shell start-up files, cron, systemd units, autostart entries, make
# files and scripts, which have another ending, none, or a hidden folder. These endings have a few of their own.
_TEXT_FILE = re.compile(
    r"(?:\./)?(?:[\w-][\w.-]*/)*(?!(?:sitecustomize|usercustomize|conftest)\.)[\w-][\w.-]*\.(?:py|js|mjs|cjs|ts|tsx|jsx|vue|svelte|html|css|scss|"
    r"md|markdown|txt|rst|csv|tsv|log|sql|c|h|cc|cpp|hpp|cs|java|kt|go|rs|rb|swift)")
_PLAIN_FOLDER = re.compile(r"/?(?:\./)*(?:[\w-][\w. -]*/)*(?:[\w-][\w. -]*|\.)?")

_READ_SEPARATOR = re.compile(r"\|\||&&|\|&|[|&;\n]")
_READ_REDIRECT = re.compile(r"<<<|<<-?|<&|>&|>>|>\||<|>")
_HERE_WORD = re.compile(r"[ \t]*(['\"]?)(\w+)\1(?=[\s;&|<>]|$)")
# `"$(cat <<'EOF' … EOF\n)"`, the usual way to pass a long commit message: a substitution that is only text.
_HERE_TEXT = re.compile(r"\$\(cat <<[ \t]?'(\w+)'\n(.*?)^\1\n[ \t]*\)", re.S | re.M)
_EXPANDS = re.compile(r"`|\$[({\[]|\\\n")  # a joined line can also end the document early


def _read_plainly(command: str) -> tuple[list[list[str]], list[str]] | None:
    """The simple commands and the files they write to. None when any part could mean something else to a shell than
    what is read here: a substitution, a group, a comment, a joined line, an unclosed quote."""
    commands: list[list[str]] = []
    words: list[str] = []
    written: list[str] = []
    word: str | None = None
    quote = redirect = ""
    here: tuple[str, bool, bool] | None = None  # delimiter, tabs stripped, literal body
    at = 0
    while at <= len(command):
        char = command[at:at + 1]  # "" at the end, which ends the last command
        if quote:
            if not char or char == "\n" and here:
                return None
            if char == quote:
                quote = ""
            elif quote == "'":
                word += char
            elif char == "`" or char == "$" and command[at + 1:at + 2] in {"(", "{", "["}:
                text = _HERE_TEXT.match(command, at)
                if not text or text[1] in text[2].split("\n"):
                    return None
                word += text[2].rstrip("\n")
                at = text.end() - 1
            elif char == "\\":
                at += 1
                after = command[at:at + 1]
                if after in {"", "\n"}:
                    return None
                word += after if after in '"\\$`' else char + after
            else:
                word += char
            at += 1
            continue
        if char == "\\":
            after = command[at + 1:at + 2]
            if not after or after == "\n" and (word is not None or command[at - 1:at] not in {" ", "\t"}):
                return None
            if after != "\n":
                word = (word or "") + after
            at += 2
            continue
        if (char in {"`", "(", ")"} or char == "$" and command[at + 1:at + 2] in {"(", "{", "[", "'", '"'}
                or char == "#" and word is None or char == "{" and command[at + 1:at + 2] != "}"):
            return None
        if char in {"'", '"'}:
            quote, word = char, word or ""
            at += 1
            continue
        both = command.startswith("&>", at)
        operator = _READ_REDIRECT.match(command, at + both)
        separator = _READ_SEPARATOR.match(command, at)
        if not (char in {"", " ", "\t"} or both or operator or separator):
            word = (word or "") + char
            at += 1
            continue
        if operator and word is not None and word.isdigit() and command[at - 1] == word[-1]:
            word = None  # `2>`: the number is a descriptor
        if word is not None:
            if not redirect:
                words.append(word)
            elif ">" in redirect and word != "/dev/null" and not (redirect == ">&" and re.fullmatch(r"[0-9]|-", word)):
                written.append(word)
            word, redirect = None, ""
        if operator:
            if redirect:
                return None
            at = operator.end()
            if operator[0] in {"<<", "<<-"}:
                name = _HERE_WORD.match(command, at)
                if not name or here:
                    return None
                here = name[2], operator[0] == "<<-", bool(name[1])
                at = name.end()
            else:
                redirect = ">" if both else operator[0]
        elif separator or not char:
            if redirect:
                return None
            if words:
                commands.append(words)
                words = []
            at = separator.end() if separator else at + 1
            if here and char != "\n":
                if not char:
                    return None
            elif here:
                delimiter, tabs, literal = here
                here, body = None, at
                while True:
                    if at >= len(command):
                        return None
                    end = command.find("\n", at)
                    end = len(command) if end < 0 else end
                    line = command[at:end]
                    at = end + 1
                    if (line.lstrip("\t") if tabs else line) == delimiter:
                        break
                if not literal and _EXPANDS.search(command, body, end):
                    return None
        else:
            at += 1
    return commands, written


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


def _plain_pytest(args: list[str]) -> bool:
    value = ""
    for arg in args:
        if value:
            if value == "-p" and arg != "no:cacheprovider":
                return False
            value = ""
        elif arg in {"-k", "-m", "-p"}:
            value = arg
        elif not _PYTEST_PLAIN.fullmatch(arg):
            return False
    return not value


def _plain_git(args: list[str]) -> bool:
    while args[:1] == ["--no-pager"] or args[:1] == ["-C"]:
        args = args[1:] if args[0] == "--no-pager" else args[2:]
    sub, flags = args[0] if args else "", {word for word in args[1:] if word.startswith("-")}
    if sub == "clean":
        return _dry_run(args)
    if sub == "rm":  # --cached: only out of git, the file stays
        return "--cached" in flags and flags <= {"--cached", "-r", "-f", "-q", "--quiet", "--force", "--ignore-unmatch"}
    if sub == "restore":  # --staged: only the index
        return bool(flags & {"--staged", "-S"}) and flags <= {"--staged", "-S", "-q", "--quiet"}
    return sub in _GIT_READS and not any(_GIT_RUNS_OR_WRITES.match(word) for word in args[1:])


def _plain_find(args: list[str]) -> bool:
    at = 0
    while at < len(args):
        if _FIND_ACTS.fullmatch(args[at]):
            return False
        if args[at] in {"-exec", "-execdir"}:
            end = next((n for n in range(at + 1, len(args)) if args[n] == ";" or args[n - 1:n + 1] == ["{}", "+"]), 0)
            if not end or args[at + 1] not in _READERS:
                return False
            at = end
        at += 1
    return True


def _unwrapped(words: list[str]) -> list[str]:
    """The command that `time` or `timeout 5` runs."""
    if words[0] == "time":
        return words[1:]
    return words[2:] if words[0] == "timeout" and _TIMEOUT.fullmatch("".join(words[1:2])) else words


def _plain(words: list[str], writes: bool, depth: int) -> bool:
    """This simple command only prints or searches text, or is a dry run. ``writes``: the whole command saves a file."""
    if words[0] == "command":
        return words[1:2] in (["-v"], ["-V"])
    words = _unwrapped(words)
    program, args = re.sub(r"^(?:/usr)?/bin/", "", "".join(words[:1])), words[1:]
    if program in _READERS:
        return True
    if program in _READS_WITH:
        return all(_READS_WITH[program].fullmatch(arg) for arg in args)
    if program == "find":
        return _plain_find(args)
    if program == "xargs":
        while args and _XARGS_PLAIN.fullmatch(args[0]):
            args = args[1:]
        return bool(args) and args[0] in _READERS
    if program == "rsync":
        return _dry_run(words)
    if writes:  # what was just written could be a test, a hook or git's own settings, which the ones below run
        return False
    if program == "git":
        return _plain_git(args)
    if program in {"sh", "bash", "dash", "zsh"}:
        return len(args) == 2 and args[0] in {"-c", "-lc"} and depth < _MAX_DEPTH and _plain_all(args[1], depth + 1, "", False)
    if words[:2] in (["uv", "run"], ["poetry", "run"]):
        words = words[2:]
    if len(words) > 2 and _PYTHON.fullmatch(words[0]) and words[1:3] == ["-m", "pytest"]:
        words = words[2:]
    return words[:1] == ["pytest"] and _plain_pytest(words[1:])


def _plain_all(command: str, depth: int, cwd: str, may_write: bool) -> bool:
    read = _read_plainly(command)
    if read is None:
        return False
    commands, written = read
    if written:
        folders = [cwd, *(folder for words in map(_unwrapped, commands) if words[:1] == ["cd"] for folder in words[1:] or ["~"])]
        if not (may_write and all(map(_PLAIN_FOLDER.fullmatch, folders)) and all(map(_TEXT_FILE.fullmatch, written))):
            return False
    return bool(commands) and all(_plain(words, bool(written), depth) for words in commands)


def only_text(command: str, args: dict[str, Any] | None = None) -> bool:
    """Every part of the command is known to only print, search or store text, so a delete named in it doesn't
    happen: a search for one, a commit message about one, a source file that has one, a dry run. False when any part
    isn't. ``args``: the terminal call's arguments, for the folder it runs in."""
    if os.name != "posix":  # PowerShell quotes differently
        return False
    cwd = str((args or {}).get("cwd") or (args or {}).get("workdir") or "")
    return _plain_all(command or "", 0, cwd, True)
