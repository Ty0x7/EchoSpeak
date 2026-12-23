"""Git commands that throw away uncommitted work ask first, whatever the spelling or option order."""

from __future__ import annotations

import pytest

from agent.lean import approvals
from agent.lean import terminal as term

DISCARDS = [
    "git checkout .",
    "git checkout ./",
    "git checkout -- .",
    "git checkout -- src/a.py",
    "git checkout HEAD -- src",
    "git checkout HEAD src/a.py",
    "git checkout HEAD~2 .",
    "git checkout notes.md",
    "git checkout src/",
    "git checkout docs/2024.txt",
    "git checkout '*.py'",
    "git checkout -f",
    "git checkout -f main",
    "git checkout main --force",
    "git checkout -qf main",
    "git checkout -f -b new",
    "git checkout --theirs src/a.py",
    "git checkout --ours .",
    "git checkout --pathspec-from-file=list.txt",
    "git checkout . 2>/dev/null",
    "git checkout .>log 2>&1",
    "git stash>/dev/null",
    "git stash> log",
    "git reset HEAD~1 --hard>/dev/null 2>&1",
    "git switch -f main>log",
    "git >log checkout .",
    "git checkout 'fix ->' .",
    "git checkout \"a>\" -- src/app.py",
    "git -c 'x.y=a>' checkout .",
    "git \"stash\">/dev/null",
    "git switch -f main",
    "git switch main --force",
    "git switch --discard-changes main",
    "git reset --hard",
    "git reset -q --hard HEAD~1",
    "git reset HEAD~1 --hard",
    "git reset --merge",
    "git reset --quiet --merge ORIG_HEAD",
    "git stash",
    "git stash -u",
    "git stash -m wip",
    "git stash --include-untracked",
    "git stash push -m wip",
    "git stash push src/a.py",
    "git stash save wip",
    "git stash drop",
    "git stash clear",
    "git restore .",
    "git restore --staged --worktree .",
    "git clean -fd",
    "git worktree remove --force ../wt",
    "git worktree remove ../wt -f",
    "git branch -D old",
    "git branch --delete --force old",
    "git branch -d -f old",
    # The same commands reached another way.
    "git -C sub checkout .",
    "git -c core.pager=cat reset -q --hard",
    "git --no-pager stash",
    "/usr/bin/git checkout .",
    "git fetch && git checkout .",
    "git status; git reset HEAD~1 --hard",
    "sh -c 'git checkout .'",
    "timeout 30 git reset -q --hard",
    "git diff --name-only | xargs git checkout HEAD --",
    "GIT_PAGER=cat git stash",
]

# Loses nothing: these ran without a card before, and must go on doing so.
KEEPS = [
    "git checkout main",
    "git checkout -",
    "git checkout feature/login",
    "git checkout release/11.18.0",
    "git checkout v1.2.3",
    "git checkout 2.x",
    "git checkout release/1.0.rc1",
    "git checkout -b new",
    "git checkout -b new origin/main",
    "git checkout -bfix",
    "git checkout -b fix-f origin/release/1.2",
    "git checkout -B new origin/main",
    "git checkout --track origin/feature",
    "git checkout -t origin/feature",
    "git checkout --orphan pages",
    "git checkout --detach HEAD~1",
    "git checkout -q main",
    "git checkout main 2>/dev/null",
    "git checkout main 2>&1 | tail -1",
    "git checkout main > /dev/null 2>&1",
    "git checkout main>/dev/null",
    "git checkout main> /dev/null",
    "git stash list>log",
    "git reset HEAD>/dev/null",
    "git checkout main --",
    "git checkout main || git checkout master",
    'git checkout "$BRANCH"',
    "git switch main",
    "git switch -c new",
    "git switch -cfix",
    "git switch -c new origin/main",
    "git switch --create new",
    "git switch --detach HEAD~1",
    "git switch -",
    "git reset",
    "git reset HEAD",
    "git reset HEAD src/a.py",
    "git reset -q src/a.py",
    "git reset -- src/a.py",
    "git reset --soft HEAD~1",
    "git reset --mixed HEAD~1",
    "git reset --keep main",
    "git stash list",
    "git stash show -p",
    "git stash pop",
    "git stash apply",
    "git stash branch wip",
    "git worktree add ../wt main",
    "git worktree list",
    "git worktree remove ../wt",
    "git branch",
    "git branch new",
    "git branch --list '*fix*'",
    "git add -f dist/app.js",
    "git fetch --force",
    "git log -- .",
    "git diff HEAD -- src",
    "git show HEAD:src/a.py",
    "git commit -m 'git checkout . was wrong'",
    "echo git checkout .",
]


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")


@pytest.fixture()
def host(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(term, "execution_mode", lambda: "host")


@pytest.mark.parametrize("command", DISCARDS)
def test_discarding_uncommitted_work_asks_in_the_sandbox(sandbox, command):
    needed, reason = term.approval_for({"command": command})
    assert needed and "delete or overwrite" in reason


@pytest.mark.parametrize("command", DISCARDS)
def test_discarding_uncommitted_work_asks_on_this_pc_and_is_never_always_allowed(host, command):
    assert term.approval_for({"command": command})[0]
    for reason in ("outside the sandbox", "this command needs internet access"):
        assert approvals.scope_for("terminal", {"command": command}, reason) is None


@pytest.mark.parametrize("command", KEEPS)
def test_git_commands_that_lose_nothing_do_not_ask(sandbox, command):
    assert term.approval_for({"command": command}) == (False, "")
