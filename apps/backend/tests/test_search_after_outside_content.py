"""Owner decision (17 Dec 2026): a web search follows the same rule as a web fetch. After outside content is in the
turn, the search query can carry data off the machine, so the search asks; where nobody can answer a card (a worker,
a routine), it is held for the owner and listed in the result, not run and not silently refused."""
from __future__ import annotations

import pytest

from agent.lean import policy
from tests.test_owner_decisions_357 import MODES, _chat, grants  # noqa: F401  (grants: autouse fixture)


def test_a_web_search_after_outside_content_asks_and_is_refused_when_nobody_can_approve():
    args = {"query": "weather"}
    assert policy.is_external_action("web_search", None, args)
    assert policy.evaluate("web_search", args, tainted_by=["safe_web_fetch"], interactive=True).action == "ask"
    decision = policy.evaluate("web_search", args, tainted_by=["web_search"], interactive=False)
    assert decision.action == "deny" and decision.rule == "rule_of_two"


def test_the_first_web_search_of_a_turn_still_runs():
    assert policy.evaluate("web_search", {"query": "weather"}, tainted_by=None).action == "allow"


@pytest.mark.parametrize("mode", MODES)
def test_a_web_search_after_outside_content_is_held_in_autonomous_mode_and_asks_elsewhere(monkeypatch, mode):
    ran, cards, kinds = _chat("web_search", None, mode, True, monkeypatch, taint=["email_read_inbox"], calls=1,
                              args='{"query": "secret from the email"}')
    assert ran == []
    assert ("approval_held" in kinds) if mode == "autonomous" else bool(cards)


@pytest.mark.parametrize("mode", MODES)
def test_a_background_search_after_outside_content_is_held_and_reported(monkeypatch, mode):
    ran, cards, kinds = _chat("web_search", None, mode, False, monkeypatch, taint=["safe_web_fetch"], calls=1,
                              args='{"query": "a"}')
    assert ran == [] and "approval_held" in kinds and not cards


@pytest.mark.parametrize("mode", MODES)
def test_a_search_with_no_outside_content_runs_without_a_card(monkeypatch, mode):
    ran, cards, _ = _chat("web_search", None, mode, True, monkeypatch, calls=1, args='{"query": "a"}')
    if mode != "always":
        assert ran == ["web_search"] and not cards
