"""Which deletes the sandbox may run without a card in autonomous mode (owner's rule, 16 Dec 2026).

Only two kinds, and only when every target is certain:
  1. build output and caches inside the project (dist, build, node_modules, caches ...): rebuilding brings them back;
  2. a plain file inside the project that Echo's undo already holds an identical copy of (agent/checkpoints.py).

Everything else asks as before: source files, anything outside the project, globs, variables, `..`, links,
`find -delete`, `git clean`, `xargs rm`, pipes, subshells. When a target can't be resolved for certain, the answer is no.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Iterable

# Folder names that only ever hold output a build, install or test run recreates.
BUILD_DIRS = frozenset({
    "dist", "build", "node_modules", ".cache", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".vite", ".next", ".nuxt", ".turbo", ".parcel-cache", ".svelte-kit", ".angular", ".gradle",
    "target", "coverage", ".nyc_output", ".tox", ".eggs", "htmlcov",
})

_SHORT_FLAGS = set("rRfvd")
_LONG_FLAGS = {"--recursive", "--force", "--verbose", "--dir"}
_JOINERS = {";", "&&", "||"}
_UNSAFE_CHARS = re.compile(r"[$`*?\[\]{}~\\!#\n\r\x00]")


def _tokens(command: str) -> list[str] | None:
    if _UNSAFE_CHARS.search(command):
        return None
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return None


def _segments(tokens: list[str]) -> list[list[str]] | None:
    out: list[list[str]] = [[]]
    for tok in tokens:
        if tok in _JOINERS:
            out.append([])
        elif tok and all(ch in "();<>|&" for ch in tok):
            return None  # pipes, redirects, subshells, background: not judged
        else:
            out[-1].append(tok)
    return [seg for seg in out if seg]


def _undo_holds_copy(path: Path) -> bool:
    """Echo's undo has a backup of this file identical to what is on disk now."""
    try:
        if path.stat().st_size > 1_000_000:
            return False
        from agent import checkpoints

        current = path.read_text(encoding="utf-8", errors="replace")
        for entry in checkpoints._load_index():
            if str(entry.get("original_path") or "") != str(path):
                continue
            backup = Path(str(entry.get("backup_path") or ""))
            if backup.is_file() and backup.read_text(encoding="utf-8", errors="replace") == current:
                return True
    except Exception:
        return False
    return False


def _target_ok(raw: str, cwd: Path, root: Path) -> bool:
    if not raw or raw.startswith("-") or ".." in Path(raw).parts:
        return False
    path = Path(raw)
    path = path if path.is_absolute() else cwd / path
    path = Path(os.path.normpath(path))
    try:
        rel = path.relative_to(root)
    except ValueError:
        return False
    if not rel.parts:
        return False
    # No link anywhere on the way (or at the end): a link named dist can point at the source.
    walk = root
    for part in rel.parts:
        walk = walk / part
        if walk.is_symlink():
            return False
    if any(part in BUILD_DIRS for part in rel.parts):
        return True
    return walk.is_file() and _undo_holds_copy(walk)


def _rm_ok(seg: list[str], cwd: Path, root: Path) -> bool:
    if seg[0] != "rm":
        return False
    targets: list[str] = []
    options_done = False
    for tok in seg[1:]:
        if not options_done and tok == "--":
            options_done = True
        elif not options_done and tok.startswith("--"):
            if tok not in _LONG_FLAGS:
                return False
        elif not options_done and tok.startswith("-") and len(tok) > 1:
            if not set(tok[1:]) <= _SHORT_FLAGS:
                return False
        else:
            targets.append(tok)
    return bool(targets) and all(_target_ok(t, cwd, root) for t in targets)


def only_safe_deletes(command: str, destructive: "re.Pattern[str]", cwd: Path, roots: Iterable[Path]) -> bool:
    """True when every destructive part of the command is an `rm` of certain build output or undoable files."""
    tokens = _tokens(command)
    if not tokens:
        return False
    segments = _segments(tokens)
    if not segments:
        return False
    try:
        real_cwd = cwd.resolve()
    except OSError:
        return False
    root = next((r for r in roots if real_cwd == r or r in real_cwd.parents), None)
    if root is None:
        return False
    found = False
    for seg in segments:
        if seg[0] in {"cd", "pushd", "popd"}:
            return False  # the folder would change under the checks
        if destructive.search(" ".join(seg)):
            if not _rm_ok(seg, real_cwd, root):
                return False
            found = True
    return found
