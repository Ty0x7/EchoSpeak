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


# --- cost of the newest-first pass (S-INF-21) --------------------------------------------------------------------
# 11.18.7 made a recall query slower (median 28.4 -> 46.3 ms on the recall store): the pass rescanned the whole list
# from the top after every move and recompared the same pairs. It now compares each pair at most once and runs the
# spelling check only for pairs that already share the older fact's words. The order it returns is unchanged.

def _reference_newer_versions_first(docs, stored_order, supersedes):
    """The 11.18.7 pass (32f34b9), kept as the reference the faster one must match exactly."""
    def position(doc):
        key = str(doc.metadata.get("memory_id") or "").strip()
        return stored_order(key) if key else None

    out = list(docs)
    moved, rounds = True, len(out) * len(out)
    while moved and rounds > 0:
        moved, rounds = False, rounds - 1
        for i, older in enumerate(out):
            older_at = position(older)
            if older_at is None:
                continue
            for j in range(i + 1, len(out)):
                newer_at = position(out[j])
                if newer_at is not None and newer_at > older_at and supersedes(out[j].page_content, older.page_content):
                    out.insert(i, out.pop(j))
                    moved = True
                    break
            if moved:
                break
    return out


def _random_case(rng, n):
    docs = [_doc(f"m{i}" if rng.random() > 0.1 else "", f"text {i}") for i in range(n)]
    order = {f"m{i}": at for i, at in enumerate(rng.sample(range(10 * n), n))}
    restates = {(f"text {a}", f"text {b}") for a in range(n) for b in range(n) if a != b and rng.random() < 0.08}
    return docs, order, restates


def test_the_faster_pass_returns_exactly_the_order_of_the_11_18_7_pass(monkeypatch):
    import random

    import agent.lean.memory_quality as memory_quality
    from agent.memory import AgentMemory

    rng = random.Random(1214)
    for _case in range(300):
        docs, order, restates = _random_case(rng, rng.randint(0, 40))
        relation = lambda newer, older: (newer, older) in restates  # noqa: E731 - a fixed relation per case
        monkeypatch.setattr(memory_quality, "supersedes", relation)
        want = [id(d) for d in _reference_newer_versions_first(docs, order.get, relation)]
        got = [id(d) for d in AgentMemory._newer_versions_first(docs, order.get)]
        assert got == want


def test_each_pair_is_compared_at_most_once_however_many_moves(monkeypatch):
    import agent.lean.memory_quality as memory_quality
    from agent.memory import AgentMemory

    # 30 memories; the 10 newest restate the 10 oldest, and each restatement starts at the bottom of the list
    n = 30
    docs = [_doc(f"m{i}", f"text {i}") for i in range(n)]
    order = {f"m{i}": i for i in range(n)}
    restates = {(f"text {i + 20}", f"text {i}") for i in range(10)}
    calls = []

    def counting(newer, older):
        calls.append((newer, older))
        return (newer, older) in restates

    monkeypatch.setattr(memory_quality, "supersedes", counting)
    out = AgentMemory._newer_versions_first(docs, order.get)
    assert [d.page_content for d in out[:4]] == ["text 20", "text 0", "text 21", "text 1"]
    assert len(calls) == len(set(calls)) <= n * (n - 1) // 2


def test_unrelated_memories_skip_the_spelling_comparison(monkeypatch):
    # details_differ compares every unmatched word by spelling (difflib), the dear part of supersedes(). Two memories
    # that don't share the older one's words can't be a restatement, so the spelling check isn't needed to say no.
    import agent.lean.memory_quality as memory_quality

    spelled = []
    real = memory_quality.details_differ
    monkeypatch.setattr(memory_quality, "details_differ", lambda a, b: spelled.append((a, b)) or real(a, b))
    assert not memory_quality.supersedes("My monitor is a Halden.", "My keyboard is a Wexford.")
    assert not memory_quality.supersedes("Maya Holm's birthday is in March.", "I meet Maya Holm for coffee on Saturdays.")
    assert spelled == []
    assert memory_quality.supersedes("I replaced my Wexford keyboard with a Umbra one.", "My keyboard is a Wexford.")
    assert spelled  # a real restatement still gets the full check


def test_a_fact_saved_later_still_ranks_first_after_the_store_is_reloaded(monkeypatch, tmp_path):
    # #136: the newest-first order comes from the order records are stored in. A fresh AgentMemory over the same
    # folder (a restart) must read the same order back, so the later fact still ranks above the one it changes.
    from agent.memory import AgentMemory

    def lexical_only(self):
        self.use_faiss = False
        self.embeddings = None
        self.simple_memory = []

    monkeypatch.setattr(AgentMemory, "_select_embeddings", lexical_only)
    path = str(tmp_path / "memory")
    first = AgentMemory(memory_path=path)
    old = first.add_memory_item("My keyboard is a Wexford.", memory_type="fact", source="user")
    for text in ("My monitor is a Halden.", "I like tea in the morning.", "My dentist is Greta Brennan."):
        first.add_memory_item(text, memory_type="fact", source="user")
    new = first.add_memory_item("I replaced my Wexford keyboard with a Umbra one.", memory_type="fact", source="user")
    assert old and new and old != new
    del first

    reloaded = AgentMemory(memory_path=path)
    got = [d.metadata.get("memory_id") for d in reloaded.retrieve_relevant("What keyboard do I use?", k=5)]
    assert new in got and old in got
    assert got.index(new) < got.index(old)
