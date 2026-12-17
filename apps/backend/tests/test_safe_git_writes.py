"""Owner-confirmed git writes (commit, push, switch, self-edit) and worktree creation must not run a program
the project folder planted, must refuse with a message naming the setting, and must not be steered into another
repository by a model-written link file."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agent import code_worktree, workbench as wb
from agent.lean import safe_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def g(folder, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(folder), *args],
                          check=check, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    g(folder, "init", "-q", "-b", "main")
    g(folder, "config", "user.name", "t")
    g(folder, "config", "user.email", "t@example.com")
    (folder / "a.txt").write_text("one\n", encoding="utf-8")
    g(folder, "add", ".")
    g(folder, "commit", "-qm", "start")
    return folder


@pytest.fixture
def floor(monkeypatch):
    """The deny-list route used where there is no Linux sandbox."""
    monkeypatch.setattr(safe_git, "_sandboxed", lambda: False)


def program(tmp_path, name="planted.sh", code="exit 0"):
    marker = tmp_path / f"marker-{name}"
    script = tmp_path / "scripts" / name
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n{code}\n", encoding="utf-8")
    script.chmod(0o755)
    return script, marker


def append(repo, text):
    with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
        handle.write(text)


def build(repo, *args):
    return wb.Workbench.git_args(str(repo), *args)


def test_normal_repo_still_commits_and_switches(floor, repo):
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    assert subprocess.run(build(repo, "commit", "-am", "second"), capture_output=True, env=safe_git.host_write_env()).returncode == 0
    assert subprocess.run(build(repo, "switch", "-c", "feature"), capture_output=True, env=safe_git.host_write_env()).returncode == 0
    assert g(repo, "rev-parse", "--abbrev-ref", "HEAD") == "feature"


@pytest.mark.parametrize("event,args", [("pre-commit", ["commit", "-am", "x"]),
                                        ("post-checkout", ["switch", "-c", "feature"]),
                                        ("reference-transaction", ["commit", "-am", "x"])])
def test_config_hook_refuses_the_write(floor, repo, tmp_path, event, args):
    script, marker = program(tmp_path)
    append(repo, f"[hook \"n\"]\n\tcommand = {script}\n\tevent = {event}\n")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"hook\.n\.command|hook\.n\.event"):
        build(repo, *args)
    assert not marker.exists()


def test_push_with_a_repo_ssh_command_is_refused(floor, repo, tmp_path):
    script, marker = program(tmp_path, code="exit 1")
    append(repo, f"[core]\n\tsshCommand = {script}\n[remote \"origin\"]\n\turl = ssh://example.invalid/x.git\n")
    with pytest.raises(ValueError, match="(?i)core.sshCommand"):
        build(repo, "push", "--", "origin", "HEAD:refs/heads/main")
    assert not marker.exists()


@pytest.mark.parametrize("text,name", [
    ("[include]\n\tpath = extra.cfg\n", "include"),
    ("[core]\n\tgitProxy = /bin/false\n", "core.gitProxy"),
    ("[core]\n\tworktree = /tmp\n", "core.worktree"),
    ("[protocol]\n\tallow = always\n", "protocol.allow"),
    ("[credential]\n\thelper = /bin/false\n", "credential.helper"),
    ("[remote \"origin\"]\n\tpromisor = true\n", "promisor"),
    ("[remote \"origin\"]\n\tuploadpack = /bin/false\n", "uploadpack"),
    ("[remote \"origin\"]\n\treceivepack = /bin/false\n", "receivepack"),
    ("[remote \"origin\"]\n\tvcs = ext\n", "vcs"),
    ("[gpg]\n\tprogram = /bin/false\n", "gpg.program"),
])
def test_other_program_or_network_settings_refuse_and_name_the_setting(floor, repo, text, name):
    append(repo, text)
    with pytest.raises(ValueError, match="(?i)" + name):
        build(repo, "push", "--", "origin", "HEAD:refs/heads/main")


def test_filters_and_file_hooks_are_switched_off_for_a_commit(floor, repo, tmp_path):
    script, marker = program(tmp_path, code="cat")
    (repo / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    append(repo, f"[filter \"x\"]\n\tclean = {script}\n\trequired = true\n")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    hook.chmod(0o755)
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    result = subprocess.run(build(repo, "commit", "-am", "x"), capture_output=True, text=True,
                            env=safe_git.host_write_env())
    assert result.returncode == 0, result.stderr
    assert not marker.exists()


def test_only_known_write_commands_are_built(floor, repo):
    for words in (["config", "x", "y"], ["fetch"], ["checkout", "."], ["-c", "a=b", "status"], []):
        with pytest.raises(ValueError):
            build(repo, *words)


def test_self_edit_writes_are_refused_on_a_planted_repo(repo, tmp_path, monkeypatch):
    from agent import tools
    script, marker = program(tmp_path)
    append(repo, f"[hook \"n\"]\n\tcommand = {script}\n\tevent = pre-commit\n")
    monkeypatch.setattr(tools, "PROJECT_ROOT", repo)
    with pytest.raises(safe_git.Unavailable):
        safe_git.host_write_argv(repo, ["commit", "--allow-empty", "-m", "x"])
    assert not marker.exists()


# ---- a model-written link file must not steer a write into another repository ----

def _linked_to_other(tmp_path, repo):
    other = tmp_path / "other-repo"
    other.mkdir()
    g(other, "init", "-q", "-b", "main")
    (other / "o.txt").write_text("o\n", encoding="utf-8")
    g(other, "add", ".")
    g(other, "commit", "-qm", "other")
    store = repo / "gitstore"
    store.mkdir()
    (store / "gitdir").write_text(str(repo / ".git") + "\n", encoding="utf-8")
    (store / "commondir").write_text(str(other / ".git") + "\n", encoding="utf-8")
    (store / "HEAD").write_text(g(other, "rev-parse", "HEAD") + "\n", encoding="utf-8")
    shutil.rmtree(repo / ".git")
    (repo / ".git").write_text(f"gitdir: {store}\n", encoding="utf-8")
    return other


def test_create_refuses_a_link_into_another_repository(repo, tmp_path):
    other = _linked_to_other(tmp_path, repo)
    with pytest.raises(ValueError):
        code_worktree.create(repo, tmp_path / "session", acknowledge_dirty=True)
    assert not (other / ".git" / "worktrees").exists()
    assert not (tmp_path / "session").exists() or not any((tmp_path / "session").iterdir())


# ---- the project folder is the home folder ----

@pytest.mark.skipif(not safe_git._sandboxed() or not safe_git._bwrap_ready(safe_git._find("bwrap") or ""),
                    reason="needs the Linux sandbox")
def test_home_folder_as_project_hides_private_folders(fake_home):
    g(fake_home, "init", "-q", "-b", "main")
    (fake_home / ".ssh").mkdir()
    (fake_home / ".ssh" / "id_planted_key").write_text("secret", encoding="utf-8")
    (fake_home / "notes.txt").write_text("hello", encoding="utf-8")
    result = safe_git.run_git(fake_home, ["status", "--porcelain", "-uall"])
    assert result is not None and result.returncode == 0
    assert "notes.txt" in result.stdout
    assert "id_planted_key" not in result.stdout and ".ssh" not in result.stdout
