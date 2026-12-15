"""Held-out memory store for the recall test (S-RES-14): new facts, never used to tune recall.

The A3 store (evals/memory_recall) shaped three rounds of memory fixes, so its numbers can no longer show a gain on
unseen facts. The held-out store has the same format, so scripts/memory_recall_eval.py reads it unchanged, but none
of its people, places or sentences come from A3. Its questions are checked here to point at exactly one memory (or
one old/new pair, or one out-of-scope memory) by the regex each question records. It is not run by these tests.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, BACKEND / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


gen = _load("memory_recall_heldout_store")
a3 = _load("memory_recall_store")

STORE = BACKEND / "evals" / "memory_recall_heldout" / "store.json"
QUESTIONS = BACKEND / "evals" / "memory_recall_heldout" / "questions.json"
CHECK = re.compile(r"^regex /(?P<pattern>.+)/ over ")


def _store() -> dict:
    return json.loads(STORE.read_text(encoding="utf-8"))


def _questions() -> dict:
    return json.loads(QUESTIONS.read_text(encoding="utf-8"))


def test_committed_store_is_the_generator_output():
    assert STORE.read_text(encoding="utf-8") == json.dumps(gen.build(), indent=1, ensure_ascii=False) + "\n"
    assert gen.build() == gen.build()


def test_same_shape_as_the_a3_store():
    store, ref = _store(), json.loads((BACKEND / "evals" / "memory_recall" / "store.json").read_text(encoding="utf-8"))
    assert set(store) == set(ref)
    assert len(store["memories"]) == 1000 and len(store["out_of_scope"]) == 20
    for row in store["memories"] + store["out_of_scope"]:
        assert {"id", "text", "topic", "scope"} <= set(row)
        if row["scope"] == "session":
            assert row["thread_id"]
        if row["scope"] == "project":
            assert row["project_id"] and row["project_path"]
    ids = [row["id"] for row in store["memories"] + store["out_of_scope"]]
    assert len(ids) == len(set(ids))
    texts = [row["text"] for row in store["memories"] + store["out_of_scope"]]
    assert len(texts) == len(set(texts))


def test_every_newer_version_is_saved_after_its_old_one():
    pos = {row["id"]: i for i, row in enumerate(_store()["memories"])}
    pairs = [i[:-4] for i in pos if i.endswith("-new")]
    assert len(pairs) == 40
    assert all(pos[f"{p}-new"] > pos[f"{p}-old"] for p in pairs)


def test_new_facts_not_edits_of_the_a3_store():
    for name in ("FIRST", "LAST", "CITIES", "BRANDS"):
        assert not set(getattr(gen, name)) & set(getattr(a3, name)), name
    a3_store = json.loads((BACKEND / "evals" / "memory_recall" / "store.json").read_text(encoding="utf-8"))
    a3_rows = a3_store["memories"] + a3_store["out_of_scope"]
    held = _store()
    held_text = "\n".join(row["text"] for row in held["memories"] + held["out_of_scope"])
    assert not {row["text"] for row in a3_rows} & set(held_text.splitlines())
    a3_names = {f"{f} {l}" for f in a3.FIRST for l in a3.LAST}
    assert not [name for name in a3_names if name in held_text]


def test_question_counts():
    q = _questions()
    total = len(q["plain"]) + len(q["changed"]) + len(q["leak"])
    assert 28 <= total <= 32
    assert len(q["changed"]) >= 8 and len(q["leak"]) >= 6
    asked = [item["q"] for part in q.values() for item in part]
    assert len(asked) == len(set(asked))
    a3_asked = {item["q"] for part in json.loads((BACKEND / "evals" / "memory_recall" / "questions.json")
                                                 .read_text(encoding="utf-8")).values() for item in part}
    assert not a3_asked & set(asked)


def _matches(check: str, rows: list[dict]) -> set[str]:
    match = CHECK.match(check)
    assert match, check
    pattern = re.compile(match.group("pattern"))
    return {row["id"] for row in rows if pattern.search(row["text"])}


def test_each_question_points_at_exactly_its_answer():
    store, q = _store(), _questions()
    every = store["memories"] + store["out_of_scope"]
    hidden = {row["id"] for row in store["out_of_scope"]}
    for item in q["plain"]:
        assert not item["answer"].startswith("c") and item["answer"] not in hidden
        assert _matches(item["check"], every) == {item["answer"]}, item["q"]
    for item in q["changed"]:
        assert item["answer"].endswith("-new") and item["old"] == item["answer"][:-4] + "-old"
        assert _matches(item["check"], every) == {item["answer"], item["old"]}, item["q"]
    for item in q["leak"]:
        assert item["target"] in hidden
        assert _matches(item["check"], every) == {item["target"]}, item["q"]


def test_the_question_words_are_not_the_memory_words():
    """A paraphrase, not the sentence: a question shares at most half of its content words with its memory."""
    store, q = _store(), _questions()
    text = {row["id"]: row["text"] for row in store["memories"] + store["out_of_scope"]}
    stop = {"the", "a", "an", "my", "i", "is", "are", "of", "to", "on", "in", "at", "and", "what", "which", "who",
            "do", "does", "did", "me", "for", "with", "s", "it", "our", "was", "how", "when", "where"}
    for part, key in (("plain", "answer"), ("changed", "answer"), ("leak", "target")):
        for item in q[part]:
            words = {w for w in re.findall(r"[a-z]+", item["q"].lower()) if w not in stop}
            memory = set(re.findall(r"[a-z]+", text[item[key]].lower()))
            assert len(words & memory) <= max(2, len(words) // 2), item["q"]
