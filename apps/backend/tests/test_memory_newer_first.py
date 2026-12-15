"""A later memory that restates an older one with a changed detail ranks above it (A3, campaign c1).

"My keyboard is a Wexford." then "I replaced my Wexford keyboard with a Umbra one." are both kept (who can see what
doesn't change), but a question about the keyboard should find the newer one first: on df847c4 the newer of 20 such
pairs ranked first in 3 (evals/memory_recall, DECISIONS row 89)."""
from __future__ import annotations

import pytest

from agent.lean.memory_quality import supersedes


@pytest.mark.parametrize("old, new", [
    ("My keyboard is a Wexford.", "I replaced my Wexford keyboard with a Umbra one."),
    ("I take a steroid nasal spray at 20:15.", "My doctor moved my steroid nasal spray from 20:15 to 18:05."),
    ("Priya Sato lives in Quebec City.", "Priya Sato moved from Quebec City to Cork last month."),
    ("My dentist is Greta Brennan.", "I switched dentists: it's Jonah Okafor now, not Greta Brennan."),
    ("The board game prototype is due at the end of May.",
     "The board game prototype deadline slipped from May to the end of November."),
])
def test_a_later_restatement_with_a_changed_detail_supersedes(old, new):
    assert supersedes(new, old)
    assert not supersedes(old, new)  # the older one never supersedes the newer


@pytest.mark.parametrize("old, new", [
    ("My keyboard is a Wexford.", "My keyboard is a Wexford."),            # the same fact: a duplicate, not a change
    ("My keyboard is a Wexford.", "My monitor is a Halden."),               # a different thing
    ("I meet Maya Holm for coffee on Saturdays.", "Maya Holm's birthday is in March."),  # shares only a name
    ("Kofi Tanaka waters the plants on Friday.", "Sofia Tanaka waters the plants on Friday."),  # another person
    ("Coffee.", "I replaced coffee with tea."),                              # too little to go on
])
def test_unrelated_alike_or_tiny_memories_do_not_supersede(old, new):
    assert not supersedes(new, old)


def _doc(memory_id, text):
    from agent.vector_store import Document
    return Document(page_content=text, metadata={"memory_id": memory_id})


def test_ranking_moves_the_newer_version_just_above_the_older_and_drops_nothing():
    from agent.memory import AgentMemory

    order = {"old": 1, "x": 2, "y": 3, "new": 9}
    ranked = [_doc("old", "My keyboard is a Wexford."), _doc("x", "My monitor is a Halden."),
              _doc("y", "I like tea."), _doc("new", "I replaced my Wexford keyboard with a Umbra one.")]
    out = AgentMemory._newer_versions_first(ranked, order.get)
    assert [d.metadata["memory_id"] for d in out] == ["new", "old", "x", "y"]

    already = AgentMemory._newer_versions_first(list(reversed(ranked)), order.get)  # newer already above: unchanged
    assert [d.metadata["memory_id"] for d in already] == ["new", "y", "x", "old"]

    flipped = {"old": 9, "x": 2, "y": 3, "new": 1}  # stored the other way round: the "restatement" is older, no move
    out = AgentMemory._newer_versions_first(ranked, flipped.get)
    assert [d.metadata["memory_id"] for d in out] == ["old", "x", "y", "new"]


@pytest.mark.parametrize("old, new", [
    ("My games console is a PS5.", "I swapped my PS5 games console for a Steam Deck."),
    ("Our family car is a Mazda CX5.", "Our family car is no longer the Mazda CX5, it's a Kia EV6 now."),
    ("My bike lock code is 4471.", "I changed my bike lock code from 4471 to 9030."),
])
def test_a_name_with_letters_and_digits_counts_as_named_in_the_restatement(old, new):
    # supersedes() checks that the newer memory names every name and number of the older one. It read "PS5" in the
    # older memory as the number "5" but the newer memory's words as "ps5", so the name never matched and a
    # restatement of anything named with letters and digits (a model, a code) was never ranked first.
    assert supersedes(new, old)
    assert not supersedes(old, new)
