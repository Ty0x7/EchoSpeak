"""Round 2 of the safe-delete review: the check holds for what is on disk when the rm runs, a push card can never
be granted or auto-approved, and the old tool_needs_approval signature still works."""

from __future__ import annotations

import os
import subprocess
import time

import pytest

from agent.lean import approvals, terminal as term
from agent.lean.approvals import scope_for, tool_needs_approval

SAFE = term.SAFE_DELETE_REASON
ASK = "this can delete or overwrite files in your project"


def _init(root, git=True):
    for d in ("dist", "src", "coverage", "node_modules"):
        (root / d).mkdir(parents=True)
    (root / "src/app.py").write_text("print(1)\n")
    (root / "dist/out.js").write_text("x\n")
    if git:
        (root / ".gitignore").write_text("dist/\ncoverage/\nnode_modules/\n")
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)


@pytest.fixture
def proj(tmp_path, monkeypatch):
    from config import config

    root = (tmp_path / "proj").resolve()
    root.mkdir()
    _init(root)
    monkeypatch.setattr(config, "file_tool_root", str(root), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [], raising=False)
    return root


def ask(cmd, **extra):
    with approvals.approval_scope("", "chat-1"):
        return term.approval_for({"command": cmd, **extra})


def test_the_old_three_argument_signature_still_works(proj):
    assert tool_needs_approval(None, "terminal", {"command": "ls"}) == (False, "")
    assert tool_needs_approval(None, "terminal", {"command": "rm -rf src"})[0] is True


# --- H1: the rm is judged on what is on disk when it runs --------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "ln -s . coverage && rm -rf coverage/src",
    "mv src coverage && rm -rf coverage",
    "ln -s . dist && rm -rf dist/src",
    "mv src build; rm -rf build",
    "rm -rf node_modules && ln -s src node_modules && rm -rf node_modules/",
    "rm -rf dist && rm -rf dist",
    "rm -rf dist; ls",
    "ls && rm -rf dist",
])
def test_a_chained_command_never_gets_the_cleanup_class(proj, cmd):
    needs, reason = ask(cmd)
    assert needs and reason != SAFE
    assert scope_for("terminal", {"command": cmd}, reason) is None


def test_a_source_folder_moved_into_a_build_name_asks(proj):
    # The two-call version: `mv src dist` has no card of its own; the later `rm -rf dist` must still ask.
    import shutil

    shutil.rmtree(proj / "dist")
    os.rename(proj / "src", proj / "dist")
    assert ask("rm -rf dist") == (True, ASK)
    assert ask("rm -rf dist/app.py") == (True, ASK)


def test_the_same_move_into_an_existing_build_folder_asks(proj):
    os.rename(proj / "src", proj / "coverage" / "src")
    assert ask("rm -rf coverage") == (True, ASK)
    assert ask("rm -rf coverage/src") == (True, ASK)


def test_tracked_source_under_a_build_name_never_counts_as_build_output(proj):
    (proj / "tools" / "build").mkdir(parents=True)
    (proj / "tools" / "build" / "make.py").write_text("x")
    subprocess.run(["git", "-C", str(proj), "add", "-A"], check=True)
    assert ask("rm -rf tools/build") == (True, ASK)
    assert ask("rm -rf tools/build/make.py") == (True, ASK)


def test_an_unignored_untracked_folder_with_files_asks(proj):
    (proj / "build").mkdir()
    (proj / "build" / "notes.md").write_text("mine")
    assert ask("rm -rf build") == (True, ASK)  # build/ is not in .gitignore here


def test_ignored_build_output_still_runs(proj):
    assert ask("rm -rf dist") == (True, SAFE)
    assert ask("rm -rf dist node_modules") == (True, SAFE)


def test_a_missing_build_folder_is_fine(proj):
    assert ask("rm -rf coverage/nothing-here") == (True, SAFE)


def test_a_link_whose_real_path_leaves_the_build_folder_asks(proj, tmp_path):
    os.symlink(proj / "src", proj / "dist" / "inner")
    assert ask("rm -rf dist/inner") == (True, ASK)
    assert ask("rm -rf dist/inner/") == (True, ASK)


# --- non-git projects ------------------------------------------------------------------------------------

