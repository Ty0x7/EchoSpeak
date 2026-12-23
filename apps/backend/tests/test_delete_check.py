"""Deletes that used to run with no approval card because `rm` was spelled another way (#452)."""

from __future__ import annotations

import pytest

from agent.lean import approvals, removal_scope
from agent.lean import terminal as term

# Each of these deletes real files, in the sandbox too: the workspace there is the owner's own folder.
DELETES = [
    "/bin/rm -rf src",
    "/usr/bin/rm notes.md",
    r"\rm -rf src",
    '"rm" -rf src',
    "'rm' -rf src",
    "r''m -rf src",
    "alias zap=rm; zap -rf src",
    "alias zap='rm -rf'\nzap src",
    "ls\n/bin/rm -rf src",
    "true && /bin/rm -rf src",
    "if true; then /bin/rm -rf src; fi",
    "(/bin/rm -rf src)",
    "echo $(/bin/rm -rf src)",
    'echo "$(/bin/rm -rf src)"',
    "echo `/bin/rm -rf src`",
    "X=1 /bin/rm -rf src",
    "sudo -n /bin/rm -rf src",
    "env -i /bin/rm -rf src",
    "timeout 5 /bin/rm -rf src",
    "command /bin/rm -rf src",
    "busybox rm -rf src",
    "ls | xargs /bin/rm",
    "ls | xargs -n1 rm",
    "find . -name '*.py' -exec /bin/rm {} +",
    "find . -name '*.py' -delete",
    "sh -c 'rm -rf src'",
    "bash -lc '/bin/rm -rf src'",
    "bash -c \"sh -c 'rm -rf src'\"",
    "eval 'rm -rf src'",
    "x=rm; $x -rf src",
    "x=/bin/rm; ${x} -rf src",
    "$(which rm) -rf src",
    "/bin/rmdir src",
    "/usr/bin/unlink a.txt",
    "/usr/bin/shred a.txt",
    "/usr/bin/truncate -s 0 a.txt",
    "python3 -c \"import shutil; shutil.rmtree('src')\"",
    "python -c 'import os; os.remove(\"a.txt\")'",
    "python3 -c \"from pathlib import Path; Path('a.txt').unlink()\"",
    "python3 -c \"import os; os.system('rm -rf src')\"",
    "python3 - <<'EOF'\nimport shutil\nshutil.rmtree('src')\nEOF",
    "python3 <<EOF\nfrom shutil import rmtree\nrmtree('src')  # don't keep it\nEOF",
    ".venv/bin/python -c \"import shutil; shutil.rmtree('src')\"",
    "node -e \"require('fs').rmSync('src',{recursive:true})\"",
    "timeout 5 python3 -Bc \"import shutil; shutil.rmtree('src')\"",
    "uv run python -c \"import shutil; shutil.rmtree('src')\"",
    "node --eval \"fs.unlinkSync('a.txt')\"",
    "perl -e 'system(\"rm -rf src\")'",
    "perl -e 'unlink \"a.txt\"'",
    "ruby -e 'FileUtils.rm_rf(\"src\")'",
    "ruby -e 'File.delete(\"a.txt\")'",
    "npx rimraf src",
    "npx --yes rimraf src",
    "node_modules/.bin/rimraf src",
    "rsync -a --delete empty/ src/",
    "rsync -a --delete-after empty/ src/",
    "rsync -a --remove-source-files src/ out/",
    "/usr/bin/git clean -fd",
    "git -C sub clean -fd",
    "git -c core.pager=cat reset --hard",
]

# Everyday work, and text that only mentions a delete. None of these asked before, and none may start to.
UNASKED = [
    "ls",
    "ls -la /bin",
    "python script.py",
    "python3 -m pytest -q",
    "python3 -c 'print(1)'",
    "python3 -c \"import os; print(os.listdir('.'))\"",
    "node -e \"console.log(1)\"",
    "node build.js",
    "npm run build",
    "npx vite build",
    "npm test -- --run",
    "rsync -a src/ out/",
    "git status --short",
    "git -C sub status",
    "git diff --staged",
    "sh -c 'ls -la'",
    "bash run.sh",
    "find . -name '*.py'",
    "find . -name '*.py' -exec wc -l {} +",
    "ls | xargs wc -l",
    "grep -rn 'shutil.rmtree' src",
    "grep -rn rmSync src",
    "cat docs/rm.md",
    "cat ./rm",
    "echo perform",
    "alias ll='ls -la'; ll",
    "$PYTHON -m pytest -q",
    "\"$VENV/bin/python\" script.py",
    "make format",
    # Found by replaying real commands: a pytest option and a variable read as a delete because of a word elsewhere.
    ".venv/bin/python -m pytest -q -p no:cacheprovider tests/test_x.py; grep -n 'os.remove(' src.py",
    "timeout 60 python3 -m pytest -q -p no:cacheprovider; grep -n 'rmtree' src.py",
    "python3 tool.py -c; grep -n rmtree src.py",
    "$V -m pytest -q; echo 'rm-free'",
    "x=$(date); echo 'an rm-free day'",
    "which rm",
    "echo \"it's fine\"",
    "echo it's an unclosed quote",
    "",
]


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")


@pytest.fixture()
def host(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(term, "execution_mode", lambda: "host")


@pytest.mark.parametrize("command", DELETES)
def test_every_spelling_of_a_delete_asks_in_the_sandbox(sandbox, command):
    needed, reason = term.approval_for({"command": command})
    assert needed and "delete or overwrite" in reason


@pytest.mark.parametrize("command", DELETES)
def test_every_spelling_of_a_delete_asks_on_this_pc(host, command):
    assert term.approval_for({"command": command})[0]


@pytest.mark.parametrize("command", DELETES)
def test_no_spelling_of_a_delete_can_be_always_allowed(command):
    # "Always allow" for this PC or the internet must not carry a delete with it.
    assert approvals.scope_for("terminal", {"command": command}, "outside the sandbox") is None


@pytest.mark.parametrize("command", UNASKED)
def test_ordinary_commands_stay_unasked(sandbox, command):
    assert term.approval_for({"command": command}) == (False, "")


@pytest.mark.parametrize("command", ['"rm" -rf ~', "r''m -rf /", "sh -c '/bin/rm -rf /home'"])
def test_the_floor_sees_through_quoting(command):
    # The short list that asks even with approvals set to "never".
    assert approvals.catastrophic_command(command)


def test_a_full_path_rm_is_held_to_what_the_user_asked_to_remove(tmp_path):
    (tmp_path / "notes.md").write_text("x", encoding="utf-8")
    for command in ("/bin/rm notes.md", "r''m notes.md"):
        found = removal_scope.removal("terminal", {"command": command}, tmp_path)
        assert found is not None and [p.name for p in found.targets] == ["notes.md"]
    assert removal_scope.removal("terminal", {"command": "ls /bin"}, tmp_path) is None


def test_a_huge_or_deeply_nested_command_is_still_checked_quickly():
    import time

    from agent.lean import delete_check
    started = time.monotonic()
    assert delete_check.deletes("echo " + "a " * 50_000 + "; /bin/rm x")
    assert delete_check.deletes("$(" * 400 + "/bin/rm x" + ")" * 400)
    assert not delete_check.deletes("echo '" + "$(" * 2000 + "'")
    assert time.monotonic() - started < 3
