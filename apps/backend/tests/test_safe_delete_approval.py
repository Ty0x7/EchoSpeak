"""Deletes in the sandbox: build output and undoable files run in autonomous mode; everything else still asks.
git push and gh writes have their own card. A source delete must never slip through as build output."""

from __future__ import annotations

import os
import subprocess

import pytest

from agent.lean import approvals, terminal as term
from agent.lean.approvals import scope_for, tool_needs_approval

SAFE = term.SAFE_DELETE_REASON
SOURCE_ASK = "this can delete or overwrite files in your project"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    from config import config

    root = (tmp_path / "proj").resolve()
    for d in ("dist", "src", "node_modules/pkg", "build", ".cache", "src/dist"):
        (root / d).mkdir(parents=True)
    (root / "src/app.py").write_text("print(1)\n")
    (root / "dist/out.js").write_text("x\n")
    (root / "node_modules/pkg/index.js").write_text("x\n")
    (root / ".gitignore").write_text("dist/\nbuild/\nnode_modules/\n.cache/\ncoverage/\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "notes.txt").write_text("mine\n")
    (tmp_path / "outside").mkdir()
    monkeypatch.setattr(config, "file_tool_root", str(root), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr("agent.checkpoints.CHECKPOINTS_DIR", tmp_path / "ck", raising=False)
    monkeypatch.setattr("agent.checkpoints._load_index", lambda: [], raising=False)
    return root


def ask(cmd, thread="chat-1", **extra):
    with approvals.approval_scope("", thread):
        return term.approval_for({"command": cmd, **extra}, "")


@pytest.mark.parametrize("cmd", [
    "rm -rf dist", "rm -rf dist build", "rm -r node_modules", "rm -rf ./dist/", "rm -rf node_modules/pkg",
    "rm -f -- dist", "rm -rf .cache",
])
def test_build_output_runs_without_a_card_in_autonomous_mode(proj, cmd):
    needs, reason = ask(cmd)
    assert (needs, reason) == (True, SAFE)  # classified as the cleanup class ...
    scope = scope_for("terminal", {"command": cmd}, reason)
    assert scope is not None and scope.autonomous  # ... which autonomous mode approves by itself


def test_other_modes_still_ask_for_build_output(proj):
    needs, reason = ask("rm -rf dist")
    assert needs  # smart mode shows the card; only autonomous skips it


@pytest.mark.parametrize("cmd", [
    "rm -rf dist ../src",
    "rm -rf dist/../src",
    "rm -rf src",
    "rm -rf src/app.py",
    "rm notes.txt",
    "rm -rf .",
    "rm -rf *",
    "rm -rf dist/*",
    "rm -rf $VAR",
    "rm -rf ${VAR}/dist",
    "rm -rf `echo src`",
    "rm -rf $(echo src)",
    "find . -delete",
    "find dist -delete",
    "git clean -fdx",
    "rm -rf /tmp/dist",
    "rm -rf ../dist",
    "rm -rf dist | cat",
    "rm -rf dist; rm -rf src",
    "rm -rf dist && rm src/app.py",
    "cd src && rm -rf dist",
    "xargs rm -rf dist",
    "rm -rf dist &",
    "rm -rf dist\nrm -rf src",
    "rm -rf ~/dist",
    "rm --no-preserve-root -rf dist",
    "rm -rf -I dist",
    "FOO=1 rm -rf dist",
    "rm -rf 'dist' src",
    "rm -rf dist/{a,b}",
])
def test_a_source_delete_cannot_slip_through(proj, cmd):
    needs, reason = ask(cmd)
    assert needs and reason == SOURCE_ASK
    assert scope_for("terminal", {"command": cmd}, reason) is None  # never approved by autonomy


def test_a_link_named_dist_pointing_at_source_asks(proj):
    import shutil
    shutil.rmtree(proj / "dist")
    os.symlink(proj / "src", proj / "dist")
    for cmd in ("rm -rf dist", "rm -rf dist/", "rm -rf dist/app.py"):
        assert ask(cmd) == (True, SOURCE_ASK)


def test_a_link_inside_the_path_asks(proj, tmp_path):
    os.symlink(tmp_path / "outside", proj / "build" / "out")
    assert ask("rm -rf build/out") == (True, SOURCE_ASK)


def test_a_working_folder_outside_the_project_asks(proj, tmp_path):
    assert ask("rm -rf dist", cwd=str(tmp_path / "outside")) == (True, SOURCE_ASK)


def test_a_subfolder_working_dir_inside_the_project_is_judged_there(proj):
    (proj / "src" / "dist").mkdir(exist_ok=True)
    (proj / "src" / "dist" / "o.js").write_text("x")
    assert ask("rm -rf dist", cwd="src") == (True, SAFE)
    assert ask("rm -rf app.py", cwd="src") == (True, SOURCE_ASK)


def test_no_project_means_ask(monkeypatch, tmp_path):
    from config import config

    monkeypatch.setattr(config, "file_tool_root", "", raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    assert term.approval_for({"command": "rm -rf dist"}, "") == (True, SOURCE_ASK)


def test_a_file_undo_holds_an_identical_copy_of_may_be_deleted(proj, tmp_path, monkeypatch):
    backup = tmp_path / "copy.bak"
    backup.write_text("mine\n")
    target = proj / "notes.txt"
    monkeypatch.setattr("agent.checkpoints._load_index",
                        lambda: [{"original_path": str(target), "backup_path": str(backup), "thread_id": "chat-1", "project_root": str(proj)}])
    assert ask("rm notes.txt") == (True, SAFE)
    target.write_text("changed since the backup\n")
    assert ask("rm notes.txt") == (True, SOURCE_ASK)  # the backup no longer matches: losing the edit


def test_a_source_file_with_no_backup_asks(proj):
    assert ask("rm src/app.py") == (True, SOURCE_ASK)


@pytest.mark.parametrize("cmd", ["git push", "git push origin main", "gh pr create --fill", "gh release create v1",
                                 "gh api -X DELETE repos/x/y", "gh issue comment 1 -b hi"])
def test_push_and_gh_writes_get_their_own_card(proj, cmd):
    needs, reason = ask(cmd)
    assert needs and reason == term.LEAVES_MACHINE_REASON
    assert "off your machine" in reason and "delete" not in reason
    assert scope_for("terminal", {"command": cmd}, reason) is None  # never granted ahead


@pytest.mark.parametrize("cmd", ["gh pr view 1", "gh pr list", "git status", "git log"])
def test_gh_reads_and_plain_git_do_not_ask(proj, cmd):
    assert ask(cmd) == (False, "")


def test_push_after_a_delete_does_not_hide_inside_the_cleanup_class(proj):
    assert ask("rm -rf dist && git push") == (True, term.LEAVES_MACHINE_REASON)


def test_where_host_is_unchanged(proj):
    assert ask("rm -rf dist", where="host") == (True, "this runs directly on your PC, outside the sandbox")


def test_project_root_is_passed_through_tool_needs_approval(proj):
    with approvals.approval_scope(str(proj), "chat-1"):
        assert tool_needs_approval(None, "terminal", {"command": "rm -rf dist"}) == (True, SAFE)