@pytest.fixture
def plain(tmp_path, monkeypatch):
    from config import config

    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # the scratch folder sits inside this repo's checkout

    root = (tmp_path / "plain").resolve()
    root.mkdir()
    _init(root, git=False)
    monkeypatch.setattr(config, "file_tool_root", str(root), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [], raising=False)
    return root


def test_without_git_a_folder_with_no_build_marker_asks(plain):
    assert ask("rm -rf dist") == (True, ASK)


def test_without_git_a_cache_nobody_touched_since_its_marker_runs(plain):
    marker = plain / "node_modules" / ".package-lock.json"
    (plain / "node_modules" / "p").mkdir()
    (plain / "node_modules" / "p" / "i.js").write_text("x")
    old = time.time() - 100
    for f in (plain / "node_modules" / "p" / "i.js", plain / "node_modules" / "p"):
        os.utime(f, (old - 50, old - 50))
    marker.write_text("{}")
    assert ask("rm -rf node_modules/p") == (True, SAFE)


def test_without_git_a_file_newer_than_the_marker_asks(plain):
    marker = plain / "node_modules" / ".package-lock.json"
    marker.write_text("{}")
    os.utime(marker, (time.time() - 100, time.time() - 100))
    (plain / "node_modules" / "mine.py").write_text("work")
    assert ask("rm -rf node_modules") == (True, ASK)


def test_without_git_a_moved_in_source_folder_asks_even_with_old_mtimes(plain):
    marker = plain / "node_modules" / ".package-lock.json"
    marker.write_text("{}")
    os.utime(marker, (time.time() - 100, time.time() - 100))
    os.rename(plain / "src", plain / "node_modules" / "src")  # keeps old mtimes, but the move changes ctime
    assert ask("rm -rf node_modules") == (True, ASK)


# --- M1-M3: what "undo can restore" means ---------------------------------------------------------------

def _entry(target, backup, thread="chat-1", root=""):
    return {"original_path": str(target), "backup_path": str(backup), "thread_id": thread, "project_root": str(root)}


def test_undo_copies_are_compared_by_bytes(proj, tmp_path, monkeypatch):
    target = proj / "bin.dat"
    target.write_bytes(b"\xff\xfe\x00a")
    backup = tmp_path / "b.bak"
    backup.write_bytes(b"\xef\xbf\xbd\xef\xbf\xbd\x00a")  # what a lossy text backup would hold
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [_entry(target, backup, root=proj)])
    assert ask("rm bin.dat") == (True, ASK)
    target.write_bytes(b"\xff\xfe\x00b")  # different invalid bytes, same text once decoded with replacement
    backup.write_bytes(b"\xff\xfe\x00a")
    assert ask("rm bin.dat") == (True, ASK)


def test_a_backup_from_another_chat_does_not_count(proj, tmp_path, monkeypatch):
    target = proj / "notes.txt"
    target.write_text("mine\n")
    backup = tmp_path / "n.bak"
    backup.write_text("mine\n")
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [_entry(target, backup, thread="other-chat", root=proj)])
    assert ask("rm notes.txt") == (True, ASK)
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [_entry(target, backup, root=proj)])
    assert ask("rm notes.txt") == (True, SAFE)


def test_a_backup_from_another_project_does_not_count(proj, tmp_path, monkeypatch):
    target = proj / "notes.txt"
    target.write_text("mine\n")
    backup = tmp_path / "n.bak"
    backup.write_text("mine\n")
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [_entry(target, backup, root=tmp_path / "elsewhere")])
    with approvals.approval_scope(str(proj), "chat-1"):
        assert term.approval_for({"command": "rm notes.txt"}) == (True, ASK)


def test_with_no_project_the_folder_is_the_one_the_command_runs_in(tmp_path, monkeypatch):
    """A shallower extra root must not become the folder the check judges."""
    from config import config

    shallow = (tmp_path / "other").resolve()
    deep = (tmp_path / "a" / "b" / "work").resolve()
    for r in (shallow, deep):
        r.mkdir(parents=True)
        _init(r)
    (shallow / "main.py").write_text("x")
    (deep / "main.py").write_text("source")
    backup = tmp_path / "m.bak"
    backup.write_text("x")
    monkeypatch.setattr(config, "file_tool_root", str(deep), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [str(shallow)], raising=False)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [
        {"original_path": str(shallow / "main.py"), "backup_path": str(backup), "thread_id": "chat-1", "project_root": ""}])
    assert ask("rm main.py") == (True, ASK)


