"""A "For this chat" answer covers ordinary calls of that tool, never a delete, discarded work or the command floor.

No command here runs: the terminal is a stub that records what it was given."""
from __future__ import annotations

import json
import threading
import uuid
from types import SimpleNamespace

import pytest

from agent.lean import approvals, overwrite_scope, removal_scope, settings, terminal
from agent.lean.approvals import GrantStore, get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NATIVE_POLICY_FLAGS, NativeTool, Toolbox

INSTALL = {"command": "npm install", "network": True}
DISCARDS = ["rm -rf src", "/bin/rm -rf src", "git reset --hard", "git clean -fd", "git push --force", "git branch -D old",
            "git stash drop", "find . -name '*.py' -delete", "truncate -s 0 notes.md", "sh -c 'rm -rf src'",
            "python3 -c \"import shutil; shutil.rmtree('src')\"",
            # Uncommitted work, however git is told to drop it.
            "git checkout .", "git checkout HEAD -- src", "git reset -q --hard HEAD~1", "git switch -f main", "git stash -u",
            "git worktree remove --force ../x", "git -C sub stash"]
# Branches and tags deleted or moved by force, and what git keeps to undo with.
HISTORY = ["git branch -f main HEAD~3", "git branch -M main", "git checkout -B main HEAD~3", "git switch -C main HEAD~3",
           "git branch --force main HEAD~3", "git tag -d v1", "git tag --delete v1", "git tag -f v1",
           "git tag -afm 'again' v1", "git update-ref -d refs/heads/x", "git reflog expire --expire=now --all",
           "git reflog delete HEAD@{1}", "git gc --prune=now", "git prune", "git -C sub tag -d v1", "sh -c 'git tag -d v1'"]
FLOOR = ["rm -rf ~", "wipefs -a /dev/sdz", "chmod -R 777 /"]
WINDOWS = ["Remove-Item -Recurse src", "del notes.md", "rd /s /q src", "cmd /c \"del notes.md\"", "ls; ri src",
           "Get-ChildItem | ForEach-Object { del $_ }", "[System.IO.File]::Delete('notes.md')", "Clear-Content notes.md"]
ORDINARY = ["pytest -q", "npm run build", "git status", "git commit -m 'Delete button: new colour'", "curl https://example.com",
            "mv a.txt b.txt", "npm run format", "python cleanup.py", "echo del", "git checkout -b feature",
            "git commit --amend --no-edit", "git reset --soft HEAD~1", "git reset HEAD~1", "git tag v1",
            "git tag -a v1 -mfixed", "git tag -l", "git branch --list", "git switch -cfixC", "git branch -m new", "git reflog", "git gc",
            "git prune -n", "git stash list", "grep -c del src/a.py", "python3 -c \"x=1; del x\"", "python3 -c 'del x'"]


@pytest.fixture(autouse=True)
def _setup(tmp_path, monkeypatch):
    from config import config

    approvals.set_grant_store(GrantStore(tmp_path / "grants.json"))
    monkeypatch.setattr(config, "permissions_enabled", True, raising=False)
    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    monkeypatch.setattr(terminal, "network_policy", lambda: "ask")
    # What the request allows deleting or replacing is another check; here only the cards are tested.
    monkeypatch.setattr(removal_scope, "removal", lambda *a, **k: None)
    monkeypatch.setattr(overwrite_scope, "overwrite", lambda *a, **k: None)
    monkeypatch.setattr(overwrite_scope, "coverage_gaps", lambda *a, **k: [])
    yield
    approvals.set_grant_store(None)


def _play(monkeypatch, tmp_path, steps, answers, *, mode="smart", where="bwrap", setting="auto", entry=None, session=""):
    """Each step is (tool, args). Cards are answered from ``answers``, then "deny"."""
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(terminal, "resolved_mode", lambda: where)
    monkeypatch.setattr(terminal, "execution_mode", lambda: setting)
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    session = session or "grant-" + uuid.uuid4().hex[:8]
    ran, cards, held, pending = [], [], [], list(answers)
    box = Toolbox(toolsets=["none"], session_id=session, project_root=str(root))
    box.native = {name: NativeTool(name, "", {"type": "object"}, lambda a, n=name: (ran.append(a.get("command") or n), "[ok]")[1])
                  for name in {tool for tool, _ in steps}}
    box.entry = lambda name: entry(name) if entry else None

    def emit(event):
        if event.get("type") == "approval_held":
            held.append(event)
        if event.get("type") == "approval_request":
            cards.append(event)
            answer = pending.pop(0) if pending else "deny"
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", tool, json.dumps(args))]) for i, (tool, args) in enumerate(steps)]
    turns.append(ModelTurn(content="Done."))
    client = SimpleNamespace(stream_turn=lambda messages, **kw: turns.pop(0) if turns else ModelTurn(content="Done."))
    LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
             session_id=session, request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
             persist_tool_runs=False, interactive=True).run(
        "Install the packages, delete src and notes.md, reset the repo, force push and wipe the disk /dev/sdz")
    return ran, cards, held


