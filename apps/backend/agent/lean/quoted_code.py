"""The files that code inside a command's quotes may change.

After the owner denies changing a file, later commands that change it are refused. That check read only whole words,
so the same file could be changed from inside quotes: `python3 -c "open('notes.md','w')"`, `sh -c 'sed -i d notes.md'`.

Code that only reads (`python3 -c "print(open('notes.md').read())"`, `sh -c 'cat notes.md'`) names nothing here. When
code writes at all, every file it names counts, as every word of `cp notes.md copy.md` does.

Like delete_check.py, it reads the command, not the files the command runs.
"""
from __future__ import annotations

import re
import shlex

from agent.lean import delete_check

_WRITES = re.compile(
    r"""(?x)
    # A quoted mode with w, a, x or + in the same open(...): open('f', 'w'), Path('f').open('a'), fopen("f", "r+")
    \bf?open\w*\((?:(?:[^()]|\([^()]*\)){0,300}[,=])?\s*['"][rbt]*[wax+][wbt+]*['"]
    |\bO_(?:WRONLY|RDWR|CREAT|TRUNC)\b
    |(?<!stdout\.)(?<!stderr\.)\b(?:write|appendFile|copyFile|createWriteStream|truncate|ftruncate|symlink|touch|save|chmod)\w*\s*\(
    |\bfile_put_contents\s*\(|\bto_\w+\(\s*['"]
    |\bshutil\.\w+|\bsubprocess\b|\bFileUtils\.\w+
    |\b(?:os|fs|File|fsp|promises)\.(?:rename|replace|link)|\.rename\(\s*['"]|\brename(?:Sync)?\s*\(
    |\bopen\b[^;\n]{0,200}['"]\s*\+?>  # Perl: open(F, '>f')
    """
)
_LITERAL = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|`([^`\n]*)`")
_DOTTED = re.compile(r"[\w./~-]*\.\w+")
_MAX_DEPTH = 5


def changed(command: str, _depth: int = 0) -> list[str]:
    """Names, as written, of what the quoted code in this command may change."""
    from agent.learning.episodes import command_kind

    found: list[str] = []
    for words in delete_check.simple_commands(command or ""):
        if delete_check._inline_interpreter(words, command):
            code = "\n".join([*words[1:], command if "<<" in command else ""])
            if _WRITES.search(code) or delete_check.deletes(command):
                found += [name.lstrip("<>+ ") for match in _LITERAL.findall(code) for name in match if name]
                found += _DOTTED.findall(code)
        if _depth < _MAX_DEPTH:
            for script in _shell_scripts(words):
                if command_kind(script) != "read":
                    try:
                        found += shlex.split(script)
                    except ValueError:
                        found += script.split()
                found += changed(script, _depth + 1)
    return list(dict.fromkeys(found))


def _shell_scripts(words: list[str]) -> list[str]:
    """What `sh -c '…'` and `eval '…'` run."""
    names = [word.rsplit("/", 1)[-1] for word in words]
    if names[0] == "eval":
        return [" ".join(words[1:])]
    if not delete_check._SHELLS & set(names):
        return []
    return [script for flag, script in zip(words, words[1:]) if re.fullmatch(r"-[a-z]*c", flag)]
