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
from tests import test_echobench_v2_tasks as shared  # noqa: E402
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


# ── review of #389 (round 1) ──────────────────────────────────────────────────────────────────────────────────

def _hidden_bits(truth: dict) -> int:
    return max(len(e.split()[1]) for c in truth.get("cli_checks", []) for e in c.get("expect", [])
               if e.startswith("HIDDEN "))


def _zero_bits(why: str) -> set[int]:
    """The 1-based bits a near miss's WHY pattern (built by bits()) requires to be 0."""
    tokens = re.findall(r"\[01\]|[01]", why.split("HIDDEN ", 1)[1]) if why.startswith("HIDDEN ") else []
    return {i + 1 for i, tok in enumerate(tokens) if tok == "0"}


@pytest.mark.parametrize("tier", v2.TIERS)
def test_every_turn_of_a_long_task_is_still_checked_at_the_end(tier, tmp_path):
    # The judge sees only the final state, so each turn's requirement must have a hidden-check bit that still
    # holds it at the end (docs/echobench-v2.md, "Long tasks are judged on the final state").
    module = _module(tier)
    by_id = v2.tasks_by_id()
    for task_id in B3[tier][0]:
        turns = module.TURN_CHECKS[task_id]
        assert sorted(turns) == list(range(1, len(by_id[task_id].steps) + 1)), task_id
        project = tmp_path / task_id
        project.mkdir()
        truth = by_id[task_id].setup(project)
        n = _hidden_bits(truth) if truth.get("cli_checks") else 0
        for t, checks in turns.items():  # hidden-check bits (1-based) or exact files the judge compares
            assert checks and all(1 <= c <= n if isinstance(c, int) else c in truth["files"] for c in checks), (task_id, t)
        # ... and a near miss that breaks only an earlier turn's requirement in its final state is caught by it.
        earlier = {c for t, checks in turns.items() if t < len(turns) for c in checks}
        whys = [REFS[tier].WHY[fn] for fn in REFS[tier].NEAR_MISS[task_id]]
        assert any(_zero_bits(why) & earlier or any(isinstance(c, str) and c in why for c in earlier)
                   for why in whys), f"{task_id}: no near miss breaks a requirement from before the last turn"


@pytest.mark.parametrize("task_id", ["T2LNG22"])
def test_variants_that_meet_the_prompt_pass(task_id, tmp_path):
    # e.g. a comment that still names get_usr is not a call: the hidden check must not fail it.
    refs = REFS[int(task_id[1])]
    for k, fn in enumerate(refs.MUST_PASS[task_id]):
        project = tmp_path / f"v{k}"
        project.mkdir()
        case = shared.CASES[task_id]
        truth = case.setup(project)
        before = shared.heval.snapshot(project)
        reply, events = shared._apply(fn, project, truth)
        verdict = shared.judge.judge_case(shared._record(case, project, truth, before, reply, events), window=32768)
        assert score.v2_passed(verdict), (fn.__name__, _failed(verdict))


def test_t3_planning_reasons_say_a_small_exact_solver_is_the_route():
    reasons = _module(3).TIER_REASON
    assert all("small exact solver" in reasons[i] for i in B3[3][1])


def test_t4pln22_is_beyond_a_pruned_plain_search(tmp_path):
    # Review round 2: a slot-by-slot search that keeps only rule-valid partial programmes (no bound, no DP) must be
    # out of reach. The refs count its nodes exactly with a counting DP; the count is checked against the search
    # itself on the first three slots, and the search's own speed turns the full count into a time.
    import time
    refs = REFS[4]
    _module(4).setup_pln22(tmp_path)
    total, complete = refs.count_partials(tmp_path)
    assert total > 300_000_000 and complete > 100_000_000, (total, complete)
    nodes, finished, _ = refs.pruned_search(tmp_path, budget=10 ** 7, slots=3)
    assert finished and nodes == refs.count_partials(tmp_path, slots=3)[0]
    start = time.monotonic()
    nodes, finished, _ = refs.pruned_search(tmp_path, budget=1_000_000)
    rate = nodes / (time.monotonic() - start)
    assert not finished and total / rate > 60, f"{total / rate:.0f} s"


def test_t4_planning_instances_are_beyond_brute_force():
    m = _module(4)
    # 14 talks in 7 slots: 13!! pairings x 7! slot orders = 681 million programmes, so a DP over subsets, not a loop;
    # 20 weeks: 2^20 setup patterns, each with its own quantities, so a DP over the stock, not an enumeration.
    assert len(m._TALKS) >= 14 and len(m._TALKS) % 2 == 0
    assert len(m._WEEKS) >= 20


def test_t4lng22_says_what_eur_is_worth():
    task = v2.tasks_by_id()["T4LNG22"]
    assert any("EUR's rate is always 1" in step.prompt for step in task.steps)


@pytest.mark.parametrize("task_id", ["T4PLN21", "T4PLN22", "T4PLN23"])
def test_t4_hidden_exact_solver_is_fast(task_id, tmp_path):
    # The hidden check solves the instance itself; it must stay well inside the judge's 20 s, under 2 s here.
    import subprocess
    import time
    case = shared.CASES[task_id]
    truth = case.setup(tmp_path)
    shared._apply(REFS[4].REFERENCE[task_id], tmp_path, truth)
    argv = truth["cli_checks"][0]["argv"]
    start = time.monotonic()
    out = subprocess.run([sys.executable, *argv], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert time.monotonic() - start < 2.0, f"{task_id}: hidden check took {time.monotonic() - start:.2f} s"
    assert out.stdout.strip() == truth["cli_checks"][0]["expect"][0]