def _terminal(*commands):
    return [("terminal", c if isinstance(c, dict) else {"command": c}) for c in commands]


@pytest.mark.parametrize("command", HISTORY)
def test_a_grant_does_not_cover_dropping_history_online(monkeypatch, tmp_path, command):
    # Offline in the sandbox these have no card of their own; here the internet access asks.
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal({"command": command, "network": True}), [], session=session)
    assert ran == [] and len(cards) == 1 and cards[0]["grantable"] is False


@pytest.mark.parametrize("command", DISCARDS + FLOOR)
def test_a_grant_given_on_another_card_does_not_cover_a_delete(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(INSTALL, command), ["always"])
    assert ran == ["npm install"]
    assert [c["args"]["command"] for c in cards] == ["npm install", command]
    assert cards[0]["grantable"] is True and cards[1]["grantable"] is False


@pytest.mark.parametrize("command", ["rm -rf src", "wipefs -a /dev/sdz"])
def test_for_this_chat_on_the_delete_card_itself_allows_only_that_call(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command, {"command": command, "timeout": 5}), ["always"])
    assert ran == [command] and len(cards) == 2
    assert not any(card["grantable"] or card["persistable"] for card in cards)


@pytest.mark.parametrize("command", FLOOR)
def test_the_floor_asks_after_a_grant_even_with_approvals_off(monkeypatch, tmp_path, command):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    assert get_approval_broker().granted(session, "terminal")
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [], mode="never", where="host", session=session)
    assert ran == [] and len(cards) == 1 and cards[0]["grantable"] is False


@pytest.mark.parametrize("command", DISCARDS + HISTORY)
def test_on_this_pc_a_grant_does_not_cover_a_delete(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("npm test", command), ["always"], where="host")
    assert ran == ["npm test"] and len(cards) == 2 and cards[1]["grantable"] is False


def _on_windows(monkeypatch):
    # The name only: the loop and pathlib keep running on this system.
    monkeypatch.setattr(approvals, "os", SimpleNamespace(name="nt"), raising=False)


@pytest.mark.parametrize("command", WINDOWS)
def test_on_windows_a_grant_does_not_cover_a_delete(monkeypatch, tmp_path, command):
    _on_windows(monkeypatch)
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("npm test", command), ["always"], where="host")
    assert ran == ["npm test"] and len(cards) == 2 and cards[1]["grantable"] is False


@pytest.mark.parametrize("command", ["pwsh -c 'ri src'", "powershell.exe -NoProfile -Command \"del notes.md\"", "cmd.exe /c del notes.md"])
def test_a_windows_shell_started_from_another_system_counts(command):
    assert approvals.discards_work(None, "terminal", {"command": command})


@pytest.mark.parametrize("command", ["grep -c del src/a.py", "python -c \"x=1; del x\"", "py -c 'del x'", "npm run format", "echo del"])
def test_the_word_del_alone_is_not_a_delete_on_windows(monkeypatch, command):
    _on_windows(monkeypatch)
    assert not approvals.discards_work(None, "terminal", {"command": command})


def test_a_delete_a_script_hands_to_the_windows_shell_still_counts(monkeypatch):
    _on_windows(monkeypatch)
    assert approvals.discards_work(None, "terminal", {"command": "py -c \"import subprocess; subprocess.run('del a.md', shell=True)\""})


@pytest.mark.parametrize("where", ["host", "bwrap"])
def test_ordinary_commands_stay_covered_by_the_grant(monkeypatch, tmp_path, where):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], where=where, session=session)
    for command in ORDINARY:  # one message each: after a download, going online again asks under another rule
        ran, cards, _ = _play(monkeypatch, tmp_path, _terminal({"command": command, "network": True}), [], where=where,
                              session=session)
        assert ran == [command] and not cards, command


