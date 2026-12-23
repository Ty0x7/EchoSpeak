"""scripts/install.sh never loses an existing install (fake HOME, a local git repository, no network)."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "install.sh"

pytestmark = [
    pytest.mark.skipif(os.name != "posix" or not shutil.which("bash") or not shutil.which("git"), reason="needs bash and git"),
    pytest.mark.skipif(sys.version_info[:2] not in {(3, 11), (3, 12)}, reason="the script accepts Python 3.11 and 3.12"),
]


@pytest.fixture
def box(tmp_path):
    """A fake home, a small EchoSpeak repository to install from, and an install with chats already in place."""
    home, tools, repo = tmp_path / "home", tmp_path / "tools", tmp_path / "repo"
    for path in (home, tools, repo / "apps" / "backend"):
        path.mkdir(parents=True)
    _tool(tools / "python3", f'exec "{sys.executable}" "$@"')
    (repo / "apps" / "backend" / "app.py").write_text("print('new version')\n")
    (repo / "apps" / "backend" / "requirements.txt").write_text("")
    env = {"HOME": str(home), "PATH": f"{tools}:/usr/bin:/bin", "PIP_NO_INDEX": "1", "REPO_URL": str(repo),
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    _commit(repo, env)
    data = home / ".echospeak" / "apps" / "backend" / "data"
    data.mkdir(parents=True)
    (data / "chats.db").write_text("my chats")
    return home, tools, repo, env


def _tool(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


def _commit(repo: Path, env: dict) -> None:
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    subprocess.run([*git, "add", "-A"], check=True, env=env)
    subprocess.run([*git, "commit", "-qm", "x"], check=True, env=env)


def _run(env: dict, answer: str = "y", **over) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT)], input=answer, env={**env, **over}, capture_output=True, text=True, timeout=180,
                          start_new_session=True,
                          # a test run started in the background ignores Ctrl+C, and the script would inherit that
                          preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))


def _names(home: Path) -> list[str]:
    return sorted(p.name for p in home.iterdir() if "echo" in p.name)   # tools may add their own folders


CHATS = Path("apps/backend/data/chats.db")


def _untouched(home: Path) -> bool:
    return _names(home) == [".echospeak"] and (home / ".echospeak" / CHATS).read_text() == "my chats"


def test_a_failed_download_leaves_the_install_alone(box, tmp_path):
    home, _tools, _repo, env = box
    done = _run(env, REPO_URL=str(tmp_path / "nowhere"))
    assert done.returncode != 0 and "not changed" in done.stdout
    assert _untouched(home)


def test_a_failed_setup_puts_the_old_install_back(box):
    home, _tools, repo, env = box
    (repo / "apps" / "backend" / "requirements.txt").write_text("no-such-package-anywhere==1\n")
    _commit(repo, env)
    done = _run(env)
    assert done.returncode != 0 and "back in place" in done.stdout
    assert _untouched(home)


def test_ctrl_c_during_setup_puts_the_old_install_back(box):
    home, tools, _repo, env = box
    # The terminal sends Ctrl+C to the script and to the program it is running, as `kill 0` does here.
    _tool(tools / "python3", f'[ "$2" = venv ] && kill -INT 0 && sleep 5\nexec "{sys.executable}" "$@"')
    done = _run(env)
    assert done.returncode == 130 and "back in place" in done.stdout and _untouched(home)


def test_replacing_an_install_keeps_the_old_one_and_says_where(box):
    home, _tools, _repo, env = box
    done = _run(env)
    assert done.returncode == 0, done.stdout + done.stderr
    kept = [name for name in _names(home) if name != ".echospeak"]
    assert len(kept) == 1 and (home / kept[0] / CHATS).read_text() == "my chats"
    assert str(home / kept[0]) in done.stdout and "chats" in done.stdout
    new = home / ".echospeak"
    assert (new / "apps" / "backend" / "app.py").read_text() == "print('new version')\n"
    assert not (new / CHATS).exists() and os.access(new / "start", os.X_OK)
    # The environment was made in its final place: its scripts name a folder that exists.
    pip = new / "apps" / "backend" / ".venv" / "bin" / "pip"
    assert subprocess.run([str(pip), "--version"], capture_output=True, env=env).returncode == 0


def test_replacing_twice_keeps_both_old_ones(box):
    home, _tools, _repo, env = box
    assert _run(env).returncode == 0 and _run(env).returncode == 0
    assert len(_names(home)) == 3


@pytest.mark.parametrize("answer", ["n", ""])
def test_without_a_yes_nothing_happens(box, answer):
    """An empty answer is also what `curl … | bash` gives: the script itself is on standard input."""
    home, _tools, _repo, env = box
    done = _run(env, answer)
    assert done.returncode == 0 and "cancelled" in done.stdout and _untouched(home)


def test_a_first_install_and_a_folder_given_with_a_slash_or_a_space(box):
    home, _tools, _repo, env = box
    work = home / "my apps"
    done = _run(env, "", INSTALL_DIR=f"{work}/echo/")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (work / "echo" / "start").exists() and _names(work) == ["echo"]
    done = _run(env, "y", INSTALL_DIR=f"{work}/echo/")
    assert done.returncode == 0 and len(_names(work)) == 2
    assert (home / ".echospeak" / CHATS).exists()


def test_it_downloads_from_the_real_repository(box):
    home, tools, _repo, env = box
    _tool(tools / "git", 'echo "$@" >> "$HOME/git.log"; exit 1')
    env = {k: v for k, v in env.items() if k != "REPO_URL"}
    assert _run(env).returncode != 0
    assert "https://github.com/Ty0x7/EchoSpeak.git" in (home / "git.log").read_text()
    assert (home / ".echospeak" / CHATS).read_text() == "my chats"
