"""Agent reports stay out of the automatic recall unless the request is about agents' work.

Owner turn 15 Dec 2026 22:59 (11.18.10, Qwen4 at 16K): "fix the black screen bug please" in his game project.
The automatic recall at turn start lets in any memory sharing one content word, and 171 of his 173 memories are
Claude Code / Codex reports carried in by the Companion (agent/companion/knowledge.remember). One said "The
zombie-game bug is found and fixed (PR #397)" about an EchoSpeak harness bug; Echo read it as his game being fixed
and spent steps on `git log` instead of the fix. The reports stay in memory and in memory_search; only the
automatic recall leaves them out of unrelated work.
"""
from __future__ import annotations

import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from agent.companion import knowledge
from agent.companion.digest import analyse
from agent.lean import runtime
from agent.lean.personas import get_persona_store
from agent.lean.provider import Endpoint
from agent.memory import AgentMemory
from agent.state import get_state_store

REPORT = """## Summary
The zombie-game bug is found and fixed (PR #397): crowded file reads are marked and wide re-reads are blocked.

## Verification
- `pytest tests/test_reread.py`: 12 passed, 0 failed.

## Not verified / limits
- Not checked live on the screen.
"""

CODEX_REPORT = """## Summary
The config loader agent fix is done and the enemy pathing test is green (PR #212).

## Verification
- `pytest tests/test_config.py`: 8 passed, 0 failed.
"""


@pytest.fixture
def setup(tmp_path, monkeypatch):
    workspace = tmp_path / "Work"
    (workspace / "echospeak").mkdir(parents=True)
    import agent.projects as projects
    manager = projects.ProjectManager(tmp_path / "projects")
    project = manager.create_project(name="Work", workspace_root=str(workspace), trust_state="trusted")
    monkeypatch.setattr(projects, "get_project_manager", lambda: manager)
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    event = {"id": f"e-{uuid.uuid4().hex[:8]}", "agent": "claude-code", "session_id": "bf20bc50aaaa", "kind": "turn_completed",
             "at": time.time(), "turn_id": "t1", "cwd": str(workspace / "echospeak"), "project": "echospeak", "text": REPORT,
             "transcript_path": "", "subagent": "", "meta": {}}
    stored = knowledge.remember(event, analyse(REPORT), scope_mode="project_only", memory=memory)
    assert stored["stored"] and stored["scope"] == "project", stored
    report_text = memory._records[stored["id"]]["text"]
    assert "zombie-game bug" in report_text and "PR #397" in report_text
    codex = {**event, "id": f"e-{uuid.uuid4().hex[:8]}", "agent": "codex", "session_id": "c0dex123bbbb", "turn_id": "t2",
             "text": CODEX_REPORT}
    stored_codex = knowledge.remember(codex, analyse(CODEX_REPORT), scope_mode="project_only", memory=memory)
    assert stored_codex["stored"] and memory._records[stored_codex["id"]]["text"].startswith("Codex reported on")
    memory.add_memory_item("The game uses WebGL for rendering; the black screen bug is in the render loop.",
                           memory_type="project", project_id=project.id, project_path=str(workspace), scope="project")
    memory.add_memory_item("The user's name is Sam.", memory_type="profile", scope="account", pinned=True)
    session_id = f"qf-recall-{uuid.uuid4().hex[:8]}"
    get_state_store().update_thread_state(session_id, active_project_id=project.id)
    monkeypatch.setattr(runtime.LeanSession, "_endpoint_for", lambda *a, **k: Endpoint(
        provider="ollama", model="qwen4", base_url="http://127.0.0.1:1", api_key="", local=True))
    return SimpleNamespace(memory=memory, session_id=session_id, report=report_text)


def _note(setup, message: str) -> str:
    session = runtime.LeanSession(agent=SimpleNamespace(memory=setup.memory), session_id=setup.session_id,
                                  request_id=f"r-{uuid.uuid4().hex[:6]}", emit=lambda _: None,
                                  cancel=threading.Event(), source="web")
    return session._build_turn(get_persona_store().get("echo"), message, history=[], depth=0).request_note