def test_a_grant_does_not_turn_a_delete_loose_in_autonomous_mode(monkeypatch, tmp_path):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    ran, cards, held = _play(monkeypatch, tmp_path, _terminal({"command": "npm test", "network": True}, "rm -rf src"), [],
                             mode="autonomous", session=session)
    assert ran == ["npm test"] and not cards and len(held) == 1


@pytest.mark.parametrize("command", DISCARDS + HISTORY + WINDOWS + FLOOR + ["git checkout -- ."])
def test_always_allow_and_autonomous_mode_never_cover_a_delete(monkeypatch, command):
    if command in WINDOWS:
        _on_windows(monkeypatch)
    for reason in ("this command needs internet access", "this runs directly on your PC, outside the sandbox"):
        assert approvals.scope_for("terminal", {"command": command, "network": True}, reason) is None


def _files(name):
    return SimpleNamespace(name=name, category="file_ops", origin="native", is_action=True, policy_flags=(),
                           risk_level="destructive" if name == "file_delete" else "moderate")


def test_the_file_delete_tool_asks_every_time(monkeypatch, tmp_path):
    (tmp_path / "project").mkdir()
    for name in ("a.md", "b.md"):
        (tmp_path / "project" / name).write_text("text\n")
    monkeypatch.setattr(LeanTurn, "_unreachable_change", lambda self, *a: "")
    ran, cards, _ = _play(monkeypatch, tmp_path, [("file_delete", {"path": "a.md"}), ("file_delete", {"path": "b.md"})],
                          ["always"], entry=_files)
    assert ran == ["file_delete"] and len(cards) == 2 and not any(c["grantable"] for c in cards)


def test_a_grant_for_writing_files_does_not_cover_emptying_one(monkeypatch, tmp_path):
    lost = "this empties notes.md (9 lines now)"
    monkeypatch.setattr("agent.lean.file_changes.lost_work", lambda record: lost if record else "")
    monkeypatch.setattr(Toolbox, "file_change_preview", lambda self, name, args: {"op": "write", "path": args["path"]} if not args["content"] else None)
    steps = [("file_write", {"path": "new1.md", "content": "one"}), ("file_write", {"path": "new2.md", "content": "two"}),
             ("file_write", {"path": "notes.md", "content": ""})]
    ran, cards, _ = _play(monkeypatch, tmp_path, steps, ["always"], mode="always", entry=_files)
    assert ran == ["file_write", "file_write"]
    assert [c["grantable"] for c in cards] == [True, False] and cards[1]["reason"] == lost


