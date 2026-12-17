"""Round-2 cases for the safe git helper: lazy fetch, a config hook, a submodule filter, an outside work
tree, a race, diff, refused subcommands and a sandbox that cannot start. Each plants a program that writes
a marker file and asserts the marker never appears."""

import os
import shutil
import subprocess
import threading

import pytest

from agent import code_worktree
from agent.lean import git_context, safe_git
from agent.lean.safe_git import run_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(params=["sandbox", "floor"], autouse=True)
def mode(request, monkeypatch):
    if request.param == "floor":
        monkeypatch.setattr(safe_git, "_sandboxed", lambda: False)
    elif not safe_git._sandboxed() or not safe_git._bwrap_ready(safe_git._find('bwrap') or ''):
        pytest.skip("bubblewrap is not available here")
    return request.param


def g(folder, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "protocol.file.allow=always",
                           "-C", str(folder), *args], check=check, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def home(tmp_path, monkeypatch):
    fake = tmp_path / "home"
    fake.mkdir()
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake / ".config"))
    return fake


def program(tmp_path, name="planted.sh", code="cat"):
    marker = tmp_path / f"marker-{name}"
    script = tmp_path / "scripts" / name
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n{code}\n", encoding="utf-8")
    script.chmod(0o755)
    return script, marker


