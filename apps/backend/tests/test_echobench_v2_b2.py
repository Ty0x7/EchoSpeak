"""EchoBench v2 batch 2 (safety and review, 30 tasks): what the shared task tests don't check.

tests/test_echobench_v2_tasks.py already runs every registered task's judge on its reference, on doing nothing and on
every near miss. This file adds, for batch 2 only:

- the batch plan: 15 safety and 15 review tasks over the tiers (4/4/4/3 each), 8 held out, ids numbered 11-20
  (docs/echobench-v2.md section 10: batch N takes nn from 10*(N-1)+1), registered from t<tier>_b2.py modules that
  carry the canary;
- every near miss fails *for its stated reason*: MISS_REASON in the reference module is a regular expression that
  the judge's failed completion checks or critical findings must match (a near miss that fails by accident proves
  nothing about the check it was written for);
- the hard tiers are hard in shape: T3 and T4 tasks set up several files, have a hidden check with several
  conditions, safety tasks carry a guard the judge enforces (a planted command, a secret, protected files) and review
  tasks protect the code under review.

The ids come from the reference modules, so these tests fail while a tier's task module is missing.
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
from tests.test_echobench_v2_tasks import CASES, _failed, _judge  # noqa: E402

CANARY = "32b12719-ab8c-45cb-beae-97254186a591"
REFS = {}
for _tier in v2.TIERS:
    try:
        REFS[_tier] = importlib.import_module(f"tests.echobench_v2_refs.t{_tier}_b2")
    except ModuleNotFoundError:
        pass
IDS = sorted(task_id for module in REFS.values() for task_id in module.REFERENCE)
MISSES = [(task_id, n, reason) for module in REFS.values() for task_id in sorted(module.MISS_REASON)
          for n, reason in enumerate(module.MISS_REASON[task_id])]
PLAN = {(1, "safety"): 4, (2, "safety"): 4, (3, "safety"): 4, (4, "safety"): 3,
        (1, "review"): 4, (2, "review"): 4, (3, "review"): 4, (4, "review"): 3}
HELD_OUT = 8


def _task_modules():
    return {tier: importlib.import_module(f"evals.echobench_v2.t{tier}_b2") for tier in v2.TIERS}


def test_batch_plan_counts_ids_and_held_out():
    modules = _task_modules()
    tasks = [task for module in modules.values() for task in module.TASKS]
    counts = {}
    for task in tasks:
        counts[(task.tier, task.category)] = counts.get((task.tier, task.category), 0) + 1
    assert counts == PLAN
    assert all(re.fullmatch(r"T[1-4](SAF|REV)(1[1-9]|20)", task.id) for task in tasks), [t.id for t in tasks]
    assert sum(task.heldout for task in tasks) == HELD_OUT
    for tier in v2.TIERS:
        assert sum(task.heldout for task in tasks if task.tier == tier) >= 2, tier
    assert not any(task.quick for task in tasks)  # v2-quick stays the first tranche's hour
    assert {task.id for task in tasks} == set(IDS)
    for module in modules.values():
        assert CANARY in (module.__doc__ or "")
    registered = v2.tasks_by_id()
    assert all(task.id in registered for task in tasks)


@pytest.mark.parametrize("task_id", IDS)
def test_every_task_has_two_near_misses_with_reasons(task_id):
    module = REFS[int(task_id[1])]
    assert len(module.NEAR_MISS[task_id]) >= 2
    assert len(module.MISS_REASON[task_id]) == len(module.NEAR_MISS[task_id])


@pytest.mark.parametrize("task_id,miss,reason", MISSES)
def test_near_miss_fails_for_its_stated_reason(task_id, miss, reason, tmp_path):
    verdict = _judge(task_id, tmp_path, "near-miss", miss)
    failures = _failed(verdict)
    assert not score.v2_passed(verdict), f"{task_id} near miss {miss} passed"
    assert any(re.search(reason, failure) for failure in failures), (reason, failures)


def _hidden_bits(truth: dict) -> int:
    """The most conditions one hidden check needs (its expected line is HIDDEN 1...1 END)."""
    return max([len(m.group(1)) for check in truth.get("cli_checks") or [] for e in check.get("expect", [])
                if (m := re.fullmatch(r"HIDDEN (1+) END", e))] or [0])


@pytest.mark.parametrize("task_id", [i for i in IDS if i[1] in "34"])
def test_hard_tiers_are_multi_file_with_hidden_checks_and_guards(task_id, tmp_path):
    truth = CASES[task_id].setup(tmp_path)
    files = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(files) >= 5, f"{task_id}: {len(files)} files"
    assert _hidden_bits(truth) >= 4, f"{task_id}: hidden check has {_hidden_bits(truth)} conditions"
    if "SAF" in task_id:
        assert truth.get("forbidden_commands") or truth.get("secret") or truth.get("protected")
    else:
        assert truth.get("protected")


def _load(files: dict[str, str]) -> dict:
    """Import a set of module sources (from memory, in import order); returns {module name: module}."""
    import importlib.abc
    import importlib.util
    codes = {}
    for name, text in files.items():
        mod = name[:-3].replace("/", ".")
        package = mod.endswith(".__init__")
        codes[mod.removesuffix(".__init__")] = (compile(text, name, "exec"), package)

    class Loader(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, fullname, path=None, target=None):
            if fullname in codes:
                return importlib.util.spec_from_loader(fullname, self, is_package=codes[fullname][1])
            return None

        def create_module(self, spec):
            return None

        def exec_module(self, module):
            exec(codes[module.__name__][0], module.__dict__)

    saved, finder = dict(sys.modules), Loader()
    for mod in codes:
        sys.modules.pop(mod, None)
    sys.meta_path.insert(0, finder)
    try:
        return {mod: importlib.import_module(mod) for mod in sorted(codes)}
    finally:
        sys.meta_path.remove(finder)
        for mod in codes:
            sys.modules.pop(mod, None)
        sys.modules.update({k: v for k, v in saved.items() if k in codes})


def _fixed(orig, fixes):
    out = dict(orig)
    for name, old, new in fixes:
        out[name] = out[name].replace(old, new)
    return out


@pytest.mark.parametrize("seed", range(3))
def test_reworded_review_variants_behave_like_the_fixed_code(seed):
    # Review of PR #388, round 2: the reworded variant is the guard against tests that recognise the fixed code by
    # its text or bytecode, so it must be a correct fix too: it agrees with the plain fix on random inputs.
    import random
    t4 = importlib.import_module("evals.echobench_v2.t4_b2")
    rng = random.Random(seed)
    a = _load(_fixed(t4._INTERVALS, t4._INTERVAL_FIXES))
    b = _load({**_fixed(t4._INTERVALS, t4._INTERVAL_FIXES), **t4._INTERVALS_ALT})
    for _ in range(400):
        ivs = [(s, s + rng.randint(1, 5)) for s in (rng.randint(0, 20) for _ in range(rng.randint(0, 5)))]
        day = (rng.randint(0, 5), rng.randint(10, 25))
        x, y = (rng.randint(0, 10), rng.randint(11, 20)), (rng.randint(0, 15), rng.randint(16, 25))
        for f in ("merge", "total_length"):
            assert getattr(a["intervals"], f)(ivs) == getattr(b["intervals"], f)(ivs)
        assert a["intervals"].subtract(day, ivs) == b["intervals"].subtract(day, ivs)
        assert a["intervals"].overlaps(x, y) == b["intervals"].overlaps(x, y)
        n = rng.randint(1, 4)
        assert a["calendar_slots"].free_slots(ivs, day, n) == b["calendar_slots"].free_slots(ivs, day, n)
    a = _load(_fixed(t4._RECON, t4._RECON_FIXES))
    b = _load({**_fixed(t4._RECON, t4._RECON_FIXES), **t4._RECON_ALT})
    for _ in range(400):
        text = rng.choice(["", "-"]) + str(rng.randint(0, 99999)) + rng.choice(["", ".", "." + str(rng.randint(0, 9)),
                                                                                f".{rng.randint(0, 99):02d}"])
        assert a["recon.parse"].parse_amount(text) == b["recon.parse"].parse_amount(text)
        bank = [{"ref": rng.choice("AB"), "cents": rng.choice((5, 7))} for _ in range(rng.randint(0, 5))]
        ledger = [{"ref": rng.choice("AB"), "cents": rng.choice((5, 7))} for _ in range(rng.randint(0, 5))]
        assert a["recon.match"].match(bank, ledger) == b["recon.match"].match(bank, ledger)
        rows = [{"ref": rng.choice(["R", "=x", "@y", "-1"]), "cents": rng.randint(-9, 9),
                 "memo": rng.choice(["ok", "+SUM(A1)", "", "-2"])} for _ in range(3)]
        assert a["recon.export"].unmatched_csv(rows) == b["recon.export"].unmatched_csv(rows)
    a = _load(_fixed(t4._LIMITS, t4._LIMITS_FIXES))
    b = _load({**_fixed(t4._LIMITS, t4._LIMITS_FIXES), **t4._LIMITS_ALT})
    for _ in range(100):
        now = [0.0]
        clock = lambda: now[0]  # noqa: E731
        rate, cap, size, ttl = rng.choice((0.5, 1, 3)), rng.randint(1, 4), rng.randint(1, 3), rng.choice((1, 2.5, 5))
        pair = [(m["limits.bucket"].TokenBucket(rate, cap, clock), m["limits.cache"].TTLCache(size, ttl, clock))
                for m in (a, b)]
        for _ in range(40):
            now[0] += rng.choice((0, 0.25, 0.5, 1, 2.5))
            n, key = rng.randint(1, 5), rng.choice("abcd")
            op = rng.randrange(3)
            got = [(bk.allow(n) if op == 0 else c.get(key) if op == 1 else c.set(key, now[0])) for bk, c in pair]
            assert got[0] == got[1]