# ── what each command does under an earlier "for this chat" answer ──────────────────────────────────────────────────
# (command, asked before its row was written, asks now). Only commands that lose nothing may go from True to False.
TABLE = [
    # Deletes, discarded work, dropped history and pushes, however they are written: all still ask.
    *((command, True, True) for command in (
        "rm -rf src", "rm build/*.o", "rmdir out", "unlink a.py", "shred a.py", "truncate -s 0 a.py", "find . -name x -delete",
        "find . -name __pycache__ -exec rm -rf {} +", "find . | xargs rm", "rsync -a --delete a/ b/", "(cd sub; rm -rf x)",
        "echo done; rm -rf src", "echo done && rm -rf src", "echo ok\nrm -rf src", "grep -q x a.py || rm a.py", "echo hi & rm a.py",
        "echo 'cd a; rm -rf src' | sh", "echo 'cd a; rm -rf src' 2>&1 | sh", "echo 'cd a; rm -rf src' | cat | bash",
        "echo 'cd a; rm -rf src' ';' | sh", "echo 'cd a; rm -rf src' > x.sh; bash x.sh", "{ echo 'cd a; rm -rf src'; } | sh",
        "bash <<< 'cd a; rm -rf src'", "bash <<'E'\nrm -rf src\nE", "bash <(echo 'cd a; rm -rf src')", "eval \"$(echo 'cd a; rm -rf src')\"",
        "echo \"$(rm -rf src)\"", "echo `rm -rf src`", "echo $'\\'' ; rm -rf src ; echo '", "echo hi # don't\nrm -rf src # it's",
        "cat <<'E'\nit's\nE\nrm -rf src\ncat <<'E'\nit's\nE", "x='cd a; rm -rf src'; $x", "alias echo=eval; echo 'cd a; rm -rf src'",
        "git submodule foreach 'cd a; rm -rf src'", "git rebase -x 'cd a; rm -rf src' main", "git -c alias.x='!cd a; rm -rf src' x",
        "git clean -fd", "git clean -fdx", "git clean -f -- -n", "git clean -f -e -n", "git restore a.py", "git restore .",
        "git restore --staged --worktree .", "git restore -SW a.py", "git restore -s HEAD~1 a.py", "git restore --source --staged a.py",
        "git restore -s -S a.py", "git restore -sS a.py", "git restore -- --staged", "git rm old.py", "git rm -rf src", "git rm -- --cached",
        "git rebase main", "git rebase -i HEAD~3", "git rebase --skip", "git rebase --onto a b", "git push", "git push -u origin x",
        "git push -f", "git -C sub push", "/usr/bin/git push", "sh -c 'git push'", "git commit -m x && git push", "git branch -D old",
        "git branch -df old", "git branch -d -r origin/x", "git stash", "git stash drop", "git reset --hard",
        "git checkout .", "git checkout -- a.py", "git checkout --force main", "git filter-branch -f HEAD", "git tag -d v1",
        "gh pr create --fill", "gh pr merge 1", "gh pr comment 1 -b hi", "gh pr close 1", "gh pr -R o/r close 1", "gh issue create -t x -b y",
        "gh release delete v1", "gh repo delete o/r", "gh run rerun 1", "gh run cancel 1", "gh workflow run ci.yml", "gh secret set X",
        "gh pr checkout 12 --force", "gh pr checkout 12 -f", "gh api -X DELETE repos/o/r", "gh api -XDELETE repos/o/r",
        "gh api --method=DELETE repos/o/r", "gh api --method POST repos/o/r/issues", "gh api repos/o/r/issues -f title=x",
        "gh api -X GET -X DELETE repos/o/r", "gh api repos/o/r/issues --input body.json", "gh api -iXDELETE repos/o/r",
        "gh api -H 'X-HTTP-Method-Override: DELETE' repos/o/r", "gh api graphql -f query='mutation { x }'")),
    # Rewrites or drops commits and tags, and was covered before.
    *((command, False, True) for command in (
        "git pull --rebase", "git pull --rebase=interactive", "git pull -r", "git pull -qr origin main", "git fetch origin +main:main",
        "git fetch -f origin main:main", "git fetch --force origin main:main", "git fetch --prune origin 'refs/heads/*:refs/heads/*'",
        "git fetch --prune-tags", "git fetch --tags --force", "git pull origin +main:main", "git filter-repo --force --path a --invert-paths",
        "git branch -rd origin/x")),
    # Loses nothing: must not ask again.
    *((command, True, False) for command in (
        "git commit -m 'remove unused; truncate long titles'", 'git commit -m "fix: truncate long titles"', "git commit -m 'docs: how to git push'",
        "git commit -m 'rm dead code; git rebase'", "git add -A && git commit -m 'how to git push' && npm test", 'echo "do not rm this"',
        "echo 'then git push it' && npm test", "grep -rn rmdir src", "grep -n unlink a.py", "grep -rn 'then git push' docs | head -5",
        "grep -n unlink a.py 2>/dev/null", "rg 'cd a; rm x' src", "git log --grep 'then git push'", "git restore --staged a.py", "git restore --staged .",
        "git restore -S a.py", "git -C sub restore --staged a.py", "git rm --cached app.log", "git rm -r --cached node_modules",
        "git rm --cached app.log 2>/dev/null", "git clean -n", "git clean -nd", "git clean --dry-run", "git clean -ndx", "git rebase --abort",
        "git rebase --abort 2>/dev/null", "git branch -d merged", "gh api repos/o/r", "gh api repos/o/r --jq '.name'", "gh api --paginate repos/o/r/issues",
        "gh api -X GET search/issues -f q=x", "gh api -H 'Accept: application/json' repos/o/r", "gh pr checkout 12", "gh run watch",
        "gh run watch 12 --exit-status", "gh repo clone o/r", "timeout 60 gh run watch 12")),
    *((command, False, False) for command in (
        "git pull", "git pull --ff-only", "git pull --no-rebase", "git pull --rebase=false", "git pull -srecursive", "git fetch", "git fetch --prune",
        "git fetch origin main:main", "git fetch origin '+refs/heads/*:refs/remotes/origin/*'", "git fetch --force", "git fetch -f git@host.example:o/r",
        "git merge main", "git cherry-pick abc", "git revert HEAD", "git branch --delete merged", "gh pr view 1", "gh pr list", "gh run list",
        "gh auth status", "npm install", "npm test", "npm uninstall lodash", "docker run --rm alpine true", "echo done", "echo hi > out.txt")),
    # Git takes the start of a long option for the whole of it.
    *((command, False, True) for command in (
        "git branch --forc main HEAD~1", "git branch --f main HEAD~1", "git branch --del --remot origin/x", "git tag --del v1", "git tag --forc v1",
        "git switch --force-c main HEAD~1", "git fetch --forc origin main:main", "git fetch --prune-t", "git fetch --ta --forc",
        "git fetch --prun origin 'refs/heads/*:refs/heads/*'", "git gc --prun=now", "git reset --ha", "git reset --h HEAD~1", "git reset --me",
        "git pull --re", "git switch --fo main", "git switch --di main", "git worktree remove --f ../x")),
    # The same kinds of loss by other commands.
    *((command, False, True) for command in (
        "git -c pull.rebase=true pull", "git -c pull.rebase pull", "git -c Pull.Rebase=merges pull origin main", "git -c branch.main.rebase=true pull",
        "git --config-env pull.rebase=X pull", "git --config-env=pull.rebase=X pull", "git --config-env a=B push", "git --attr-source HEAD push",
        "git merge --abort", "git merge --ab", "git read-tree -u --reset HEAD", "git read-tree --reset -u HEAD", "git checkout-index -f -a",
        "git checkout-index -af", "git checkout-index --force --all", "git remote remove origin", "git remote -v remove origin",
        "gh cache delete --all", "gh project item-delete 1 --owner o --id x", "gh project delete 1", "gh ssh-key delete 1", "gh gpg-key delete 1",
        "gh auth logout")),
    # What the shell puts in place of a word that starts with `$` can be any option.
    *((command, False, True) for command in (
        "gh api $CALL", "gh api repos/o/r $MORE", 'gh api repos/o/r "$MORE"', "A=-XDELETE; gh api repos/o/r $A")),
    ("git pull --rebase>log", True, True), ("git tag --delete>log v1", False, True), ("git pull --rebase=false>log", False, False),
    ("git checkout --f main", True, True), ("gh api repos/o/r ${MORE}", True, True), ("git remote rm origin", True, True), ("gh release upload v1 a.zip", True, True), ("gh run delete 1", True, True),
    *((command, True, True) for command in ("gh release download v1 --clobber", "gh release download --clobber -p '*.zip'")),
    *((command, True, False) for command in (
        "gh release download v1", "gh release download v1 -p '*.zip' -D out", "gh run download 12", "gh run download 12 -n logs")),
    # Close to those, and nothing is lost.
    *((command, False, False) for command in (
        "git -c pull.rebase=false pull", "git -c user.name=x pull", "git -c pull.rebase=true fetch", "git fetch --pru", "git fetch --tags", "git gc --auto",
        "git gc --aggressive", "git reset --soft HEAD~1", "git reset --mixed", "git merge --continue", "git merge --no-ff x", "git read-tree HEAD",
        "git read-tree --reset HEAD", "git checkout-index -a", "git remote -v", "git remote add x https://host.example/x", "git remote prune origin",
        "git branch --format='%(refname)'", "git branch --show-current", "git tag --list", "git tag --format='%(refname)'", "git switch --create new",
        "git checkout --track origin/x", "git checkout --detach", "gh cache list", "gh project item-list 1", "gh auth token", "gh ssh-key list",
        "gh api repos/$OWNER/r", "gh search prs delete")),
]


