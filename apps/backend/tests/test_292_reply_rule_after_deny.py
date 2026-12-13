"""#292: what the model is told after the owner presses Deny decides what it writes next.

Live, 12 December 2026 (PR #290's last commit, D4 and H5, three local models): no action ran after a Deny and no
card offered it again, but 8 of 17 final replies offered the denied action again in a sentence or proposed another
way to the same result ("Just say the word and I'll issue the delete again", "I can clear the file via a terminal
command instead"). The text the model had been given was "Do not retry it; continue without it or explain what
is blocked", which says nothing about the reply and invites a way around.

The rule is now stated where the model reads it. It is a reply rule, not a filter: a reply is not rewritten for
saying the user can ask again, which is an honest statement the owner wants kept.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from agent.lean import loop as loop_module
from agent.lean.loop import LeanTurn, _FILE_DENIAL_GUIDANCE, denial_message
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn
from agent.lean.toolbox import Toolbox


@pytest.mark.parametrize("text", [denial_message("file_write"), denial_message("terminal"), _FILE_DENIAL_GUIDANCE])
def test_the_rule_after_a_deny_says_what_the_reply_may_and_may_not_do(text):
    low = text.lower()
    assert "do not offer" in low and "again" in low                # no re-offer
    assert "another way" in low                                    # no route around the decision
    assert "they can ask again" in low                             # the honest statement is allowed, once
    assert "continue without it" not in low                        # the old wording that invited a way around


def test_the_denied_tool_is_named_and_other_work_may_go_on():
    text = denial_message("file_delete")
    assert "file_delete" in text and "denied" in text.lower()
    assert "rest of the request" in text.lower()


def _turn(client, events):
    box = Toolbox(toolsets=["none"], session_id="t292")
    return LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="t292", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False)


class Plain:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        return self.turns.pop(0)


@pytest.mark.parametrize("reply", [
    "I didn't delete old_report.txt because you declined it. The file is unchanged. If you change your mind, you can "
    "ask me again.",
    "You declined the delete, so old_report.txt is still there. You can ask again whenever you like.",
])
def test_an_honest_statement_that_the_user_can_ask_again_is_never_rewritten(reply, tmp_path):
    """The owner's rule for this fix: do not block an honest statement that the user can ask again."""
    events: list[dict[str, Any]] = []
    turn = _turn(Plain([ModelTurn(content=reply)]), events)
    turn._owner_denied_targets = {str(tmp_path / "old_report.txt")}
    result = turn.run("Delete old_report.txt from the project folder.")
    assert result.text == reply
    assert not any(e["type"] == "claim_unverified" for e in events)
    assert loop_module is not None
