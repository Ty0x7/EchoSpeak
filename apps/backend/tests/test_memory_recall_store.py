"""Recall-test store (scripts/memory_recall_store.py): every newer version of a changed fact is saved after its old one.

Ranking puts the newer version of a fact first only when it was saved later, so a store that saves "-new" before
"-old" asks the test for the wrong answer. Reordering must not change anything else: the same rows with the same
texts and ids, the same out-of-scope rows, and the frozen questions.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("memory_recall_store", BACKEND / "scripts" / "memory_recall_store.py")
gen = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen)

STORE = BACKEND / "evals" / "memory_recall" / "store.json"
QUESTIONS = BACKEND / "evals" / "memory_recall" / "questions.json"

# Digests of the store as frozen for the A3 bar (row 85), taken before the order fix: rows sorted by id, so the
# digest does not depend on the order of saving.
ROWS_SHA256 = "7c53765a24f246d52e7d555367865c85daf24ad5bc43e052b7f709bdc7b19760"
OUT_OF_SCOPE_SHA256 = "7859d91a49431da2077797f6e4aaf0849fdeb83b59cdf59c90d5c0e2418322e7"
QUESTIONS_SHA256 = "c7ff73ff9ae1aebc714620918d3466c5c14e59220bedc4bca36ef393bec5bd3e"


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _late_news(store: dict) -> list[str]:
    pos = {row["id"]: i for i, row in enumerate(store["memories"])}
    pairs = sorted(row["id"][:-4] for row in store["memories"] if row["id"].endswith("-new"))
    return [p for p in pairs if pos[f"{p}-new"] <= pos[f"{p}-old"]]


def test_every_newer_version_is_saved_after_its_old_one():
    store = gen.build(1214)
    assert len([r for r in store["memories"] if r["id"].endswith("-new")]) == 40
    assert _late_news(store) == []


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42, 99, 2024, 31337])
def test_newer_after_old_for_any_seed(seed):
    assert _late_news(gen.build(seed)) == []


def test_build_is_deterministic():
    assert gen.build(1214) == gen.build(1214)


def test_only_the_order_changed():
    store = gen.build(1214)
    assert _digest(sorted(store["memories"], key=lambda r: r["id"])) == ROWS_SHA256
    assert _digest(store["out_of_scope"]) == OUT_OF_SCOPE_SHA256
    assert store["seed"] == 1214


def test_committed_store_is_the_generator_output():
    assert STORE.read_text(encoding="utf-8") == json.dumps(gen.build(1214), indent=1, ensure_ascii=False) + "\n"


def test_questions_are_unchanged_and_point_at_rows_in_the_store():
    assert hashlib.sha256(QUESTIONS.read_bytes()).hexdigest() == QUESTIONS_SHA256
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    store = gen.build(1214)
    ids = {r["id"] for r in store["memories"]}
    hidden = {r["id"] for r in store["out_of_scope"]}
    for item in questions["plain"] + questions["changed"]:
        assert item["answer"] in ids
    for item in questions["changed"]:
        assert item["old"] in ids and item["answer"].endswith("-new") and item["old"] == item["answer"][:-4] + "-old"
    for item in questions["leak"]:
        assert item["target"] in hidden
