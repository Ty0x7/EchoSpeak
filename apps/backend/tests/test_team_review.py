"""The team's reviewer (agent/lean/team_review.py): after research workers ran, one tool-less call checks the lead's
answer against their findings and reports a note under it. It can't act, never rewrites, and a failure is not a pass.
"""
from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from agent.lean import team_review
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

FINDINGS = ("Worker 1 (supplier A): unit price 4.20 EUR, delivery 3 weeks. Source: quotes/a.md\n"
            "Worker 2 (supplier B): unit price 3.95 EUR, delivery 6 weeks; the quote expires 31 January. Source: quotes/b.md")
ANSWER = "Supplier B is cheapest at 3.95 EUR, and it delivers in 2 weeks."
ISSUES = json.dumps({"verdict": "issues", "unsupported": ["it delivers in 2 weeks"],
                     "missed": ["supplier B's quote expires 31 January"], "summary": "Delivery time is wrong."})


# ── parsing and wording ─────────────────────────────────────────────────
def test_a_report_is_read_from_json_even_when_wrapped():
    for text in (ISSUES, f"```json\n{ISSUES}\n```", f"Here is my review:\n{ISSUES}\nThanks."):
        report = team_review.parse(text)
        assert report == {"verdict": "issues", "unsupported": ["it delivers in 2 weeks"],
                          "missed": ["supplier B's quote expires 31 January"], "summary": "Delivery time is wrong."}


def test_no_report_means_no_note():
    for text in ("", "Looks fine to me.", '{"verdict": "great"}', "[1, 2]", '{"verdict": '):
        assert team_review.parse(text) is None, text


def test_a_supported_verdict_that_lists_problems_is_read_by_its_list():
    text = json.dumps({"verdict": "supported", "unsupported": ["x"], "missed": [], "summary": ""})
    assert team_review.parse(text)["verdict"] == "issues"


def test_lists_are_capped():
    text = json.dumps({"verdict": "issues", "unsupported": [f"claim {i} " + "y" * 400 for i in range(20)], "missed": []})
    report = team_review.parse(text)
    assert len(report["unsupported"]) == team_review.ITEMS
    assert all(len(item) <= team_review.ITEM_LIMIT for item in report["unsupported"])


def test_the_note_says_who_checked_what_and_never_verified():
    issues = team_review.note(team_review.parse(ISSUES))
    assert issues == ("Reviewer (a second pass by the same model, which checked the answer against the workers' "
                      "findings): not in the findings: “it delivers in 2 weeks”. left out: supplier B's quote expires "
                      "31 January.")
    clean = team_review.note({"verdict": "supported", "unsupported": [], "missed": [], "summary": ""})
    assert clean.endswith("found nothing in the answer that the findings don't support.")
    for text in (issues, clean):
        assert "verified" not in text.lower() and "correct" not in text.lower()


def test_the_reviewer_sees_request_findings_and_answer_as_data():
    messages = team_review.prompt("Which supplier?", FINDINGS, ANSWER)
    assert messages[0]["role"] == "system" and "can't use tools" in messages[0]["content"]
    body = messages[1]["content"]
    assert "<findings>\n" + FINDINGS in body and "<answer>\n" + ANSWER in body and "<request>\nWhich supplier?" in body
    long = team_review.prompt("q", "f" * 50_000, "a")[1]["content"]
    assert "[cut for the reviewer]" in long and len(long) < 30_000


# ── in the loop ─────────────────────────────────────────────────────────
class Model:
    """Plays back turns; records each call's tools and whether thinking was on."""

    def __init__(self, turns: list[Any]) -> None:
        self.turns = list(turns)
        self.calls: list[dict[str, Any]] = []
        self.reasoning_effort = "medium"

    def stream_turn(self, messages, **kwargs):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": kwargs.get("tools"),
                           "thinking": self.reasoning_effort != "none", "max_tokens": kwargs.get("max_tokens")})
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        if kwargs.get("on_content") and turn.content:
            kwargs["on_content"](turn.content)
        return turn


def _run(turns: list[Any], workers_output: str = FINDINGS) -> tuple[Model, LeanTurn, list[dict[str, Any]]]:
    model = Model(turns)
    events: list[dict[str, Any]] = []
    box = Toolbox(toolsets=["none"], session_id="t")
    schema = {"type": "object", "properties": {"tasks": {"type": "array"}}}
    box.native = {"spawn_workers": NativeTool(name="spawn_workers", description="research workers", parameters=schema,
                                              func=lambda args: workers_output)}
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="t", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False, goal="Which supplier should I pick?")
    turn.run("Which supplier should I pick?")
    return model, turn, events


def _workers() -> ModelTurn:
    return ModelTurn(tool_calls=[ToolCall("w1", "spawn_workers", json.dumps({"tasks": [{"goal": "A"}, {"goal": "B"}]}))])


def _notes(events):
    return [e for e in events if e.get("type") == "answer_note" and e.get("check") == "team_review"]


def test_after_workers_the_reviewer_reports_under_the_answer():
    model, turn, events = _run([_workers(), ModelTurn(content=ANSWER), ModelTurn(content=ISSUES)])
    review = model.calls[-1]
    assert review["tools"] is None, "the reviewer is offered no tools"
    assert review["thinking"] is False and review["max_tokens"] == team_review.MAX_TOKENS
    assert FINDINGS in review["messages"][1]["content"] and ANSWER in review["messages"][1]["content"]
    assert model.reasoning_effort == "medium", "thinking is restored for the lead"
    notes = _notes(events)
    assert len(notes) == 1 and notes[0]["verdict"] == "issues" and "“it delivers in 2 weeks”" in notes[0]["note"]
    assert turn.team_review["unsupported"] == ["it delivers in 2 weeks"]
    assert not any(e.get("type") == "text_replace" for e in events), "the answer is never rewritten"


def test_no_workers_no_reviewer():
    model, _turn, events = _run([ModelTurn(content="Supplier B, from what you told me.")])
    assert len(model.calls) == 1 and _notes(events) == []


def test_failed_workers_no_reviewer():
    model, _turn, events = _run([_workers(), ModelTurn(content=ANSWER)], workers_output="Error: no research tools")
    assert len(model.calls) == 2 and _notes(events) == []


def test_switched_off_no_reviewer(monkeypatch):
    monkeypatch.setenv("LEAN_TEAM_REVIEWER", "false")
    model, _turn, events = _run([_workers(), ModelTurn(content=ANSWER)])
    assert len(model.calls) == 2 and _notes(events) == []


@pytest.mark.parametrize("reply", [RuntimeError("model unavailable"), ModelTurn(content="All good!")])
def test_a_failed_review_shows_nothing_and_the_answer_stands(reply):
    model, turn, events = _run([_workers(), ModelTurn(content=ANSWER), reply])
    assert _notes(events) == [] and turn.team_review is None
    assert model.reasoning_effort == "medium"
    assert any(e.get("type") == "agent_done" and ANSWER in str(e.get("text") or "") for e in events) or \
        ANSWER in turn._answer_text()
