"""The files a command may change, when the owner has denied changing one.

After a denial, later commands that change the same file are refused. `plain_read` says that a command only shows or
searches text: a list of programs that do nothing else, without the options and redirects that write. Every file named
by any other command counts, and `changed` adds the ones named inside quotes: `python3 -c "open('notes.md','w')"`,
`sh -c 'sed -i d notes.md'`. A file such code only reads doesn't count.

Like delete_check.py, it reads the command, not the files the command runs.
"""
from __future__ import annotations

import re
import shlex

from agent.lean import delete_check

# ── the shell command ──────────────────────────────────────────────────

_READERS = frozenset("""cat head tail nl wc stat file ls dir tree grep egrep fgrep rg echo printf pwd true test [ cd cut tr
comm cmp diff md5sum sha1sum sha224sum sha256sum sha512sum b2sum cksum basename dirname realpath readlink type which jq date
sort uniq find git awk sed more get-content get-childitem gc gci for do done if then else fi { }""".split())
_WRITES_WITH = {
    "sort": re.compile(r"-[A-Za-z]*o.*|--[oc].*"),  # --output, --compress-program
    "tree": re.compile(r"-[A-Za-z]*o.*|--o.*|-R"),
    "find": re.compile(r"-(?:delete|exec|execdir|ok|okdir|fprint.*|fls)"),
    "rg": re.compile(r"--pre(?:=.*)?|--hostname-bin.*"),
    "date": re.compile(r"-[a-z]*s.*|--s.*"),
    "file": re.compile(r"-[a-z]*C.*|--co.*"),
    "awk": re.compile(r".*(?:[>|]|\bsystem\b).*|-[fi].*|--.*", re.S),
    "git": re.compile(r"--o[pu].*|--ext-diff"),
}
_GIT_READS = frozenset({"status", "diff", "log", "show", "blame", "shortlog", "rev-parse", "ls-files"})
_SED_PRINTS = re.compile(r"[\d,$; pq]+")
_KEYWORDS = frozenset({"do", "then", "else", "if", "{"})
_ACTIVATE = re.compile(r"[\w./~-]*\bactivate")
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.", re.S)
_UNREADABLE = re.compile(r"\$\(|`|<<|\$['\"]|[<>]\(|(?:^|[\s;&|()])#")
_OPERATORS = "();<>|&\n"
_HIDE = {ord(char): 0xE000 + at for at, char in enumerate(_OPERATORS)}
_SHOW = {value: chr(key) for key, value in _HIDE.items()}


def _tokens(command: str) -> list[str] | None:
    """Words and operators, with quoted operators left inside their words. None when a part could mean something else."""
    # Quoted text can hold anything, apart from a substitution between double quotes.
    bare = _QUOTED.sub(lambda match: match[0][0] * 2 if match[0][0] == "'" or match[0][0] == '"' and not re.search(
        r"\$\(|`", match[0]) else match[0], command)
    if _UNREADABLE.search(bare) or any(0xE000 <= ord(char) < 0xE000 + len(_OPERATORS) for char in command):
        return None
    text = _QUOTED.sub(lambda match: "" if match[0] == "\\\n" else match[0].translate(_HIDE), command)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=_OPERATORS)
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        return [token if set(token) <= set(_OPERATORS) else token.translate(_SHOW) + "\0" for token in lexer]
    except ValueError:
        return None


def _simple(command: str) -> tuple[list[list[str]], list[str]] | None:
    """The simple commands, and the files their output goes to."""
    tokens = _tokens(command)
    if tokens is None:
        return None
    commands: list[list[str]] = [[]]
    written: list[str] = []
    redirect = ""
    for token in tokens:
        if token.endswith("\0"):  # a word
            word = token[:-1]
            if ">" in redirect and word != "/dev/null" and not (redirect.endswith(">&") and re.fullmatch(r"\d|-", word)):
                written.append(word)
            elif not redirect:
                commands[-1].append(word)
            redirect = ""
        elif "<" in token or ">" in token:
            redirect = token
            if commands[-1] and commands[-1][-1].isdigit():
                commands[-1].pop()  # `2>`
            if token.strip("&<>|"):  # more than a redirect, such as `;>`
                commands.append([])
        else:
            commands.append([])
    return [words for words in commands if words], written


