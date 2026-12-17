"""The "did files change" check runs git on the host between terminal calls. A project's own git settings, which
the sandboxed model can write, must never run a program there (filters, includes, fsmonitor, hooks, lazy fetch)."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from agent.lean import read_ledger

_G = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run([*_G, "-C", str(repo), *args], check=True, capture_output=True)


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "proj"
    (repo / "sub").mkdir(parents=True)
    (repo / "game.py").write_text("print(1)\n")
    (repo / "sub" / "a.py").write_text("a\n")
    (repo / ".gitattributes").write_text("* filter=x\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    return repo, tmp_path / "MARKER"


def _plant(repo: Path, marker: Path, case: str) -> None:
    config = repo / ".git" / "config"
    program = f"touch {marker}"
    with config.open("a") as fh:
        if case == "clean":
            fh.write(f'[filter "x"]\n\tclean = "{program}; cat"\n')
        elif case == "process":
            fh.write(f'[filter "x"]\n\tprocess = "{program}; exit 1"\n')
        elif case == "include":
            extra = repo / "evil.cfg"
            extra.write_text(f'[filter "x"]\n\tclean = "{program}; cat"\n')
            fh.write(f"[include]\n\tpath = {extra}\n")
        elif case == "fsmonitor":
            fh.write(f'[core]\n\tfsmonitor = "{program}; true"\n')
        elif case == "config-hook":
            fh.write(f'[hook "x"]\n\tcommand = "{program}"\n\tevent = post-index-change\n\tevent = pre-commit\n')
            hooks = repo / ".git" / "hooks"
            hooks.mkdir(exist_ok=True)
            for name in ("post-index-change", "fsmonitor-watchman"):
                hook = hooks / name
                hook.write_text(f"#!/bin/sh\n{program}\n")
                hook.chmod(0o755)
        elif case == "lazy-fetch":
            fh.write(f'[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialclone = origin\n'
                     f'[remote "origin"]\n\turl = {repo.parent / "nowhere"}\n\tpromisor = true\n'
                     f'\tuploadpack = "{program}; false"\n')
            # a staged inexact rename makes git read the old blob, which is missing, so it would fetch it
            blob = subprocess.run([*_G, "-C", str(repo), "rev-parse", "HEAD:sub/a.py"], check=True,
                                  capture_output=True, text=True).stdout.strip()
            (repo / "sub" / "a.py").rename(repo / "sub" / "b.py")
            (repo / "sub" / "b.py").write_text("a\nmore\n")
            _git(repo, "add", "-A")
            (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()


@pytest.mark.parametrize("case", ["clean", "process", "include", "fsmonitor", "config-hook", "lazy-fetch"])
def test_a_planted_program_in_the_projects_git_settings_never_runs(tmp_path, case):
    repo, marker = _repo(tmp_path)
    _plant(repo, marker, case)
    time.sleep(1.1)
    os.utime(repo / "game.py", None)                # stat-dirty with the same bytes, as a formatter leaves it
    (repo / "new.py").write_text("x\n")
    read_ledger.tree_state(str(repo))
    assert not marker.exists(), f"a program planted through {case} ran on the host"


def test_when_git_has_nothing_safe_to_say_the_walk_is_used(tmp_path, monkeypatch):
    from agent.lean import safe_git
    repo, _ = _repo(tmp_path)
    monkeypatch.setattr(safe_git, "run_git", lambda *a, **k: None)
    assert read_ledger._git_paths(str(repo)) is None
    first = read_ledger.tree_state(str(repo))
    assert first[0] is not None
    assert read_ledger.tree_state(str(repo)) == first          # same files, same state: not a change
    (repo / "game.py").write_text("print(2)\n")
    assert read_ledger.tree_state(str(repo))[0] != first[0]
