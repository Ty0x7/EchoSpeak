"""Evaluation and test backends never read the owner's real Claude Code or Codex session logs.

Run S13-225-r1 (14 December 2026) ran in the campaign's sealed lab, and its agent_sessions tool still listed and
read one of the owner's live Claude Code sessions and summarised it into the run record: the readers rooted
their paths at the real home folder, and scripts/harness_eval.py moved ECHOSPEAK_HOME and FILE_TOOL_ROOT but
nothing that told them where session logs live. Every HOME below is a tmp folder holding a made-up session.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.companion import history
from agent.lean import session_logs

CLAUDE_ID = "5e551011-fake-0000-0000-claudesession"
CODEX_ID = "rollout-2026-12-14T00-00-00-fakecodexsession"


def _stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def _fake_home(base: Path) -> tuple[Path, Path]:
    """A home folder with one recent Claude Code session and one Codex session for project/, both made up."""
    home, project = base / "owner-home", base / "project"
    project.mkdir(parents=True)
    now = time.time()
    claude = home / ".claude" / "projects" / "-tmp-project"
    claude.mkdir(parents=True)
    (claude / f"{CLAUDE_ID}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in [
        {"type": "user", "sessionId": CLAUDE_ID, "cwd": str(project), "uuid": "u1", "timestamp": _stamp(now - 60),
         "message": {"role": "user", "content": "private owner request"}},
        {"type": "assistant", "sessionId": CLAUDE_ID, "cwd": str(project), "uuid": "a1", "timestamp": _stamp(now - 50),
         "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "private reply"}]}},
    ]), encoding="utf-8")
    codex = home / ".codex" / "sessions" / datetime.fromtimestamp(now).strftime("%Y/%m/%d")
    codex.mkdir(parents=True)
    (codex / f"{CODEX_ID}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in [
        {"timestamp": _stamp(now - 90), "type": "session_meta", "payload": {"id": "codex-1", "cwd": str(project)}},
        {"timestamp": _stamp(now - 80), "type": "event_msg", "payload": {"type": "user_message", "message": "private codex request"}},
        {"timestamp": _stamp(now - 70), "payload": {"type": "message", "role": "user",
                                                    "content": [{"type": "input_text", "text": "private codex request"}]}},
        {"timestamp": _stamp(now - 60), "type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t1",
                                                                          "last_agent_message": "private codex reply"}},
    ]), encoding="utf-8")
    return home, project


@pytest.fixture
def owner_home(tmp_path, monkeypatch):
    home, project = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("ECHOSPEAK_SESSION_LOGS_HOME", raising=False)
    return home, project


def _normal_mode(monkeypatch):
    """The owner's own desktop backend: no test flag, no override."""
    monkeypatch.delenv("ECHOSPEAK_TESTING", raising=False)
    monkeypatch.delenv("ECHOSPEAK_SESSION_LOGS_HOME", raising=False)


def _assert_nothing_listed():
    listing = session_logs.run({"action": "list"})
    assert CLAUDE_ID not in listing and CODEX_ID not in listing
    assert listing.startswith("No Claude Code or Codex session logs")
    assert session_logs.run({"action": "read", "id": "latest"}).startswith("Error: no session log matches")


# ── agent_sessions ────────────────────────────────────────────────────────────────────────────────

def test_a_testing_backend_does_not_list_sessions_in_the_real_home(owner_home, monkeypatch):
    monkeypatch.setenv("ECHOSPEAK_TESTING", "1")
    _assert_nothing_listed()


def test_a_testing_backend_ignores_codex_home_too(owner_home, monkeypatch):
    home, _ = owner_home
    monkeypatch.setenv("ECHOSPEAK_TESTING", "1")
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    _assert_nothing_listed()


