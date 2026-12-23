"""scripts/install.sh never loses an existing install (fake HOME, a local git repository, no network)."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path(".local/share/echospeak-app")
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
    (repo / "AGENTS.md").write_text("for people who work on EchoSpeak\n")
    env = {"HOME": str(home), "PATH": f"{tools}:/usr/bin:/bin", "PIP_NO_INDEX": "1", "REPO_URL": str(repo),
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    _commit(repo, env)
    subprocess.run(["git", "clone", "-q", str(repo), str(home / APP)], check=True, env=env)
    data = home / APP / "apps" / "backend" / "data"
    data.mkdir(parents=True)
    (data / "chats.db").write_text("my chats")
    # The folder EchoSpeak reads the user's own instructions and skills from (agent/home.py).
    (home / ".echospeak" / "skills" / "mine").mkdir(parents=True)
    (home / ".echospeak" / "AGENTS.md").write_text("call me Sam")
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


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if "echo" in p.name)   # tools may add their own folders


def _copies(home: Path) -> list[str]:
    return _names((home / APP).parent)


CHATS = Path("apps/backend/data/chats.db")


def _own_files_untouched(home: Path) -> bool:
    own = home / ".echospeak"
    return _names(home) == [".echospeak"] and sorted(p.name for p in own.iterdir()) == ["AGENTS.md", "skills"] \
        and (own / "AGENTS.md").read_text() == "call me Sam" and (own / "skills" / "mine").is_dir()


def _untouched(home: Path) -> bool:
    return _copies(home) == ["echospeak-app"] and (home / APP / CHATS).read_text() == "my chats" and _own_files_untouched(home)


def _restored(home: Path) -> bool:
    """The old install is back; the unfinished copy was kept beside it, never deleted."""
    old, unfinished = _copies(home)
    return old == "echospeak-app" and unfinished.startswith("echospeak-app.unfinished-") \
        and (home / APP / CHATS).read_text() == "my chats" and _own_files_untouched(home)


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
    assert _restored(home)


def test_ctrl_c_during_setup_puts_the_old_install_back(box):
    home, tools, _repo, env = box
    # The terminal sends Ctrl+C to the script and to the program it is running, as `kill 0` does here.
    _tool(tools / "python3", f'[ "$2" = venv ] && kill -INT 0 && sleep 5\nexec "{sys.executable}" "$@"')
    done = _run(env)
    assert done.returncode == 130 and "back in place" in done.stdout and _restored(home)


def test_what_a_running_backend_wrote_during_a_failed_setup_is_kept(box):
    home, tools, repo, env = box
    (repo / "apps" / "backend" / "requirements.txt").write_text("no-such-package-anywhere==1\n")
    _commit(repo, env)
    new_chat = home / APP / "apps" / "backend" / "data" / "new-chat"
    _tool(tools / "python3", f'[ "$2" = venv ] && mkdir -p "{new_chat.parent}" && echo hello > "{new_chat}"\n'
                             f'exec "{sys.executable}" "$@"')
    done = _run(env)
    assert done.returncode != 0 and _restored(home)
    kept = (home / APP).parent / _copies(home)[1]
    assert (kept / "apps" / "backend" / "data" / "new-chat").read_text() == "hello\n" and str(kept) in done.stdout


def test_replacing_an_install_keeps_the_old_one_and_says_where(box):
    home, _tools, _repo, env = box
    done = _run(env)
    assert done.returncode == 0, done.stdout + done.stderr
    kept = [name for name in _copies(home) if name != "echospeak-app"]
    assert len(kept) == 1 and ((home / APP).parent / kept[0] / CHATS).read_text() == "my chats"
    assert str((home / APP).parent / kept[0]) in done.stdout and "Chats" in done.stdout
    new = home / APP
    assert (new / "apps" / "backend" / "app.py").read_text() == "print('new version')\n"
    assert not (new / CHATS).exists() and os.access(new / "start", os.X_OK) and _own_files_untouched(home)
    # The environment was made in its final place: its scripts name a folder that exists.
    pip = new / "apps" / "backend" / ".venv" / "bin" / "pip"
    assert subprocess.run([str(pip), "--version"], capture_output=True, env=env).returncode == 0


def test_replacing_twice_keeps_both_old_ones(box):
    home, _tools, _repo, env = box
    assert _run(env).returncode == 0 and _run(env).returncode == 0
    assert len(_copies(home)) == 3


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
    assert _untouched(home)


def test_it_downloads_from_the_real_repository(box):
    home, tools, _repo, env = box
    _tool(tools / "git", 'echo "$@" >> "$HOME/git.log"; exit 1')
    env = {k: v for k, v in env.items() if k != "REPO_URL"}
    assert _run(env).returncode != 0
    assert "https://github.com/Ty0x7/EchoSpeak.git" in (home / "git.log").read_text()
    assert _untouched(home)


# ── ~/.echospeak is the user's own folder ───────────────────────────
@pytest.mark.parametrize("where", ["{home}/.echospeak", "{home}/.echospeak/", "{home}/x/../.echospeak", "{home}/link"])
def test_it_never_installs_into_the_folder_with_the_users_own_files(box, where):
    home, _tools, _repo, env = box
    (home / "x").mkdir()
    (home / "link").symlink_to(home / ".echospeak")
    done = _run(env, "y", INSTALL_DIR=where.format(home=home))
    assert done.returncode != 0 and "own" in done.stdout and _untouched(home)


def test_a_moved_own_folder_is_refused_too_even_before_it_exists(box):
    home, _tools, _repo, env = box
    done = _run(env, "y", INSTALL_DIR=f"{home}/echo-mine", ECHOSPEAK_HOME=f"{home}/echo-mine/")
    assert done.returncode != 0 and not (home / "echo-mine").exists()


def test_an_older_install_in_that_folder_is_left_alone_and_explained(box):
    home, _tools, repo, env = box
    shutil.rmtree(home / APP)
    shutil.rmtree(home / ".echospeak")
    own = home / ".echospeak"
    subprocess.run(["git", "clone", "-q", str(repo), str(own)], check=True, env=env)
    (own / "apps" / "backend" / "data").mkdir()
    (own / CHATS).write_text("my chats")
    (own / "skills").mkdir()
    before = sorted(str(p) for p in own.rglob("*") if ".git/" not in str(p))
    done = _run(env, "")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sorted(str(p) for p in own.rglob("*") if ".git/" not in str(p)) == before
    assert (own / CHATS).read_text() == "my chats" and (home / APP / "start").exists()
    assert str(own / "apps/backend/data") in done.stdout
    assert "Delete" not in done.stdout                      # the user's own files are in there too
    assert "AGENTS.md" in done.stdout                       # the one there came with EchoSpeak: the user should know
    (own / "AGENTS.md").write_text("call me Sam")
    assert "AGENTS.md" not in _run(env, "y").stdout         # now it is the user's own


@pytest.mark.parametrize("make", ["folder", "file", "empty", "home"])
def test_a_folder_that_is_not_an_echospeak_copy_is_refused(box, make):
    home, _tools, _repo, env = box
    target = home / "Documents"
    if make == "file":
        target.write_text("mine")
    else:
        target.mkdir()
        if make != "empty":
            (target / "letter").write_text("mine")
    before = sorted(str(p) for p in home.rglob("*"))
    done = _run(env, "y", INSTALL_DIR=str(home if make == "home" else target))
    assert done.returncode != 0 and ("your own" if make == "home" else "not an EchoSpeak") in done.stdout
    assert sorted(str(p) for p in home.rglob("*")) == before


def test_root_is_refused_even_from_inside_a_checkout(box):
    home, _tools, _repo, env = box
    done = subprocess.run(["bash", str(SCRIPT)], input="y", env={**env, "INSTALL_DIR": "/"}, cwd=home / APP,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and _untouched(home)
