"""When an action's outcome is unknown, later changes wait. The owner is told at once, and can settle it in plain words."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from agent import coordination
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from agent.state import StateStore
from tests.test_hold_unblocks import _held, _Model, _next

TIMED_OUT = "[timed out after 5s · this PC]\n(no output)"
PANEL = Path(__file__).resolve().parents[2] / "web" / "src" / "widgets" / "WorkPanel.tsx"
BUTTON = "Save and continue"


def _run(tmp_path, results, *, project="proj", tool="work", args=None):
    ledger = StateStore(tmp_path).coordination
    said = list(results)
    box = Toolbox(toolsets=["none"], session_id="t")
    box.native = {tool: NativeTool(name=tool, description="change the project", parameters={"type": "object"},
                                   func=lambda a: said.pop(0))}
    calls = [ModelTurn(tool_calls=[ToolCall(f"c{n}", tool, json.dumps({"n": n, **(args or {})}))]) for n in range(len(results))]
    events: list[dict[str, Any]] = []
    turn = LeanTurn(client=_Model([*calls, *[ModelTurn(content="It ended.")] * 4]), persona=AgentPersona(id="echo", name="Echo"),
                    system_prompt="s", history=[], toolbox=box, session_id="t", request_id="r", execution_id="e",
                    emit=events.append, cancel=threading.Event(), persist_tool_runs=False, goal="Fix the bug")
    turn.interactive = True
    row = ledger.create(objective="Fix the bug", agent_id="echo", project_id=project, session_id="t", tools=[tool], open_budget=True)
    turn.work_context = ledger.claim(row["id"], session_id="t")
    turn.run("Fix the bug")
    notes = [e["note"] for e in events if e.get("type") == "answer_note" and e.get("check") == "hold"]
    return ledger, row["id"], notes, turn


@pytest.mark.parametrize("project, where", [("proj", "in this project"), ("", "in this chat")])
def test_the_owner_is_told_when_changes_start_to_wait(tmp_path, project, where):
    _, _, notes, turn = _run(tmp_path, [TIMED_OUT, "never runs"], project=project)
    assert len(notes) == 1                        # once, when it starts; a later refusal has its own words
    note = notes[0]
    assert "can't tell whether this worked" in note and f"changes {where} wait" in note
    assert "Activity › Agent work" in note and "/settle" in note and "\n" not in note
    assert "reconcil" not in note.lower() and "lean/work" not in note
    assert [row["text"] for row in turn.timeline if row.get("kind") == "note"].count(note) == 1   # still there after a reload


@pytest.mark.parametrize("result", ["done", "Error: no such file"])
def test_nothing_is_said_when_nothing_waits(tmp_path, result):
    assert _run(tmp_path, [result])[2] == []


def test_nothing_is_said_when_echo_can_check_it_itself(tmp_path, monkeypatch):
    """A command that ran offline in the sandbox and is gone: the ledger releases it on the next change, as before."""
    monkeypatch.setattr(coordination, "self_check_unknown", lambda action: "Echo checked: it has exited")
    assert _run(tmp_path, [TIMED_OUT])[2] == []


def test_what_is_unclear_never_holds_a_saved_key(tmp_path, monkeypatch):
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="x", agent_id="echo", project_id="proj", session_id="t", tools=["terminal"])
    action = ledger.action_intent(ledger.claim(row["id"], session_id="t"), "c", "terminal", {}, read_only=False)
    key = "not-a-real-key-0001"
    monkeypatch.setattr("agent.lean.policy._secret_values", lambda: [key])
    held = ledger.action_result(action, ok=False, outcome="failed", label=f"Running `deploy {key}`")
    assert "deploy" in held and key not in held and key not in json.dumps(ledger.view("actions"))


def test_the_refusal_gives_plain_steps_for_both_clients(tmp_path):
    ledger, _ = _held(tmp_path)
    with pytest.raises(PermissionError) as refused:
        _next(ledger, "file_write")
    text = str(refused.value)
    assert BUTTON in text and "/settle" in text
    assert "reconcil" not in text.lower() and "POST" not in text


def test_the_app_shows_the_button_the_messages_name():
    source = PANEL.read_text(encoding="utf-8")
    assert f'"{BUTTON}"' in source and "after reconciliation" not in source


def test_the_route_says_what_is_unclear_and_settles_it(tmp_path, monkeypatch):
    from api.routes import lean

    ledger, work, _, turn = _run(tmp_path, [TIMED_OUT])
    ledger.finish(turn.work_context, status="completed")   # as the runtime does when the reply is written
    monkeypatch.setattr("agent.coordination_service.coordinator", lambda: ledger)
    row = next(w for w in lean.native_work("t")["works"] if w["id"] == work)
    assert row["status"] == "unknown" and row["unclear"]
    with pytest.raises(PermissionError):
        _next(ledger, "file_write")
    lean.native_work_decision(work, lean.WorkDecision(action="ready", revision=row["revision"], session_id="t",
                                                      reconciliation="The owner checked: it worked."))
    assert _next(ledger, "file_write")
    assert all("unclear" not in w for w in lean.native_work("t")["works"])