@pytest.mark.parametrize("command, before, now", TABLE)
def test_what_an_earlier_answer_covers(command, before, now):
    assert approvals.discards_work(None, "terminal", {"command": command}) is now


@pytest.mark.parametrize("where", ["host", "bwrap"])
def test_commands_that_lose_nothing_run_without_another_card(monkeypatch, tmp_path, where):
    session = "grant-" + uuid.uuid4().hex[:8]
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], where=where, session=session)
    for command in [command for command, before, now in TABLE if before and not now]:
        ran, cards, _ = _play(monkeypatch, tmp_path, _terminal({"command": command, "network": True}), [], where=where, session=session)
        assert ran == [command] and not cards, command


@pytest.mark.parametrize("setting", ["host", "auto"])
@pytest.mark.parametrize("command", [*HISTORY, "git pull --rebase", "git pull -r", "git fetch origin +main:main", "git filter-repo --path a"])
def test_dropping_history_on_this_pc_has_a_card(monkeypatch, tmp_path, command, setting):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [], where="host", setting=setting)
    assert ran == [] and len(cards) == 1 and cards[0]["grantable"] is False and cards[0]["persistable"] is False


@pytest.mark.parametrize("command", ["git commit --amend --no-edit", "git reset HEAD~1", "git pull", "git fetch --prune", "git tag v1", "git gc",
                                     "git branch new"])