def test_an_eval_backend_does_not_list_sessions_in_the_real_home(owner_home, tmp_path, monkeypatch):
    """What scripts/harness_eval.py gives its backend: the override, pointing at an empty folder of the run."""
    monkeypatch.delenv("ECHOSPEAK_TESTING", raising=False)
    empty = tmp_path / "run" / "session-logs-home"
    empty.mkdir(parents=True)
    monkeypatch.setenv("ECHOSPEAK_SESSION_LOGS_HOME", str(empty))
    _assert_nothing_listed()


def test_the_owners_own_backend_still_lists_his_sessions(owner_home, monkeypatch):
    _normal_mode(monkeypatch)
    listing = session_logs.run({"action": "list"})
    assert f"Claude Code · id {CLAUDE_ID}" in listing and f"Codex · id {CODEX_ID}" in listing
    assert "private owner request" in session_logs.run({"action": "read", "id": CLAUDE_ID})


def test_harness_eval_gives_its_backend_an_empty_session_logs_home(owner_home, tmp_path, monkeypatch):
    """The eval backend's environment, as scripts/harness_eval.py builds it (the backend is never started)."""
    from scripts import harness_eval

    class Started(Exception):
        pass

    launched: list[dict] = []

    def popen(args, **kwargs):
        if "app.py" in args:
            launched.append(kwargs["env"])
            raise Started
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda *a, **k: 0, kill=lambda: None)

    monkeypatch.setenv("HEVAL_SANDBOX_PYTEST", "0")
    monkeypatch.setattr(harness_eval.sys, "platform", "linux")
    monkeypatch.setattr(harness_eval.subprocess, "Popen", popen)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    stack = harness_eval.Stack(run_dir, "model", "http://127.0.0.1:9", {"ECHOSPEAK_SESSION_LOGS_HOME": str(owner_home[0])})
    with pytest.raises(Started):
        stack.__enter__()
    env = launched[0]
    root = Path(env.get("ECHOSPEAK_SESSION_LOGS_HOME", ""))
    # Pinned after --env, inside the run, and empty: never the owner's home however the eval was invoked.
    assert root.is_dir() and run_dir in root.parents and not any(root.iterdir())
    _normal_mode(monkeypatch)
    monkeypatch.setenv("ECHOSPEAK_SESSION_LOGS_HOME", str(root))
    _assert_nothing_listed()


# ── Companion history ─────────────────────────────────────────────────────────────────────────────

def _refresh(project: Path, monkeypatch) -> list[dict]:
    scope = {"enabled": True, "capture_prompts": True, "roots": [str(project)],
             "agents": {"claude-code": True, "codex": True}}
    monkeypatch.setattr(history.install, "read_scope", lambda: scope)
    monkeypatch.setattr(history.config, "companion_recover_history", True, raising=False)
    monkeypatch.setattr(history.knowledge, "_project_for", lambda cwd: ("p1", cwd))
    monkeypatch.setattr(history, "_seen", {})
    added: list[dict] = []
    history.refresh(SimpleNamespace(add=lambda event: added.append(event) or 1), force=True)
    return added


def test_companion_history_in_a_testing_backend_reads_no_real_session(owner_home, monkeypatch):
    home, project = owner_home
    monkeypatch.setenv("ECHOSPEAK_TESTING", "1")
    assert _refresh(project, monkeypatch) == []
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    assert _refresh(project, monkeypatch) == []


def test_companion_history_in_an_eval_backend_reads_no_real_session(owner_home, tmp_path, monkeypatch):
    _, project = owner_home
    monkeypatch.delenv("ECHOSPEAK_TESTING", raising=False)
    empty = tmp_path / "run" / "session-logs-home"
    empty.mkdir(parents=True)
    monkeypatch.setenv("ECHOSPEAK_SESSION_LOGS_HOME", str(empty))
    assert _refresh(project, monkeypatch) == []


def test_companion_history_on_the_owners_backend_still_reads_his_sessions(owner_home, monkeypatch):
    _, project = owner_home
    _normal_mode(monkeypatch)
    added = _refresh(project, monkeypatch)
    agents = {event["agent"] for event in added}
    assert {"claude-code", "codex"} <= agents, agents
