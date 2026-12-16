"""Companion reports are stored as their own kind and stay out of automatic recall by that field (owner, 16 Dec 2026).

171 of the owner's 173 memories were Claude Code / Codex Stop-hook reports saved by knowledge.remember as plain
``project`` memories. #403 keeps them out of the turn-start recall by reading the text. These tests switch that text
layer off: the report must still stay out of a game request because of its saved kind, and still come back for
"what did Codex do" and for memory_search.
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

CODEX_REPORT = """## Summary
The black screen fix for the render loop is merged (PR #212); the enemy pathing test is green.

## Verification
- `pytest tests/test_render.py`: 8 passed, 0 failed.
"""


@pytest.fixture
def setup(tmp_path, monkeypatch):
    workspace = tmp_path / "Work"
    (workspace / "game").mkdir(parents=True)
    import agent.projects as projects
    manager = projects.ProjectManager(tmp_path / "projects")
    project = manager.create_project(name="Work", workspace_root=str(workspace), trust_state="trusted")
    monkeypatch.setattr(projects, "get_project_manager", lambda: manager)
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    event = {"id": f"e-{uuid.uuid4().hex[:8]}", "agent": "codex", "session_id": "c0dex123bbbb", "kind": "turn_completed",
             "at": time.time(), "turn_id": "t1", "cwd": str(workspace / "game"), "project": "game", "text": CODEX_REPORT,
             "transcript_path": "", "subagent": "", "meta": {}}
    stored = knowledge.remember(event, analyse(CODEX_REPORT), scope_mode="project_only", memory=memory)
    assert stored["stored"], stored
    memory.add_memory_item("The game renders with WebGL; the black screen bug is in the render loop.",
                           memory_type="project", project_id=project.id, project_path=str(workspace), scope="project")
    session_id = f"kind-{uuid.uuid4().hex[:8]}"
    get_state_store().update_thread_state(session_id, active_project_id=project.id)
    monkeypatch.setattr(runtime.LeanSession, "_endpoint_for", lambda *a, **k: Endpoint(
        provider="ollama", model="qwen4", base_url="http://127.0.0.1:1", api_key="", local=True))
    # #403's text layer off: only the saved kind can keep the report out.
    monkeypatch.setattr(knowledge, "is_report", lambda text: False)
    return SimpleNamespace(memory=memory, session_id=session_id, record=memory._records[stored["id"]], project=project)


def _session(setup):
    return runtime.LeanSession(agent=SimpleNamespace(memory=setup.memory), session_id=setup.session_id,
                               request_id=f"r-{uuid.uuid4().hex[:6]}", emit=lambda _: None,
                               cancel=threading.Event(), source="web")


def _note(setup, message: str) -> str:
    return _session(setup)._build_turn(get_persona_store().get("echo"), message, history=[], depth=0).request_note


def test_remember_saves_the_report_as_the_agent_report_kind(setup):
    assert setup.record["kind"] == "agent_report"
    assert setup.record["metadata"]["kind"] == "agent_report" and setup.record["metadata"]["source"] == "echo-companion"


def test_a_game_request_does_not_recall_the_report_by_its_kind(setup):
    note = _note(setup, "fix the black screen bug in the render loop please")
    assert "Codex reported on" not in note and "PR #212" not in note
    assert "renders with WebGL" in note   # his own project fact still comes back


def test_what_did_codex_do_recalls_the_report(setup):
    note = _note(setup, "what did Codex do")
    assert "Codex reported on" in note and "PR #212" in note


def test_memory_search_still_finds_the_report(setup):
    rows = _session(setup)._recall("black screen render loop", limit=10)  # memory_search's path
    assert any("Codex reported on" in str(r.get("content")) for r in rows)


def test_the_projection_leaves_reports_out_unless_asked(setup):
    kw = dict(session_id=setup.session_id, project_id=setup.project.id)
    default = setup.memory.runtime_memory_projection("black screen render loop", **kw)
    asked = setup.memory.runtime_memory_projection("black screen render loop", include_agent_reports=True, **kw)
    assert not any("Codex reported on" in r["content"] for r in default)
    assert any("Codex reported on" in r["content"] for r in asked)
