"""Idle memory clean-up (agent/lean/memory_tidy.py): merge near-duplicates, retire
facts nobody recalls, flag contradictions for the owner, delete nothing."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

import pytest

from agent.lean import memory_tidy

NOW = datetime(2026, 10, 8, 12, 0)


def rec(mid: str, text: str, *, days_old: int = 1, recalled_days_ago: int | None = None, pinned: bool = False,
        kind: str = "fact", **extra):
    created = (NOW - timedelta(days=days_old)).isoformat()
    record = {"id": mid, "owner_id": "me", "scope": "account", "project_id": "", "memory_type": kind, "text": text,
              "active": True, "status": "active", "created_at": created, "updated_at": created,
              "contradiction_ids": [], "metadata": {"pinned": pinned}}
    if recalled_days_ago is not None:
        record["last_recalled_at"] = (NOW - timedelta(days=recalled_days_ago)).isoformat()
    record.update(extra)
    return record


class FakeMemory:
    def __init__(self, *records):
        self._records = {r["id"]: r for r in records}
        self._records_lock = threading.RLock()
        self.saves = 0

    def _load_records(self):
        pass

    def _save_records(self):
        self.saves += 1


@pytest.fixture(autouse=True)
def report_file(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_tidy, "_report_path", lambda: tmp_path / "memory-tidy.json")


def test_near_duplicates_merge_into_the_pinned_or_newer_one():
    memory = FakeMemory(
        rec("a", "Prefers short answers.", days_old=10),
        rec("b", "Prefers short answers", days_old=2),
        rec("c", "Has a dog called Biscuit.", days_old=5),
    )
    report = memory_tidy.tidy(memory, now=NOW)
    assert memory._records["a"]["status"] == "merged" and memory._records["a"]["superseded_by"] == "b"
    assert memory._records["b"]["active"] and memory._records["c"]["active"]
    assert report["merged"] == [{"removed": "Prefers short answers.", "kept": "Prefers short answers", "id": "a"}]


def merged(one: str, two: str, first: dict | None = None, second: dict | None = None) -> bool:
    """Whether a pass over these two facts (the first one older) drops one of them."""
    memory = FakeMemory(rec("a", one, days_old=9, **(first or {})), rec("b", two, days_old=2, **(second or {})))
    memory_tidy.tidy(memory, now=NOW)
    return not (memory._records["a"]["active"] and memory._records["b"]["active"])


@pytest.mark.parametrize("one, two", [
    ("The user's sister Clara has her birthday on 3 June.", "The user's sister Flora has her birthday on 3 June."),
    ("The user's manager is called Marie Lindqvist.", "The user's manager is called Maria Lindqvist."),
    ("The lift at the Oakfield office has the code 1826.", "The lift at the Oakfield office has the code 1862."),
    ("The booking reference for the ferry is QX7731B.", "The booking reference for the ferry is QX7713B."),
    ("The test server for the shop is at 192.0.2.14.", "The test server for the shop is at 192.0.2.15."),
    ("The test server for the shop is at 192.0.12.1.", "The test server for the shop is at 192.0.1.12."),
    ("The shed stands at 14 Mill Lane, next to number 41.", "The shed stands at 41 Mill Lane, next to number 14."),
    ("Has a piano lesson every Tuesday at half past four.", "Has a piano lesson every Thursday at half past four."),
    ("The passport runs out on 2027-03-12, says the user.", "The passport runs out on 2027-12-03, says the user."),
    ("The freezer in the lab has to stay at -20 degrees.", "The freezer in the lab has to stay at 20 degrees."),
    ("Writes most of the control software at work in C++.", "Writes most of the control software at work in C#."),
    ("The user likes coriander in a curry with rice.", "The user doesn't like coriander in a curry with rice."),
    ("The user can eat nuts and seeds without any trouble.", "The user can't eat nuts and seeds without any trouble."),
    ("The user is employed at the harbour as an engineer.", "The user is unemployed at the harbour as an engineer."),
    ("The user is married to Robin from the choir.", "The user was married to Robin from the choir."),
    ("Shares the allotment with Anna, Maria and Lee.", "Shares the allotment with Anna Maria and Lee."),
    ("Moves to Austria in the spring to start a new job.", "Moves to Australia in the spring to start a new job."),
    ("The user's neighbour is called Peña, not Smith.", "The user's neighbour is called Pena, not Smith."),
    ("Мою сестру зовут Ольга.", "Я играю на скрипке по субботам."),
    ("Мою сестру зовут Ольга.", "Мою сестру зовут Олеся."),
    ("我住在上海。", "我不吃牛肉。"),
    ("我喜欢喝茶。", "我不喜欢喝茶。"),
    ("🎉", "🐟"),
    ("Marks a good day in the diary with 🎉", "Marks a good day in the diary with 🐟"),
    ("", ""),
    ("...", "!!!"),
])
def test_facts_that_differ_in_anything_but_form_are_both_kept(one, two):
    assert not merged(one, two) and not merged(two, one)


@pytest.mark.parametrize("one, two", [
    ("Prefers short answers.", "prefers SHORT answers"),
    ("The user's dog is called Biscuit.", "The user's dog is named Biscuit!"),
    ("Doesn't like coriander in a curry with rice.", "Does not like coriander in a curry with rice."),
    ("Works night-shifts at the harbour (on call).", "Works night shifts at the harbour on call"),
    ("The lift at the Oakfield office has the code 1826.", "The lift at the Oakfield office has the code 1826"),
    ("The user’s dentist is Dr. Ferreira.", "The user's dentist is Dr Ferreira."),
    ("The user's favourite place is the Café Zoë.", "The user's favourite place is the cafe\u0301 zoe\u0308."),
    ("Мою сестру зовут Ольга.", "мою сестру зовут Ольга"),
    ("我住在上海。", "我住在上海"),
])
def test_the_same_fact_in_another_form_still_merges(one, two):
    assert merged(one, two) and merged(two, one)


def test_a_fact_only_merges_with_one_that_is_seen_in_the_same_places():
    text = "Write the report in British English."
    chat_a, chat_b = {"scope": "session", "source_session_id": "chat-a"}, {"scope": "session", "source_session_id": "chat-b"}
    assert not merged(text, text, chat_a, chat_b) and merged(text, text, chat_a, chat_a)
    here, there = ({"scope": "project", "metadata": {"project_path": path}} for path in ("/one", "/two"))
    assert not merged(text, text, here, there) and merged(text, text, here, here)
    # An agent's report is left out of ordinary recall, so it can't stand in for the owner's own fact.
    assert not merged(text, text, {}, {"kind": "agent_report"})
    # An account fact is seen everywhere, whichever chat it was saved from.
    assert merged(text, text, {"source_session_id": "chat-a"}, {"source_session_id": "chat-b"})


@pytest.mark.parametrize("one, two", [
    ("The lift at the Oakfield office has the code 1826.", "The lift at the Oakfield office has the code 1862."),
    ("The user can eat nuts and seeds without any trouble.", "The user can't eat nuts and seeds without any trouble."),
    ("Мою сестру зовут Ольга.", "Мою сестру зовут Олеся."),
])
def test_near_identical_facts_that_disagree_are_flagged_for_the_owner(one, two):
    memory = FakeMemory(rec("a", one, days_old=9), rec("b", two, days_old=2))
    report = memory_tidy.tidy(memory, now=NOW)
    assert [(f["a"]["id"], f["b"]["id"]) for f in report["flagged"]] == [("b", "a")]
    memory_tidy.resolve(memory, "a", "b", "both")
    assert memory_tidy.tidy(memory, now=NOW)["flagged"] == []


def test_pinned_duplicates_are_never_dropped():
    memory = FakeMemory(rec("a", "Prefers short answers.", pinned=True, days_old=10), rec("b", "Prefers short answers", days_old=2))
    memory_tidy.tidy(memory, now=NOW)
    assert memory._records["a"]["active"] and memory._records["b"]["status"] == "merged"


def test_stale_facts_retire_but_pinned_profile_and_recalled_ones_stay(tmp_path):
    memory_tidy._report_path().write_text('{"tracking_since": "2026-01-01T00:00:00"}', encoding="utf-8")
    memory = FakeMemory(
        rec("old", "Was planning a trip to Rome.", days_old=200),
        rec("used", "Works at ACME.", days_old=200, recalled_days_ago=3),
        rec("pin", "Partner is called Sam.", days_old=200, pinned=True),
        rec("prof", "Name is Ty.", days_old=200, kind="profile"),
    )
    report = memory_tidy.tidy(memory, now=NOW)
    assert [r["id"] for r in report["retired"]] == ["old"] and memory._records["old"]["status"] == "retired"
    assert all(memory._records[m]["active"] for m in ("used", "pin", "prof"))


def test_the_first_run_after_upgrading_retires_nothing():
    memory = FakeMemory(rec("old", "Was planning a trip to Rome.", days_old=400))
    report = memory_tidy.tidy(memory, now=NOW)  # no tracking_since yet: recalls start being counted now
    assert report["retired"] == [] and memory._records["old"]["active"]
    assert report["tracking_since"] == NOW.isoformat()


def test_contradictions_are_flagged_not_decided():
    memory = FakeMemory(
        rec("leeds", "Lives in Leeds.", days_old=30),
        rec("york", "Lives in York.", days_old=2),
        rec("tea", "Likes green tea.", days_old=3),
    )
    report = memory_tidy.tidy(memory, now=NOW)
    assert [(f["a"]["id"], f["b"]["id"]) for f in report["flagged"]] == [("york", "leeds")]
    assert memory._records["leeds"]["active"] and memory._records["york"]["active"]
    assert memory_tidy.open_contradictions(memory) == [{"a": {"id": "leeds", "text": "Lives in Leeds."},
                                                        "b": {"id": "york", "text": "Lives in York."}}]


def test_resolving_keeps_one_or_both():
    memory = FakeMemory(rec("leeds", "Lives in Leeds.", days_old=30), rec("york", "Lives in York.", days_old=2))
    memory_tidy.tidy(memory, now=NOW)
    memory_tidy.resolve(memory, "leeds", "york", "york")
    assert memory._records["leeds"]["status"] == "replaced" and memory_tidy.open_contradictions(memory) == []

    memory = FakeMemory(rec("work1", "Works on EchoSpeak.", days_old=30), rec("work2", "Works on the website.", days_old=2))
    memory_tidy.tidy(memory, now=NOW)
    assert memory_tidy.open_contradictions(memory)
    memory_tidy.resolve(memory, "work1", "work2", "both")
    assert memory_tidy.open_contradictions(memory) == []
    assert memory_tidy.plan(memory._records, now=NOW)["flag"] == []  # doesn't come back
    with pytest.raises(ValueError):
        memory_tidy.resolve(memory, "work1", "work2", "neither")


def test_it_runs_once_a_day_after_quiet_and_never_while_paused():
    day = memory_tidy.EVERY_SECONDS
    assert memory_tidy.due(idle=900, last_run=0, now=day + 1)
    assert not memory_tidy.due(idle=60, last_run=0, now=day + 1)  # someone is using it
    assert not memory_tidy.due(idle=900, last_run=day, now=day + 100)  # ran today
    assert not memory_tidy.due(idle=900, last_run=0, now=day + 1, paused=True)


def test_chat_transcripts_are_left_alone():
    memory = FakeMemory(rec("t1", "User: hi AI: hello", kind="conversation", days_old=400),
                        rec("t2", "User: hi AI: hello", kind="conversation", days_old=300))
    memory_tidy._report_path().write_text('{"tracking_since": "2025-01-01T00:00:00"}', encoding="utf-8")
    report = memory_tidy.tidy(memory, now=NOW)
    assert report["merged"] == report["retired"] == [] and all(r["active"] for r in memory._records.values())


def test_a_memory_edited_during_the_pass_is_left_alone(monkeypatch):
    memory = FakeMemory(rec("a", "Prefers short answers.", days_old=10), rec("b", "Prefers short answers", days_old=2))
    real_plan = memory_tidy.plan

    def plan_then_user_edits(records, **kwargs):
        actions = real_plan(records, **kwargs)
        memory._records["a"]["updated_at"] = "2026-10-08T12:30:00"  # the user edited it meanwhile
        return actions

    monkeypatch.setattr(memory_tidy, "plan", plan_then_user_edits)
    report = memory_tidy.tidy(memory, now=NOW)
    assert report["merged"] == [] and memory._records["a"]["active"]


def test_a_fact_in_use_is_not_lost_through_its_unused_copy():
    memory_tidy._report_path().write_text('{"tracking_since": "2026-01-01T00:00:00"}', encoding="utf-8")
    memory = FakeMemory(rec("used", "Has a small boat.", days_old=200, recalled_days_ago=1),
                        rec("copy", "Has a small boat", days_old=150))
    report = memory_tidy.tidy(memory, now=NOW)
    assert [m["id"] for m in report["merged"]] == ["used"] and report["retired"] == []
    assert memory._records["copy"]["last_recalled_at"] == memory._records["used"]["last_recalled_at"]
    # The next days go by the recall it took over, and after 90 of them it is as unused as any other.
    assert memory_tidy.plan(memory._records, now=NOW + timedelta(days=80), tracking_since=NOW)["retire"] == []
    assert memory_tidy.plan(memory._records, now=NOW + timedelta(days=95), tracking_since=NOW)["retire"] == ["copy"]


def test_a_merge_never_puts_the_last_recall_back():
    memory = FakeMemory(rec("a", "Has a small boat.", days_old=9, recalled_days_ago=8),
                        rec("b", "Has a small boat", days_old=5, recalled_days_ago=2))
    memory_tidy.tidy(memory, now=NOW)
    assert memory._records["b"]["last_recalled_at"] == (NOW - timedelta(days=2)).isoformat()


@pytest.mark.parametrize("mid, change", [
    ("b", {"text": "Sold the boat.", "updated_at": "2026-10-08T12:30:00"}),
    ("b", {"active": False, "status": "forgotten", "updated_at": "2026-10-08T12:30:00"}),
    ("b", None),
    ("a", {"metadata": {"pinned": True}, "updated_at": "2026-10-08T12:30:00"}),
    ("a", {"last_recalled_at": "2026-10-08T12:30:00"}),
])
def test_a_merge_waits_when_either_copy_changed_during_the_pass(monkeypatch, mid, change):
    memory = FakeMemory(rec("a", "Has a small boat.", days_old=10), rec("b", "Has a small boat", days_old=2))
    real_plan = memory_tidy.plan

    def plan_then_change(records, **kwargs):
        actions = real_plan(records, **kwargs)
        if change is None:
            del memory._records[mid]
        else:
            memory._records[mid].update(change)
        return actions

    monkeypatch.setattr(memory_tidy, "plan", plan_then_change)
    assert memory_tidy.tidy(memory, now=NOW)["merged"] == [] and memory._records["a"]["active"]


def test_a_fact_recalled_during_the_pass_is_not_retired(monkeypatch):
    memory_tidy._report_path().write_text('{"tracking_since": "2026-01-01T00:00:00"}', encoding="utf-8")
    memory = FakeMemory(rec("old", "Has a small boat.", days_old=200))
    real_plan = memory_tidy.plan

    def plan_then_recall(records, **kwargs):
        actions = real_plan(records, **kwargs)
        memory._records["old"]["last_recalled_at"] = NOW.isoformat()
        return actions

    monkeypatch.setattr(memory_tidy, "plan", plan_then_recall)
    assert memory_tidy.tidy(memory, now=NOW)["retired"] == [] and memory._records["old"]["active"]


def test_many_memories_tidy_quickly():
    import time as _time

    memory = FakeMemory(*[rec(f"m{i}", f"Fact number {i} about topic {i % 37} and detail {i * 7}", days_old=5) for i in range(1500)])
    started = _time.perf_counter()
    memory_tidy.tidy(memory, now=NOW)
    assert _time.perf_counter() - started < 30
