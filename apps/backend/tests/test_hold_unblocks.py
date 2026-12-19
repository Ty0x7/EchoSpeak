"""A stale hold stops costing the owner a whole session (19 December 2026).

A host command that ended with its outcome unknown held the project for every later request. That's the safety rule
(test_blocking_self_clear.py) and it stays. What changes:

1. Bookkeeping (task_list, set_objective, ask_user) is never held: it touches nothing in the project.
2. The refusal names the command and whether it came from this chat or another one, and gives steps that exist
   (the desktop panel with "All conversations" for another chat's work, and the API route without the desktop app).
3. A hold refusal is the ledger's, not the agent's: it doesn't count against renewing the work budget.
4. A second hold refusal in one request stops the run and says what holds the project, instead of reading on until
   "work budget exhausted" hides the cause.
"""
from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from agent.coordination import HOLD_MARK, launch_scope, note_launch
from agent.lean.loop import HOLD_STOP, LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from agent.state import StateStore

COMMAND = "ls -la ~/.ollama/models"


def _held(tmp_path, session="chat-a"):
    """A host command whose call was cancelled: nothing proves how it ended, so the project stays held."""
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="Add the model", agent_id="echo", project_id="proj", session_id=session,
                        tools=["terminal"])
    ctx = ledger.claim(row["id"], session_id=session)
    action = ledger.action_intent(ctx, "call", "terminal", {"command": COMMAND}, read_only=False)
    launched: list[dict[str, Any]] = []
    with launch_scope(launched):
        note_launch(999999, where="host", command=COMMAND, log="", err="", network=False)
    ledger.action_result(action, ok=False, outcome="interrupted", launched=launched)
    ledger.finish(ctx, status="failed")
    return ledger, row["id"]


def _next(ledger, tool, session="chat-a"):
    row = ledger.create(objective="Next", agent_id="echo", project_id="proj", session_id=session,
                        tools=[tool, "terminal"])
    ctx = ledger.claim(row["id"], session_id=session)
    return ledger.action_intent(ctx, "next", tool, {"path": "a.txt"}, read_only=False)


def test_the_refusal_names_the_command_the_chat_and_real_steps(tmp_path):
    ledger, held_id = _held(tmp_path)
    with pytest.raises(PermissionError) as same:
        _next(ledger, "file_write")
    text = str(same.value)
    assert HOLD_MARK in text and "outcome is unknown" in text
    assert json.dumps(COMMAND) in text and "from this chat" in text
    assert "Resume after reconciliation" in text and "All conversations" not in text
    assert f"/lean/work/{held_id}" in text and '"ready"' in text

    with pytest.raises(PermissionError) as other:
        _next(ledger, "file_write", session="chat-b")
    assert "from another chat" in str(other.value) and "All conversations" in str(other.value)


def test_the_safety_rule_still_holds_writes(tmp_path):
    ledger, _ = _held(tmp_path)
    for tool in ("file_write", "terminal"):
        with pytest.raises(PermissionError, match="is held"):
            _next(ledger, tool)


@pytest.mark.parametrize("tool", ["task_list", "set_objective", "ask_user", "create_artifact", "update_artifact"])
def test_bookkeeping_is_never_held(tmp_path, tool):
    ledger, _ = _held(tmp_path)
    assert _next(ledger, tool)


class _Model:
    def __init__(self, turns: list[ModelTurn]) -> None:
        self.turns = list(turns)
        self.calls: list[list[dict[str, Any]]] = []
        self.reasoning_effort = "medium"

    def stream_turn(self, messages, **kwargs):
        self.calls.append([dict(m) for m in messages])
        turn = self.turns.pop(0)
        if kwargs.get("on_content") and turn.content:
            kwargs["on_content"](turn.content)
        return turn


def _held_turn(tmp_path, model):
    ledger, _ = _held(tmp_path)
    performed: list[int] = []
    box = Toolbox(toolsets=["none"], session_id="t")
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    box.native = {"work": NativeTool(name="work", description="change the project", parameters=schema,
                                     func=lambda args: performed.append(args["n"]) or f"done {args['n']}")}
    events: list[dict[str, Any]] = []
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="t", request_id="r", execution_id="e", emit=events.append,
                    cancel=threading.Event(), persist_tool_runs=False, goal="Fix the bug")
    turn.max_steps_override = 30
    turn.auto_continue = True
    turn.interactive = True
    row = ledger.create(objective="Fix the bug", agent_id="echo", project_id="proj", session_id="chat-b",
                        tools=["work"], renewable_budget=True)
    turn.work_context = ledger.claim(row["id"], session_id="chat-b")
    return turn, performed


def _work(n: int) -> ModelTurn:
    return ModelTurn(tool_calls=[ToolCall(f"c{n}", "work", json.dumps({"n": n}))])


def test_a_held_run_stops_and_says_why_instead_of_spending_its_budget(tmp_path):
    model = _Model([_work(i) for i in range(8)] + [ModelTurn(content="unreachable")])
    turn, performed = _held_turn(tmp_path, model)
    result = turn.run("Fix the bug")
    assert performed == []
    assert result.stop_reason == "held"
    assert len(model.calls) == HOLD_STOP          # it stopped at the second hold instead of probing on
    assert "held by an earlier action" in result.text and "Resume after reconciliation" in result.text
    assert "budget" not in (result.error or "")


def test_hold_refusals_do_not_count_against_renewing_the_budget(tmp_path):
    model = _Model([_work(0), _work(1), ModelTurn(content="unreachable")])
    turn, _ = _held_turn(tmp_path, model)
    turn.run("Fix the bug")
    assert turn._outcomes == []                    # neither refusal is scored as the agent failing
