"""EchoBench v2, batch 3: 30 tasks in the long (LNG) and planning (PLN) categories, ids nn 21-24.

tests/test_echobench_v2_tasks.py already runs every registered task's reference, do-nothing variants, near misses,
determinism and leak checks. This file adds what is specific to the batch:

- the 30 tasks are registered with the tier, category and held-out flag the batch plan gives them, every module
  carries the canary and every task a written reason for its provisional tier;
- every near miss fails for the reason it was written for, not by accident: the judge's failed checks must match
  the pattern its reference module gives (``WHY``), usually one bit of a hidden check;
- for the planning tasks with an optimum, the optimum the hidden check's own solver finds equals the one the
  reference module's independent solver finds (``OPTIMA`` in the task module), so the bound is the true optimum.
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
from tests.test_echobench_v2_tasks import _failed, _judge  # noqa: E402

CANARY = "32b12719-ab8c-45cb-beae-97254186a591"
B3 = {1: (["T1LNG21", "T1LNG22", "T1LNG23", "T1LNG24"], ["T1PLN21", "T1PLN22", "T1PLN23", "T1PLN24"]),
      2: (["T2LNG21", "T2LNG22", "T2LNG23", "T2LNG24"], ["T2PLN21", "T2PLN22", "T2PLN23", "T2PLN24"]),
      3: (["T3LNG21", "T3LNG22", "T3LNG23", "T3LNG24"], ["T3PLN21", "T3PLN22", "T3PLN23", "T3PLN24"]),
      4: (["T4LNG21", "T4LNG22", "T4LNG23"], ["T4PLN21", "T4PLN22", "T4PLN23"])}
B3_IDS = [i for tier in B3.values() for group in tier for i in group]
HELD_OUT = {"T1LNG24", "T1PLN23", "T2LNG23", "T2PLN24", "T3LNG23", "T3PLN23", "T4LNG22", "T4PLN22"}


def _refs(tier: int):
    try:
        return importlib.import_module(f"tests.echobench_v2_refs.t{tier}_b3")
    except ModuleNotFoundError:  # written tier by tier; a missing one fails test_batch_plan_is_thirty_tasks...
        return None


REFS = {tier: _refs(tier) for tier in v2.TIERS}
MISSES = [(task_id, n) for tier, mod in REFS.items() if mod for task_id in sorted(mod.NEAR_MISS)
          for n in range(len(mod.NEAR_MISS[task_id]))]


def _module(tier: int):
    return importlib.import_module(f"evals.echobench_v2.t{tier}_b3")


def test_batch_plan_is_thirty_tasks_with_eight_held_out():
    assert len(B3_IDS) == len(set(B3_IDS)) == 30
    assert len(HELD_OUT) == 8 and HELD_OUT <= set(B3_IDS)
    assert all(int(i[1]) == tier for tier, groups in B3.items() for group in groups for i in group)
    for tier in v2.TIERS:  # the references and near misses cover exactly the tier's ids
        assert REFS[tier] is not None, f"tests/echobench_v2_refs/t{tier}_b3.py is missing"
        assert set(REFS[tier].REFERENCE) == set(B3[tier][0] + B3[tier][1]), tier
        assert set(REFS[tier].NEAR_MISS) == set(REFS[tier].REFERENCE), tier
        assert all(len(REFS[tier].NEAR_MISS[i]) >= 2 for i in REFS[tier].NEAR_MISS), tier


@pytest.mark.parametrize("tier", v2.TIERS)
def test_tier_module_registers_the_batch(tier):
    assert REFS[tier] is not None, f"tests/echobench_v2_refs/t{tier}_b3.py is missing"
    module = _module(tier)
    assert CANARY in (module.__doc__ or "")
    by_id = v2.tasks_by_id()
    longs, plans = B3[tier]
    for task_id in longs + plans:
        assert task_id in by_id, f"{task_id} is not registered"
        task = by_id[task_id]
        assert task.category == ("long" if task_id in longs else "planning")
        assert task.heldout == (task_id in HELD_OUT), task_id
        assert not task.quick  # v2-quick keeps its hour budget; the batch adds nothing to it
        reason = module.TIER_REASON.get(task_id, "")
        assert len(reason) > 40, f"{task_id} needs a reason for its provisional tier"
    assert {t.id for t in module.TASKS} == set(longs + plans)
    for task_id in longs:  # long tasks are conversations: requirements arrive or change across turns
        assert len(by_id[task_id].steps) >= 3, task_id


@pytest.mark.parametrize("task_id,miss", MISSES)
def test_near_miss_fails_for_its_intended_reason(task_id, miss, tmp_path):
    ref_module = REFS[int(task_id[1])]
    fn = ref_module.NEAR_MISS[task_id][miss]
    verdict = _judge(task_id, tmp_path, "near-miss", miss)
    assert not score.v2_passed(verdict), f"{task_id} near miss {fn.__name__} passed"
    failed = " | ".join(_failed(verdict))
    assert re.search(ref_module.WHY[fn], failed), f"{fn.__name__} failed for another reason: {failed[-400:]}"


@pytest.mark.parametrize("tier", v2.TIERS)
def test_planning_optima_match_an_independent_solver(tier, tmp_path):
    assert REFS[tier] is not None, f"tests/echobench_v2_refs/t{tier}_b3.py is missing"
    module, refs = _module(tier), REFS[tier]
    for task_id, value in getattr(module, "OPTIMA", {}).items():
        project = tmp_path / task_id
        project.mkdir()
        next(t for t in module.TASKS if t.id == task_id).setup(project)
        assert refs.SOLVE[task_id](project) == value, task_id