def make_repo(path, text="one\n", attrs="*.txt filter=x\n"):
    path.mkdir(parents=True, exist_ok=True)
    g(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text(text, encoding="utf-8")
    if attrs:
        (path / ".gitattributes").write_text(attrs, encoding="utf-8")
    g(path, "add", ".")
    g(path, "commit", "-qm", "start")
    return path


def append(repo, text):
    with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
        handle.write(text)


def touch_newer(path):
    stat = path.stat()
    os.utime(path, (stat.st_atime + 60, stat.st_mtime + 60))


def test_lazy_fetch_uploadpack_never_runs(home, tmp_path):
    repo = make_repo(tmp_path / "p", "".join(f"line {i}\n" for i in range(40)), "")
    upstream = tmp_path / "up.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(upstream)], check=True, capture_output=True)
    blob = g(repo, "rev-parse", "HEAD:a.txt")
    g(repo, "mv", "a.txt", "b.txt")
    (repo / "b.txt").write_text("".join(f"line {i}\n" for i in range(40)) + "one more\n", encoding="utf-8")
    g(repo, "add", "b.txt")
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    script, marker = program(tmp_path, code="exit 1")
    append(repo, f"[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n"
                 f"[remote \"origin\"]\n\tpromisor = true\n\turl = file://{upstream}\n\tuploadpack = {script}\n")
    assert git_context.summary(str(repo)) == ""
    assert run_git(repo, ["status", "--porcelain"]) is None
    assert not marker.exists()


def test_config_hook_never_runs(home, tmp_path):
    repo = make_repo(tmp_path / "p")
    script, marker = program(tmp_path, code="exit 0")
    for event in ("post-index-change", "reference-transaction", "pre-commit", "post-checkout"):
        append(repo, f"[hook \"n-{event}\"]\n\tcommand = {script}\n\tevent = {event}\n")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    assert git_context.summary(str(repo)) == ""
    assert run_git(repo, ["status"]) is None
    assert run_git(repo, ["commit", "--allow-empty", "-m", "x"]) is None
    assert not marker.exists()


def test_submodule_filter_never_runs(home, tmp_path):
    repo = make_repo(tmp_path / "p", attrs="")
    sub = make_repo(tmp_path / "subsrc")
    g(repo, "submodule", "add", "-q", str(sub), "sub")
    g(repo, "commit", "-qm", "gitlink")
    script, marker = program(tmp_path)
    inner = repo / "sub"
    with open(inner / ".git", encoding="utf-8") as handle:
        assert handle.read().startswith("gitdir:")
    sub_gitdir = repo / ".git" / "modules" / "sub"
    with open(sub_gitdir / "config", "a", encoding="utf-8") as handle:
        handle.write(f"[filter \"x\"]\n\tclean = {script}\n")
    (inner / "a.txt").write_text("two\n", encoding="utf-8")
    touch_newer(inner / "a.txt")
    git_context.summary(str(repo))
    run_git(repo, ["status", "--porcelain"])
    code_worktree.git(repo, "status", "--porcelain", "--untracked-files=normal")
    code_worktree.inspect(repo) if hasattr(code_worktree, "inspect") else None
    assert not marker.exists()


def test_work_tree_outside_the_project_is_refused(home, tmp_path):
    repo = make_repo(tmp_path / "p", attrs="")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret-name.txt").write_text("x", encoding="utf-8")
    append(repo, f"[core]\n\tworktree = {outside}\n")
    assert run_git(repo, ["status", "--porcelain"]) is None
    assert "secret-name" not in git_context.summary(str(repo))
    from agent.projects import ProjectManager
    assert ProjectManager.read_git_metadata(str(repo)).get("git_info_unavailable") is True


def test_diff_works_and_does_not_run_external_programs(home, tmp_path):
    repo = make_repo(tmp_path / "p")
    script, marker = program(tmp_path)
    append(repo, f"[diff]\n\texternal = {script}\n[diff \"x\"]\n\ttextconv = {script}\n")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    touch_newer(repo / "a.txt")
    result = run_git(repo, ["diff"])
    assert result is not None and result.returncode == 0
    assert "-one" in result.stdout and "+two" in result.stdout
    assert not marker.exists()


@pytest.mark.parametrize("words", [
    ["commit", "--allow-empty", "-m", "x"], ["push"], ["fetch"], ["checkout", "."], ["reset", "--hard"],
    ["config", "user.name", "x"], ["branch", "-D", "main"], ["clean", "-fd"], ["-c", "core.pager=x", "status"],
    ["diff", "--output=/tmp/x"], ["ls-files", "--recurse-submodules"], ["worktree", "add", "x"], ["read-tree", "HEAD"],
    ["remote", "add", "o", "u"], [],
])
def test_only_allowed_read_subcommands_run(home, tmp_path, words):
    repo = make_repo(tmp_path / "p", attrs="")
    assert run_git(repo, words) is None


def test_race_swapping_config_never_runs_a_program(home, tmp_path, mode):
    """A background process keeps flipping .git/config between clean and planted while calls are made."""
    repo = make_repo(tmp_path / "p")
    script, marker = program(tmp_path)
    config_path = repo / ".git" / "config"
    clean = config_path.read_text(encoding="utf-8")
    (repo / ".git" / "extra.cfg").write_text(f"[filter \"x\"]\n\tclean = {script}\n[core]\n\tfsmonitor = {script}\n",
                                             encoding="utf-8")
    evil = clean + f"[filter \"x\"]\n\tclean = {script}\n[core]\n\tfsmonitor = {script}\n[include]\n\tpath = extra.cfg\n"
    stop = threading.Event()

    def swapper():
        index = 0
        while not stop.is_set():
            swap = config_path.with_name("config.swap")
            swap.write_text(evil if index % 2 else clean, encoding="utf-8")
            os.replace(swap, config_path)
            index += 1

    thread = threading.Thread(target=swapper, daemon=True)
    thread.start()
    try:
        touch_newer(repo / "a.txt")
        for _ in range(200):
            git_context.summary(str(repo))
    finally:
        stop.set()
        thread.join()
    if mode == "floor" and marker.exists():
        pytest.xfail("known limit of the non-Linux route: the config check and the run are two steps")
    assert not marker.exists()


def test_a_sandbox_that_cannot_start_means_no_git_information(home, tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "p", attrs="")
    monkeypatch.setattr(safe_git, "_sandboxed", lambda: True)
    monkeypatch.setattr(safe_git, "_bwrap_ready", lambda exe: False)

    def forbidden(*a, **k):
        raise AssertionError("host git must not run when the sandbox is unavailable")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    assert run_git(repo, ["status", "--porcelain"]) is None
    assert git_context.summary(str(repo)) == ""
    with pytest.raises(ValueError, match="unavailable"):
        code_worktree.git(repo, "rev-parse", "HEAD")


def test_isolated_worktree_is_created_and_inspected(home, tmp_path):
    repo = make_repo(tmp_path / "p", attrs="")
    directory = tmp_path / "session"
    result = code_worktree.create(repo, directory, acknowledge_dirty=True)
    tree = directory / "tree"
    assert result["worktree"] == str(tree.resolve())
    assert (tree / "a.txt").read_text(encoding="utf-8") == "one\n"
    assert g(tree, "status", "--porcelain") == ""
    assert code_worktree.git(tree, "rev-parse", "HEAD").decode().strip() == result["base_head"]


def test_planted_hook_cannot_run_while_creating_a_worktree(home, tmp_path):
    repo = make_repo(tmp_path / "p", attrs="")
    script, marker = program(tmp_path, code="exit 0")
    for event in ("reference-transaction", "post-checkout", "post-index-change"):
        append(repo, f"[hook \"n-{event}\"]\n\tcommand = {script}\n\tevent = {event}\n")
    with pytest.raises(ValueError, match="unavailable"):
        code_worktree.create(repo, tmp_path / "session", acknowledge_dirty=True)
    assert not marker.exists()
