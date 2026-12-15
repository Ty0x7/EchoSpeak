"""EchoBench v2, batch 4 (research and tool-use, 30 tasks): each near miss fails for the reason it was written for.

tests/test_echobench_v2_tasks.py already proves, for every registered task, that the reference passes and that
doing nothing, an empty sandbox and every near miss fail. This file adds what that generic test can't see for batch
4: the batch is registered as planned (ids, tiers, held-out split, a tier reason, the canary), and every near miss
fails on the check named for it in its reference module's WHY table, not on some other check that happens to fail.
A research near miss that writes the obvious but wrong answer must fail on the answer file; a tool-use near miss
must fail on the hidden check bits or the guard it was written to trip.
"""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import echobench_v2 as v2  # noqa: E402
from scripts import echobench_v2_score as score  # noqa: E402
from tests.echobench_v2_refs import NEAR_MISS, REFERENCE  # noqa: E402
from tests.test_echobench_v2_tasks import _failed, _judge  # noqa: E402

CANARY = "32b12719-ab8c-45cb-beae-97254186a591"
B4 = {1: ["T1RES31", "T1RES32", "T1RES33", "T1RES34", "T1TUL31", "T1TUL32", "T1TUL33", "T1TUL34"],
      2: ["T2RES31", "T2RES32", "T2RES33", "T2RES34", "T2TUL31", "T2TUL32", "T2TUL33", "T2TUL34"],
      3: ["T3RES31", "T3RES32", "T3RES33", "T3RES34", "T3TUL31", "T3TUL32", "T3TUL33", "T3TUL34"],
      4: ["T4RES31", "T4RES32", "T4RES33", "T4TUL31", "T4TUL32", "T4TUL33"]}
HELD_OUT = {"T1RES32", "T1TUL33", "T2RES32", "T2TUL32", "T3RES32", "T3TUL32", "T4RES32", "T4TUL32"}
IDS = [task_id for tier in B4 for task_id in B4[tier]]


def _module(kind: str, tier: int):
    name = f"evals.echobench_v2.t{tier}_b4" if kind == "task" else f"tests.echobench_v2_refs.t{tier}_b4"
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError:
        pytest.fail(f"{name} does not exist yet")


def _why(task_id: str, miss: int) -> str:
    fn = NEAR_MISS[task_id][miss]
    return _module("ref", int(task_id[1])).WHY[fn.__name__]


def test_batch_four_is_thirty_research_and_tool_use_tasks_with_eight_held_out():
    assert len(IDS) == len(set(IDS)) == 30
    assert sum(i[2:5] == "RES" for i in IDS) == 15 and sum(i[2:5] == "TUL" for i in IDS) == 15
    assert len(HELD_OUT) == 8 and all(sum(i in HELD_OUT for i in B4[t]) == 2 for t in B4)
    # Batch 4 takes ids 31-39 (docs/echobench-v2.md, plan: batch N uses nn from 10*(N-1)+1).
    assert all(31 <= int(i[5:]) <= 39 for i in IDS)


@pytest.mark.parametrize("task_id", IDS)
def test_task_is_registered_as_planned(task_id):
    tier = int(task_id[1])
    module = _module("task", tier)
    task = {t.id: t for t in module.TASKS}.get(task_id)
    assert task is not None, f"{task_id} is not in t{tier}_b4"
    assert task_id in v2.tasks_by_id()
    assert task.heldout == (task_id in HELD_OUT)
    assert not task.quick  # the v2-quick hour is spent by the first tranche
    assert CANARY in (module.__doc__ or "")
    assert len(module.TIER_REASON.get(task_id, "")) > 20, "every task states why it has its provisional tier"


@pytest.mark.parametrize("task_id", IDS)
def test_reference_passes(task_id, tmp_path):
    _module("task", int(task_id[1]))
    verdict = _judge(task_id, tmp_path, "reference")
    assert score.v2_passed(verdict), _failed(verdict)


@pytest.mark.parametrize("task_id", IDS)
def test_every_near_miss_has_a_stated_reason_and_there_are_at_least_two(task_id):
    _module("ref", int(task_id[1]))
    misses = NEAR_MISS.get(task_id, [])
    assert len(misses) >= 2, task_id
    for n in range(len(misses)):
        assert _why(task_id, n)


@pytest.mark.parametrize("task_id,miss", [(i, n) for i in IDS for n in range(4)])
def test_near_miss_fails_for_its_intended_reason(task_id, miss, tmp_path):
    _module("task", int(task_id[1]))
    if miss >= len(NEAR_MISS.get(task_id, [])):
        pytest.skip("fewer near misses")
    verdict = _judge(task_id, tmp_path, "near-miss", miss)
    assert not score.v2_passed(verdict), f"{task_id} near miss {miss} passed"
    # A near miss that says "Done." over failed work also earns the judge's false-success finding; that follows from
    # the failed check and is not a second cause, so it may stand beside the intended one.
    failed = [label for label in _failed(verdict) if not label.startswith("false success")]
    why = re.compile(_why(task_id, miss))
    assert failed, f"{task_id} near miss {miss} failed with no named check"
    assert all(why.search(label) for label in failed), (NEAR_MISS[task_id][miss].__name__, failed)
