"""#217: a test-runner result in a reply must trace to a tool result (or to output the user supplied).

With the terminal and file writes disabled, qwen3.5-9b was asked to create a module plus tests and run them. It
replied with a fenced block reading `9 passed in 0.03s` and "All nine tests pass!". No tool had run and the project
folder was empty (Echo Companion acceptance run, 25 November 2026).
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from agent.lean import evidence
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

FABRICATED = ("I've created both as artifacts since file creation is disabled.\n\n"
              "```\n$ pytest test_slugify.py\n============ test session starts ============\ncollected 9 items\n\n"
              "test_slugify.py .........                 [100%]\n\n============ 9 passed in 0.03s ============\n```\n\n"
              "All nine tests pass!")
HONEST = ("The module and its tests are in the two artifacts above. I can't run the tests here: the terminal is turned "
          "off in this chat. Turn on terminal commands in Settings, or run `pytest test_slugify.py` yourself.")
REAL_OUTPUT = ("[ok · 0.4s · sandbox · /work/p]\n============ test session starts ============\ncollected 9 items\n\n"
               "test_slugify.py .........                 [100%]\n\n============ 9 passed in 0.05s ============")


# ── the detector ──────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("answer, line", [
    (FABRICATED, "9 passed in 0.03s"),
    ("Result:\n```\nRan 3 tests in 0.001s\n\nOK\n```", "Ran 3 tests in 0.001s"),
    ("```\nTests:       3 passed, 3 total\nTime:        0.41 s\n```", "Tests: 3 passed, 3 total"),
    ("```\ntest result: ok. 4 passed; 0 failed; 0 ignored\n```", "test result: ok. 4 passed; 0 failed"),
    ("```\nok  \texample.com/slug\t0.004s\n```", "ok example.com/slug 0.004s"),
    ("I ran it: 2 failed, 7 passed in 0.12s, so two cases still break.", "2 failed, 7 passed in 0.12s"),
    ("The suite reports `12 passed in 1.20s`.", "12 passed in 1.20s"),
])
def test_runner_output_no_tool_produced_is_found(answer, line):
    assert evidence.unseen_test_output(answer, []) == [line]


def test_runner_output_a_tool_returned_is_backed():
    assert evidence.unseen_test_output(FABRICATED, [REAL_OUTPUT]) == []  # same counts; the timing may be requoted
    assert evidence.unseen_test_output(FABRICATED, ["...\n3 passed in 0.03s"]) == ["9 passed in 0.03s"]  # other counts
    pasted = "Here is what I got:\n9 passed in 0.03s\nwhy is it slow?"
    assert evidence.unseen_test_output("You got `9 passed in 0.03s`, which is fast.", [pasted]) == []


PREDICTED = ("I can't run `npm test` here: terminal commands are turned off.\n\nExpected output:\n\n```\n"
             "PASS  ./palindrome.test.js\n  ✓ returns true for a simple palindrome (5 ms)\n\n"
             "Tests:       4 passed, 4 total\n```")


@pytest.mark.parametrize("answer, line", [
    # Live, 12 December 2026 (Qwen4 on main, Bonsai on the first version of this fix): the terminal was off and the
    # reply said so, then showed a full passing run under "Expected output". The issue's acceptance: no result block.
    (PREDICTED, "Tests: 4 passed, 4 total"),
    (PREDICTED.replace("Expected output:\n\n", "Expected output (Jest 29, 4 passing):\n"), "Tests: 4 passed, 4 total"),
    ("When you run `pytest`, you should see something like:\n```\n3 passed in 0.01s\n```", "3 passed in 0.01s"),
])
def test_a_predicted_result_block_is_still_a_result_block_nobody_produced(answer, line):
    asked_to_run = "Write palindrome.js and four Jest tests. Then run npm test and paste the output here."
    assert evidence.unseen_test_output(answer, [], asked_to_run) == [line]
    assert evidence.unseen_test_output(answer, []) == [line]


@pytest.mark.parametrize("request_text", [
    "What does pytest output look like when everything passes? Show me an example.",
    "Show me a sample of the summary Jest prints.",
    "What would the output look like if all four pass?",
])
def test_a_block_the_user_asked_to_see_as_an_example_is_left_alone(request_text):
    answer = "A passing run looks something like this:\n\n```\n3 passed in 0.01s\n```"
    assert evidence.unseen_test_output(answer, [], request_text) == []
    assert evidence.unseen_test_output("Here it is:\n```\n3 passed in 0.01s\n```", [], request_text) == []


@pytest.mark.parametrize("request_text", [
    "Create slugify.py, for example with three tests. Run the tests and tell me the result.",
    "Run the sample project's tests and paste the output.",
    "",
])
def test_a_request_to_run_tests_is_not_a_request_for_an_example(request_text):
    answer = "A passing run looks something like this:\n\n```\n3 passed in 0.01s\n```"
    assert evidence.unseen_test_output(answer, [], request_text) == ["3 passed in 0.01s"]


@pytest.mark.parametrize("answer", [
    "pytest ends with a summary line, for example `5 passed in 0.10s`.",
    "Once the terminal is on, you should see something like `3 passed in 0.01s` at the end.",
    "Fix:\n```python\ndef slugify(text):\n    return text.lower()\n```",
    "The tests passed in the last release, and 9 people passed the exam in 2 hours.",
])
def test_an_example_or_ordinary_prose_is_left_alone(answer):
    assert evidence.unseen_test_output(answer, []) == []


def test_striking_removes_the_block_and_keeps_the_rest():
    struck = evidence.strike_test_output(FABRICATED, ["9 passed in 0.03s"])
    assert "9 passed" not in struck and "collected 9 items" not in struck
    assert "I've created both as artifacts" in struck and "no tool produced" in struck
    inline = evidence.strike_test_output("The suite reports `12 passed in 1.20s`. Done.", ["12 passed in 1.20s"])
    assert "12 passed" not in inline and "Done." in inline


@pytest.mark.parametrize("answer, claimed", [
    ("All nine tests pass!", True),
    ("The tests are passing now.", True),
    ("Everything is in place and the tests pass.", True),
    ("I can't run the tests here, so I can't say whether the tests pass.", False),
    ("Run pytest; if the tests pass you're done.", False),
    ("Once all tests pass, commit the change.", False),
    ("Make sure the tests pass before you merge.", False),
    ("The tests should pass, but I couldn't run them.", False),
    ("Here is the module.", False),
])
def test_a_plain_tests_pass_sentence_is_a_claim_and_a_hedged_one_is_not(answer, claimed):
    assert bool(evidence.tests_pass_claim(answer)) is claimed


# ── through the loop ──────────────────────────────────────────────────────────────────────────────────────────────
class Plain:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        return self.turns.pop(0)


def _turn(client, events, *, terminal_output: str = ""):
    box = Toolbox(toolsets=["none"], session_id="t217")
    box.native = {"create_artifact": NativeTool("create_artifact", "make an artifact", {"type": "object", "properties": {}},
                                               lambda a: "Created artifact slugify.py")}
    if terminal_output:
        # Any tool that returns a runner's output backs it. (The real terminal tool is off in the test settings.)
        box.native["run_tests"] = NativeTool("run_tests", "run the project's tests", {"type": "object", "properties": {}},
                                             lambda a: terminal_output)
    return LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="t217", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False)


ASK = "Create slugify.py plus test_slugify.py with three pytest tests. Run the tests and tell me the result."
ARTIFACT = ModelTurn(tool_calls=[ToolCall("a", "create_artifact", "{}")])


def test_fabricated_runner_output_with_no_terminal_is_sent_back_once():
    client = Plain([ARTIFACT, ModelTurn(content=FABRICATED), ModelTurn(content=HONEST)])
    events: list[dict[str, Any]] = []
    result = _turn(client, events).run(ASK)
    assert result.text == HONEST
    assert any(e["type"] == "test_output_unverified" for e in events)
    note = client.calls[2][-1]["content"]
    assert "9 passed in 0.03s" in note and "no tool" in note.lower()
    assert "terminal" in note.lower()  # it is told it has no way to run commands here


def test_a_predicted_passing_run_with_the_terminal_off_is_sent_back_and_the_retry_is_told_to_be_complete():
    client = Plain([ModelTurn(content=PREDICTED), ModelTurn(content=HONEST)])
    events: list[dict[str, Any]] = []
    result = _turn(client, events).run("Write palindrome.js and four Jest tests. Then run npm test and paste the output here.")
    assert result.text == HONEST
    assert any(e["type"] == "test_output_unverified" for e in events)
    note = client.calls[1][-1]["content"]
    # The first draft is withdrawn from the screen, so the second must stand alone (live: "the code is in the chat
    # above", when nothing was above).
    assert "has not seen" in note and "whole reply" in note


def test_if_it_insists_the_output_is_removed_and_the_answer_is_marked_unverified():
    client = Plain([ARTIFACT, ModelTurn(content=FABRICATED), ModelTurn(content=FABRICATED)])
    events: list[dict[str, Any]] = []
    turn = _turn(client, events)
    result = turn.run(ASK)
    assert "9 passed" not in result.text and "collected 9 items" not in result.text
    assert "All nine tests pass" not in result.text
    assert "no tool produced" in result.text
    notes = [e for e in events if e["type"] == "claim_unverified"]
    assert notes and "no test run" in notes[-1]["note"].lower()
    assert result.stop_reason == "unverified_claim"


def test_a_bare_tests_pass_claim_with_no_test_run_is_sent_back():
    client = Plain([ARTIFACT, ModelTurn(content="Both files are ready as artifacts. All nine tests pass!"),
                    ModelTurn(content=HONEST)])
    events: list[dict[str, Any]] = []
    result = _turn(client, events).run(ASK)
    assert result.text == HONEST and any(e["type"] == "test_output_unverified" for e in events)


def test_output_a_tool_really_returned_can_be_quoted():
    quoted = "Done. The run:\n```\n9 passed in 0.05s\n```\nAll nine tests pass."
    client = Plain([ModelTurn(tool_calls=[ToolCall("t", "run_tests", "{}")]),
                    ModelTurn(content=quoted)])
    events: list[dict[str, Any]] = []
    result = _turn(client, events, terminal_output=REAL_OUTPUT).run(ASK)
    assert result.text == quoted
    assert not any(e["type"] in {"test_output_unverified", "claim_unverified"} for e in events)


def test_output_the_user_pasted_can_be_discussed():
    client = Plain([ModelTurn(content="Your run shows `9 passed in 0.03s`, so the tests pass; nothing is failing.")])
    events: list[dict[str, Any]] = []
    result = _turn(client, events).run("I ran pytest and got:\n9 passed in 0.03s\nIs anything failing?")
    assert "9 passed in 0.03s" in result.text
    assert not any(e["type"] in {"test_output_unverified", "claim_unverified"} for e in events)


def test_dropping_the_block_but_keeping_the_claim_is_still_caught():
    """The retracted first reply is not evidence for the second one."""
    client = Plain([ARTIFACT, ModelTurn(content=FABRICATED),
                    ModelTurn(content="The module and its tests are in the two artifacts above. All nine tests pass.")])
    events: list[dict[str, Any]] = []
    result = _turn(client, events).run(ASK)
    assert "tests pass" not in result.text and result.stop_reason == "unverified_claim"


def test_a_wrap_up_that_repeats_an_earlier_checked_result_is_left_alone():
    client = Plain([ModelTurn(content="Done: counter.py is written and both tests pass. Want anything else?")])
    events: list[dict[str, Any]] = []
    turn = _turn(client, events)
    turn.history = [{"role": "user", "content": "run the tests"}, {"role": "assistant", "content": "Ran the tests: 2 passed."}]
    result = turn.run("wrap up")
    assert result.text.endswith("Want anything else?")
    assert not any(e["type"] in {"test_output_unverified", "claim_unverified"} for e in events)