def _reads(words: list[str]) -> bool:
    while words and words[0] in _KEYWORDS:
        words = words[1:]
    if not words:
        return True
    program, args = words[0].rsplit("/", 1)[-1].lower(), words[1:]
    if program in {"source", "."}:
        return len(args) == 1 and bool(_ACTIVATE.fullmatch(args[0]))
    if program not in _READERS or program in _WRITES_WITH and any(_WRITES_WITH[program].fullmatch(arg) for arg in args):
        return False
    if program == "git":
        while args[:1] in (["-C"], ["--no-pager"]):
            args = args[2:] if args[0] == "-C" else args[1:]
        return bool(args) and args[0] in _GIT_READS
    if program == "sed":
        return len(args) > 1 and args[0] == "-n" and bool(_SED_PRINTS.fullmatch(args[1])) and not any(
            arg.startswith("-") for arg in args[2:])
    return program != "uniq" or all(arg.startswith("-") for arg in args)  # a second name is one it writes


def plain_read(command: str) -> bool:
    """Every part of the command only shows or searches text, and nothing goes to a file."""
    read = _simple(command or "")
    return bool(read and read[0]) and not read[1] and all(map(_reads, read[0]))


def named(command: str) -> list[str]:
    """Every word of a command that could be a file, wherever its output or its options put it."""
    tokens = _tokens(command)
    if tokens is None:
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        # Split wherever a name could end. Not inside a here-document, which can be a message that names the file.
        tokens = [*tokens, *re.split(r"[\s'\"`();<>|&]+", command.split("\n", 1)[0] if "<<" in command else command)]
    found: list[str] = []
    for token in tokens:
        word = token.rstrip("\0")
        if word.startswith("-"):  # --output=notes.md, -onotes.md
            word = word.split("=", 1)[1] if "=" in word else word[2:] if word.startswith("-o") else ""
        elif word.startswith("of="):
            found.append(word[3:])
        found.append(word)
    return [word for word in dict.fromkeys(found) if word.strip(_OPERATORS + " ")]


# ── code inside quotes ─────────────────────────────────────────────────