# --- H3: the push card --------------------------------------------------------------------------------------

PUSHES = [
    "git push", "git push origin main", "git -C . push origin main", "git -c x=y push", "git -C x -c a=b push --force",
    "git --git-dir=.git push", "git --no-pager push", "git -c alias.p=push p", "git config alias.p push && git p",
    "gh pr create --fill", "gh -R o/r pr create -t x -b y", "gh --repo o/r release create v1",
    "gh api -X POST repos/o/r/issues", "gh api --method PATCH repos/o/r", "gh api -X PUT repos/o/r/x",
    "gh api -X DELETE repos/o/r/x", "gh -R o/r api -X POST repos/o/r/issues", "cd x && git push",
]


@pytest.mark.parametrize("policy", ["ask", "on", "off"])
@pytest.mark.parametrize("cmd", PUSHES)
def test_every_push_form_gets_the_leaves_card_whatever_the_network_policy(proj, monkeypatch, policy, cmd):
    monkeypatch.setattr(term, "network_policy", lambda: policy)
    for extra in ({}, {"network": True}):
        assert ask(cmd, **extra) == (True, approvals.LEAVES_MACHINE_REASON)
    assert scope_for("terminal", {"command": cmd}, approvals.LEAVES_MACHINE_REASON) is None


def test_a_push_on_this_pc_also_gets_it(proj, monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    assert ask("git -C . push") == (True, approvals.LEAVES_MACHINE_REASON)


def test_the_push_card_offers_no_grant(tmp_path, monkeypatch):
    """The card the owner sees: not grantable, so no 'For this chat', and a chat grant on the terminal does not skip it."""
    import threading

    from agent.lean import policy as lean_policy, settings
    from agent.lean.loop import LeanTurn
    from agent.lean.personas import AgentPersona
    from agent.lean.provider import ToolCall
    from agent.lean.toolbox import Toolbox

    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr(lean_policy, "_secret_values", lambda: [])
    monkeypatch.setattr(lean_policy, "audit", lambda *_a, **_k: None)
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    box = Toolbox(toolsets=["none"], session_id="push-card")
    box.native = {t.name: t for t in term.Terminal().tools()}
    turn = LeanTurn(client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
                    session_id="push-card", request_id="r", execution_id="e", emit=lambda _e: None, cancel=threading.Event(),
                    persist_tool_runs=False, interactive=True)
    broker = approvals.get_approval_broker()
    seen = {}
    real_open = broker.open

    def spy(**kw):
        seen.update(kw)
        raise RuntimeError("stop")

    monkeypatch.setattr(broker, "open", spy)
    call = ToolCall("c1", "terminal", '{"command": "git -C . push", "network": true}')
    with pytest.raises(RuntimeError):
        turn._approve(call, "terminal", {"command": "git -C . push", "network": True}, 1)
    assert seen["reason"] == approvals.LEAVES_MACHINE_REASON and seen["grantable"] is False
    monkeypatch.setattr(broker, "open", real_open)


def test_a_move_in_an_earlier_call_means_build_folders_ask_for_the_rest_of_the_chat(proj, monkeypatch):
    from agent.lean import safe_delete

    safe_delete._reshaped.discard("chat-1")
    assert ask("rm -rf dist") == (True, SAFE)
    safe_delete.note_command("chat-1", "mv src dist")
    try:
        assert ask("rm -rf dist") == (True, ASK)
    finally:
        safe_delete._reshaped.discard("chat-1")


def test_the_terminal_records_a_move_when_it_runs(proj, monkeypatch, tmp_path):
    from agent.lean import safe_delete

    safe_delete._reshaped.discard("")
    t = term.Terminal(str(proj))
    monkeypatch.setattr(t, "_launch", lambda *a, **k: term.Launch(True, 0, "ok"))
    t.run({"command": "mv src dist"})
    assert "" in safe_delete._reshaped or "default" in safe_delete._reshaped
    safe_delete._reshaped.clear()