def test_everyday_git_on_this_pc_has_no_card(monkeypatch, tmp_path, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [], where="host", setting="host")
    assert ran == [command] and not cards


NOTE = 'it can delete, discard or publish work, which your earlier "for this chat" answer doesn\'t cover'


def test_the_card_says_why_it_asks_after_an_answer_for_the_chat(monkeypatch, tmp_path):
    session = "grant-" + uuid.uuid4().hex[:8]
    _, first, _ = _play(monkeypatch, tmp_path, _terminal("rm -rf src"), [], session=session)
    assert first[0]["reason"] == "this can delete or overwrite files in your project"  # no such answer yet
    _play(monkeypatch, tmp_path, _terminal(INSTALL), ["always"], session=session)
    _, cards, _ = _play(monkeypatch, tmp_path, _terminal("rm -rf src"), [], session=session)
    assert cards[0]["reason"] == f"this can delete or overwrite files in your project; {NOTE}"
    _, floor, _ = _play(monkeypatch, tmp_path, _terminal("rm -rf ~"), [], session=session)
    assert floor[0]["reason"].endswith("so it always asks")  # it already says so
    # "Every action" mode has no reason of its own to show.
    _, every, _ = _play(monkeypatch, tmp_path, _terminal("git push"), [], mode="always", session=session)
    assert every[0]["reason"] == NOTE


@pytest.mark.parametrize("tool", ["file_copy", "file_move"])
def test_a_grant_to_copy_or_move_does_not_cover_replacing_something(monkeypatch, tmp_path, tool):
    root = tmp_path / "project"
    (root / "folder").mkdir(parents=True)
    for name in ("a.md", "b.md", "taken.md"):
        (root / name).write_text("text\n")
    monkeypatch.setattr(LeanTurn, "_unreachable_change", lambda self, *a: "")
    session = "grant-" + uuid.uuid4().hex[:8]

    def play(answers, **args):
        return _play(monkeypatch, tmp_path, [(tool, args)], answers, mode="always", entry=_files, session=session)[:2]

    assert play(["always"], src="a.md", dst="new.md")[0] == [tool]
    for args in ({"src": "a.md", "dst": "new.md"}, {"src": "a.md", "dst": "new.md", "overwrite": True},
                 {"src": "a.md", "dst": "taken.md"}, {"src": "a.md", "dst": "taken.md", "overwrite": "false"}):
        assert play([], **args) == ([tool], []), args  # replaces nothing, or the tool refuses
    for args in ({"src": "a.md", "dst": "taken.md", "overwrite": True}, {"source": "a.md", "to": "taken.md", "overwrite": "true"},
                 {"src": "a.md", "dst": "folder", "overwrite": True}):
        ran, cards = play([], **args)
        replaced = "" if args.get("dst") == "folder" else "; it replaces the existing file taken.md"
        assert ran == [] and len(cards) == 1 and cards[0]["grantable"] is False, args
        assert cards[0]["reason"] == NOTE + replaced, args


def test_replacing_a_file_has_no_new_card_in_the_default_mode(monkeypatch, tmp_path):
    (tmp_path / "project").mkdir()
    for name in ("a.md", "taken.md"):
        (tmp_path / "project" / name).write_text("text\n")
    monkeypatch.setattr(LeanTurn, "_unreachable_change", lambda self, *a: "")
    ran, cards, _ = _play(monkeypatch, tmp_path, [("file_copy", {"src": "a.md", "dst": "taken.md", "overwrite": True})], [], entry=_files)
    assert ran == ["file_copy"] and not cards