_WRITES = re.compile(
    r"""(?x)
    # A quoted mode with w, a, x or + in the same open(...): open('f', 'w'), Path('f').open('a'), fopen("f", "r+")
    \bf?open\w*\((?:(?:[^()]|\([^()]*\)){0,300}[,=])?\s*['"][rbt]*[wax+][wbt+]*['"]
    |\bO_(?:WRONLY|RDWR|CREAT|TRUNC)\b
    |(?<!stdout\.)(?<!stderr\.)(?<!stdout__\.)(?<!stdout\.buffer\.)
     \b(?:write|appendFile|copyFile|createWriteStream|truncate|ftruncate|symlink|touch|save|chmod)\w*\s*\(
    |\bfile_put_contents\s*\(|\bto_\w+\(\s*['"]
    |\bshutil\.(?!which\b|disk_usage\b|get_terminal_size\b)\w+|\bsubprocess\b|\bFileUtils\.\w+
    |\b(?:os|fs|File|fsp|promises)\.(?:rename|replace|link)|\.rename\(\s*['"]
    |\brename(?:Sync)?\s*\((?!\s*(?:\{|(?:columns|index|axis|mapper)\s*=))  # not a data frame's columns
    |\bopen\b[^;\n]{0,200}['"]\s*\+?>  # Perl: open(F, '>f')
    """
)
_LITERAL = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|`([^`\n]*)`")
_DOTTED = re.compile(r"[\w./~-]*\.\w+")
_TEXT = r"""[rb]{0,2}(?:'[^'\n]*'|"[^"\n]*")"""
# Places where a file's name is only read from.
_READ_FROM = re.compile(
    rf"""(?x)
    (?<![\w.])(?:io\.)?open\(\s*{_TEXT}\s*(?:,\s*(?:mode\s*=\s*)?['"]r?[bt]?['"]\s*)?(?:,\s*(?:encoding|errors|newline)\s*=\s*{_TEXT}\s*)*\)
    |\bPath\(\s*{_TEXT}\s*\)\.(?:read_text|read_bytes|exists|is_file|is_dir|stat)\b
    |\b(?:read_\w+|readFile\w*|getsize|exists\w*|isfile|isdir)\(\s*{_TEXT}
    |(?<=\.copy\()\s*{_TEXT}(?=\s*,)|(?<=\.copy2\()\s*{_TEXT}(?=\s*,)|(?<=\.copyfile\()\s*{_TEXT}(?=\s*,)
    """
)
_IMPORTS = re.compile(r"\bimport\s+[\w, ]*\bsubprocess\b(?!\s+as\b)")
_STARTS = re.compile(rf"\bsubprocess\.(?:run|call|check_call|check_output|Popen|getoutput)\(\s*(?:\[([^\[\]]*)\]|({_TEXT}))")
_TEXT_BUFFER = re.compile(r"\b(\w+)\s*=\s*(?:io\.)?(?:StringIO|BytesIO)\(")
_MAX_DEPTH = 5


def changed(command: str, _depth: int = 0) -> list[str]:
    """Names, as written, of what the quoted code in this command may change."""
    found: list[str] = []
    for words in delete_check.simple_commands(command or ""):
        if delete_check._inline_interpreter(words, command):
            code = _without_reads("\n".join([*words[1:], command if "<<" in command else ""]))
            if _WRITES.search(code) or delete_check.deletes(command):
                found += [name.lstrip("<>+ ") for match in _LITERAL.findall(code) for name in match if name]
                found += _DOTTED.findall(code)
        if _depth < _MAX_DEPTH:
            for script in _shell_scripts(words):
                found += _script_names(script)
                found += changed(script, _depth + 1)
    return list(dict.fromkeys(found))


def _without_reads(code: str) -> str:
    """The code without the calls that only read a file, start a program that only reads, or write to memory."""

    def started(match: re.Match) -> str:
        parts = [text[0] or text[1] or text[2] for text in _LITERAL.findall(match[1] or match[2])]
        whole = match[1] is None or not re.sub(r"[\s,]", "", _LITERAL.sub("", match[1]))
        line = shlex.join(parts) if match[1] is not None else "".join(parts)
        return "" if whole and (plain_read(line) or parts[:1] == ["pytest"]) else match[0]

    code = _IMPORTS.sub("", _STARTS.sub(started, code))
    for name in set(_TEXT_BUFFER.findall(code)):
        if len(re.findall(rf"\b{name}\s*=(?!=)|\bas\s+{name}\b|\b{name}\s*,[^()\n]*=", code)) == 1:
            code = re.sub(rf"\b{name}\.write\w*\(", "(", code)
    return _READ_FROM.sub("", code)


def _script_names(script: str) -> list[str]:
    """The files named in what `sh -c '…'` runs, apart from the parts that only read, and scripts that are only run."""
    read = _simple(script)
    if read is None:
        return named(script)
    commands, written = read
    found = list(written)
    for words in commands:
        if _reads(words):
            continue
        if delete_check._INTERPRETER.match(words[0].rsplit("/", 1)[-1]) and words[1:] and not words[1].startswith("-"):
            words = [words[0], *words[2:]]
        found += named(shlex.join(words))
    return found


def _shell_scripts(words: list[str]) -> list[str]:
    """What `sh -c '…'` and `eval '…'` run."""
    names = [word.rsplit("/", 1)[-1] for word in words]
    if names[0] == "eval":
        return [" ".join(words[1:])]
    if not delete_check._SHELLS & set(names):
        return []
    return [script for flag, script in zip(words, words[1:]) if re.fullmatch(r"-[a-z]*c", flag)]
