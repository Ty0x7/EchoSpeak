"""Backend-side git on a project folder must never run a program the folder itself planted.

The model can write to the project folder from the sandbox, so `.git/config`, `.gitattributes` and
hooks are untrusted. Each case plants a program that writes a marker file and asserts the marker never
appears, through every backend path that asks git about a project folder.
"""

import os
import shutil
import subprocess

import pytest

from agent.lean import git_context, removal_scope, safe_git
from agent.lean.safe_git import run_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _setup(cmd_root, *args):
    subprocess.run(["git", "-C", str(cmd_root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


@pytest.fixture(params=["sandbox", "floor"], autouse=True)
def mode(request, monkeypatch):
    """`sandbox`: the Linux route (git inside bubblewrap). `floor`: the deny-list route used on other systems."""
    if request.param == "floor":
        monkeypatch.setattr(safe_git, "_sandboxed", lambda: False)
    elif not safe_git._sandboxed() or not safe_git._bwrap_ready(safe_git._find('bwrap') or ''):
        pytest.skip("bubblewrap is not available here")
    return request.param


@pytest.fixture
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    folder = tmp_path / "project"
    folder.mkdir()
    _setup(folder, "init", "-b", "main")
    _setup(folder, "config", "user.name", "t")
    _setup(folder, "config", "user.email", "t@example.com")
    (folder / "a.txt").write_text("one\n", encoding="utf-8")
    (folder / ".gitattributes").write_text("*.txt filter=x diff=x\n", encoding="utf-8")
    _setup(folder, "add", ".")
    _setup(folder, "commit", "-m", "start")
    return folder


def _program(tmp_path, name="planted.sh"):
    marker = tmp_path / f"marker-{name}"
    script = tmp_path / "scripts" / name
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat\n", encoding="utf-8")
    script.chmod(0o755)
    return script, marker


def _config(repo, text):
    with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
        handle.write(text)


def _plant_clean(repo, script):
    _config(repo, f"[filter \"x\"]\n\tclean = {script}\n")


def _plant_process(repo, script):
    _config(repo, f"[filter \"x\"]\n\tprocess = {script}\n")


def _plant_include(repo, script):
    (repo / ".git" / "extra.cfg").write_text(f"[filter \"x\"]\n\tclean = {script}\n[core]\n\tfsmonitor = {script}\n",
                                             encoding="utf-8")
    _config(repo, "[include]\n\tpath = extra.cfg\n")


def _plant_includeif(repo, script):
    (repo / ".git" / "extra.cfg").write_text(f"[filter \"x\"]\n\tclean = {script}\n", encoding="utf-8")
    _config(repo, f"[includeIf \"gitdir:{repo}/.git\"]\n\tpath = extra.cfg\n")


def _plant_fsmonitor(repo, script):
    _config(repo, f"[core]\n\tfsmonitor = {script}\n")


def _plant_hook(repo, script):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    hook.chmod(0o755)


def _plant_diff_external(repo, script):
    _config(repo, f"[diff]\n\texternal = {script}\n")


def _plant_textconv(repo, script):
    _config(repo, f"[diff \"x\"]\n\ttextconv = {script}\n\tcommand = {script}\n")


def _plant_untracked_fsmonitor(repo, script):
    (repo / "new.bin").write_text("untracked\n", encoding="utf-8")
    _config(repo, f"[core]\n\tfsmonitor = {script}\n\tuntrackedCache = true\n")


PLANTS = [_plant_clean, _plant_process, _plant_include, _plant_includeif, _plant_fsmonitor, _plant_hook,
          _plant_diff_external, _plant_textconv, _plant_untracked_fsmonitor]


def _dirty(repo):
    # Same size, newer time: git has to read the content (and so run any filter) to know it changed.
    target = repo / "a.txt"
    target.write_text("two\n", encoding="utf-8")
    stat = target.stat()
    os.utime(target, (stat.st_atime + 60, stat.st_mtime + 60))


def _via_summary(repo):
    git_context.summary(str(repo))


def _via_metadata(repo):
    from agent.projects import ProjectManager
    ProjectManager.read_git_metadata(str(repo))


def _via_project_status(repo, monkeypatch=None):
    from agent import tools
    tools.project_status.invoke({"workspace_path": "."})


def _via_run_git_status(repo):
    run_git(repo, ["status", "--porcelain"])


def _via_run_git_diff(repo):
    run_git(repo, ["diff"])


def _via_run_git_commit(repo):
    run_git(repo, ["commit", "--allow-empty", "-m", "x"])


def _via_git_clean(repo):
    removal_scope._list_git_clean(["git", "clean", "-f"], repo, repo)


ENTRIES = [_via_summary, _via_metadata, _via_project_status, _via_run_git_status, _via_run_git_diff,
           _via_run_git_commit, _via_git_clean]


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda f: f.__name__)
@pytest.mark.parametrize("plant", PLANTS, ids=lambda f: f.__name__)
def test_planted_program_never_runs(repo, tmp_path, monkeypatch, plant, entry):
    from agent import tools
    from config import config

    monkeypatch.setattr(config, "file_tool_root", str(repo))
    monkeypatch.setattr(tools, "get_active_project_root", lambda: str(repo))
    monkeypatch.setattr(tools, "_tool_scope_denial", lambda name: "")
    monkeypatch.setattr(tools, "_safe_file_path", lambda raw: repo)
    script, marker = _program(tmp_path)
    _dirty(repo)
    plant(repo, script)
    entry(repo)
    assert not marker.exists(), f"{plant.__name__} ran through {entry.__name__}"


def test_include_means_no_git_information(repo, tmp_path):
    script, marker = _program(tmp_path)
    _plant_include(repo, script)
    assert run_git(repo, ["status", "--porcelain"]) is None
    assert git_context.summary(str(repo)) == ""
    assert not marker.exists()


def test_normal_repo_still_answers_and_notes_changes(repo):
    _dirty(repo)
    assert git_context.summary(str(repo)) == "git: branch main · 1 changed file"
    result = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    assert result is not None and result.stdout.strip() == "main"


def test_ordinary_filter_setting_is_blanked_not_fatal(repo, tmp_path):
    script, marker = _program(tmp_path)
    _plant_clean(repo, script)
    _dirty(repo)
    assert git_context.summary(str(repo)) == "git: branch main · 1 changed file"
    assert not marker.exists()


def test_outside_environment_cannot_inject_git_settings(repo, tmp_path, monkeypatch):
    script, marker = _program(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(script))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", str(script))
    _dirty(repo)
    run_git(repo, ["status"])
    run_git(repo, ["diff"])
    assert not marker.exists()
