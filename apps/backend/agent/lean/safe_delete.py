"""Which deletes the sandbox may run without a card in autonomous mode (owner's rule, 16 Dec 2026).

The whole command must be one `rm`, so nothing can move or link a folder before it runs. Only two kinds of target:
  1. build output and caches (dist, build, node_modules, caches ...): the folder's real path stays inside the project,
     and what is in it right now is not the owner's work: in a git project nothing tracked and nothing untracked that
     isn't ignored; elsewhere only caches with a build marker and nothing touched after it. Judged on what is there
     when the command runs, so `mv src dist` followed by `rm -rf dist` still asks.
  2. a plain file inside the project whose exact bytes this chat's undo holds a copy of (agent/checkpoints.py).

Everything else asks as before: source files, anything outside the project, globs, variables, `..`, links,
`find -delete`, `git clean`, `xargs rm`, pipes, subshells. When a target can't be resolved for certain, the answer is no.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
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


# A command that moves, links or copies things can put the owner's work inside a build folder. Once one has run in a
# chat, build folders are no longer judged by their name alone for the rest of that chat: every delete asks.
_RESHAPES = re.compile(r"(?<![\w.-])(?:mv|ln|cp|rsync|install|rename|ditto)\b|git\s+(?:mv|stash|checkout|restore|reset|clean)|"
                       r"shutil\.(?:move|copy\w*)|os\.(?:rename|replace|symlink|link)|\.rename\(|\.symlink_to\(|\bunzip\b|\btar\b")
_reshaped: set[str] = set()


def note_command(thread_id: str, command: str) -> None:
    """Called for every command that runs, so a move or link made in an earlier call is remembered."""
    if _RESHAPES.search(command or ""):
        _reshaped.add(str(thread_id or "default"))


_MARKERS = ("CACHEDIR.TAG", ".package-lock.json", ".yarn-integrity", ".modules.yaml", ".tsbuildinfo")


def _git(root: Path, *args: str) -> "subprocess.CompletedProcess[str] | None":
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None


def _is_git_project(root: Path) -> bool | None:
    """True/False, or None when git can't be asked (then the caller asks the owner)."""
    done = _git(root, "rev-parse", "--is-inside-work-tree")
    if done is None:
        return None
    return done.returncode == 0 and done.stdout.strip() == "true"


def _holds_nothing_of_the_owners(path: Path, build_dir: Path, root: Path) -> bool:
    """What is at `path` now is build output: no tracked file, no unignored file (git), or a cache nobody touched since its marker."""
    if not os.path.lexists(path):
        return True
    git = _is_git_project(root)
    if git is None:
        return False
    if git:
        done = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", str(path))
        if done is None or done.returncode != 0 or done.stdout:
            return False
        # A tracked file that is missing from the tree may have been moved into this folder.
        gone = _git(root, "ls-files", "--deleted", "-z")
        return gone is not None and gone.returncode == 0 and not gone.stdout
    # Not a git project: only a cache with a marker, and nothing in the target changed (written, moved in) after it.
    marker = next((build_dir / m for m in _MARKERS if (build_dir / m).is_file()), None)
    if marker is None:
        return False
    limit = marker.stat().st_mtime + 2
    try:
        for base, dirs, files in os.walk(path, followlinks=False):
            for name in [*dirs, *files]:
                node = Path(base, name)
                if node.is_symlink():
                    return False
                st = node.lstat()
                if max(st.st_mtime, st.st_ctime) > limit and node != marker:
                    return False
        return True
    except OSError:
        return False


def _undo_holds_copy(path: Path, thread_id: str, project_root: str) -> bool:
    """This chat's undo holds a copy with exactly the bytes on disk now (it restores by that chat and project)."""
    try:
        if path.stat().st_size > 1_000_000:
            return False
        from agent import checkpoints

        current = path.read_bytes()
        try:
            current.decode("utf-8")
        except UnicodeDecodeError:
            return False  # the backup is written as text, so it would not be this file
        wanted_thread = str(thread_id or "default")
        wanted_root = str(Path(project_root).resolve()) if project_root else ""
        for entry in checkpoints._load_index():
            if str(entry.get("original_path") or "") != str(path):
                continue
            if str(entry.get("thread_id") or "legacy") != wanted_thread:
                continue
            if wanted_root and str(entry.get("project_root") or "").strip() not in {wanted_root, project_root}:
                continue
            backup = Path(str(entry.get("backup_path") or ""))
            if backup.is_file() and backup.read_bytes() == current:
                return True
    except Exception:
        return False
    return False


def _target_ok(raw: str, cwd: Path, root: Path, thread_id: str, project_root: str) -> bool:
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
    index = next((i for i, part in enumerate(rel.parts) if part in BUILD_DIRS), None)
    if index is not None:
        if str(thread_id or "default") in _reshaped:
            return False
        build_dir = root.joinpath(*rel.parts[: index + 1])
        real_root = root.resolve()
        real_build = build_dir.resolve()
        real_target = path.resolve()
        if real_root not in real_build.parents:
            return False
        if real_build != real_target and real_build not in real_target.parents:
            return False
        return _holds_nothing_of_the_owners(real_target, real_build, real_root)
    return walk.is_file() and _undo_holds_copy(walk, thread_id, project_root)


def _rm_ok(seg: list[str], cwd: Path, root: Path, thread_id: str, project_root: str) -> bool:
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
    return bool(targets) and all(_target_ok(t, cwd, root, thread_id, project_root) for t in targets)


def only_safe_deletes(command: str, cwd: Path, roots: Iterable[Path], thread_id: str = "", project_root: str = "") -> bool:
    """True when the whole command is one `rm` of certain build output or undoable files, judged on what is there now."""
    tokens = _tokens(command)
    if not tokens:
        return False
    segments = _segments(tokens)
    if not segments or len(segments) != 1 or any(tok in _JOINERS for tok in tokens):
        return False
    try:
        real_cwd = cwd.resolve()
    except OSError:
        return False
    root = next((r for r in roots if real_cwd == r or r in real_cwd.parents), None)
    if root is None:
        return False
    return _rm_ok(segments[0], real_cwd, root, thread_id, project_root)