def test_an_agent_report_is_not_recalled_into_unrelated_work(setup):
    note = _note(setup, "fix the black screen bug please")
    assert "zombie-game bug" not in note and "PR #397" not in note and "Claude Code reported on" not in note
    assert "Codex reported on" not in note
    assert "uses WebGL" in note          # the project's own facts still come back
    assert "Sam" in note                 # and so does his profile


def test_a_question_about_agents_work_still_recalls_the_report(setup):
    note = _note(setup, "what did Claude Code report about PR 397 and the zombie bug?")
    assert "zombie-game bug" in note and "Claude Code reported on" in note


def test_memory_search_still_finds_the_report(setup):
    session = runtime.LeanSession(agent=SimpleNamespace(memory=setup.memory), session_id=setup.session_id,
                                  request_id="r-search", emit=lambda _: None, cancel=threading.Event(), source="web")
    rows = session._recall("black screen bug fix", limit=10)  # memory_search's own path (no content filter)
    assert any("zombie-game bug" in str(r.get("content")) for r in rows)


# Requests in his game project that mention an agent, a report or Codex in passing: reports stay out.
UNRELATED = ["fix the black screen bug please", "the screen goes black after I press start", "fix the enemy agent AI",
             "report screen glitch", "write a report on sales", "the agent in my game dies",
             "use codex style formatting", "the pr is too long, shorten the pull request description",
             "the codex agent keeps reporting the bug", "the pr status bar is wrong",
             "the last report card in the shop is blank", "the latest report of the boss fight is glitchy",
             "the PR window is closed in my game menu", "my enemy agent report screen freezes",
             # Questions that don't name the source: they reach the reports through memory_search, not auto-recall.
             "show me the last report", "the latest report", "is the PR merged?", "what did the prs do"]
# Explicit questions about agents' work: reports come back.
ABOUT_AGENTS = ["what did codex do", "what did Claude Code report", "what did Claude Code report about PR 397?",
                "PR #397", "what have my agents been working on", "what have my agents been doing today?",
                "did codex finish the config loader?", "show me the reports from Claude Code",
                "pull request #212", "pull request 212", "the latest report from codex", "what did my agents change",
                "has the EchoSpeak session finished"]


@pytest.mark.parametrize("request_text", UNRELATED)
def test_requests_that_only_mention_agents_or_reports_keep_reports_out(request_text):
    assert knowledge.about_agents_work(request_text) is False
    keep = knowledge.recall_filter(request_text)
    assert keep is not None and not keep("Codex reported on 2026-12-15 19:36 (session c0dex123): PR #212.")
    assert keep("The game uses WebGL for rendering.")


@pytest.mark.parametrize("request_text", ABOUT_AGENTS)
def test_questions_about_agents_work_admit_reports(request_text):
    assert knowledge.about_agents_work(request_text) is True
    assert knowledge.recall_filter(request_text) is None


@pytest.mark.parametrize("request_text", ["fix the enemy agent AI", "the agent in my game dies",
                                          "use codex style formatting", "report screen glitch"])
def test_neither_report_reaches_the_prompt_for_game_requests(setup, request_text):
    note = _note(setup, request_text)
    assert "reported on" not in note and "PR #212" not in note and "PR #397" not in note


def test_what_did_codex_do_recalls_the_codex_report(setup):
    note = _note(setup, "what did codex do")
    assert "Codex reported on" in note and "config loader" in note


def test_a_request_pointing_back_keeps_reports_in_recall():
    assert knowledge.recall_filter("remember what we worked on yesterday?", points_back=True) is None


def test_is_report_matches_only_the_prefix_memory_text_writes():
    event = {"id": "e1", "agent": "codex", "session_id": "abcdef1234", "at": time.time(), "project": "echospeak", "meta": {}}
    assert knowledge.is_report(knowledge.memory_text(event, analyse(REPORT)))
    assert knowledge.is_report(knowledge.memory_text({**event, "agent": "auto-test-fix", "project": ""}, analyse(REPORT)))
    assert not knowledge.is_report("The user's name is Sam.")
    assert not knowledge.is_report("My boss reported on Monday that the build is broken.")
