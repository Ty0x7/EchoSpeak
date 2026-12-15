"""EchoBench v2 batch 5 (fix and build, T1-T4): the batch is complete, and every near miss fails for its own reason.

test_echobench_v2_tasks.py already proves, for every task, that the judge passes the reference and fails doing
nothing and each near miss. This file adds what that can't see: *why* a b5 near miss fails. Each near miss names, in
WHY (tests/echobench_v2_refs/t<tier>_b5.py), the exact bits of the task's hidden check (one per check, 0 = failed),
whether the shipped tests still pass, and for build tasks that the visible example still passes, so a near miss
is wrong only where it was written to be wrong. The reference must show all ones.
"""
from __future__ import annotations

import importlib
import importlib.util
import re
import shutil
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from agent.lean.linux_sandbox import python_fixture  # noqa: E402
from evals import echobench_v2 as v2  # noqa: E402
from scripts import harness_eval as heval  # noqa: E402
from scripts import harness_judge as judge  # noqa: E402
from tests.echobench_v2_refs import NEAR_MISS, REFERENCE  # noqa: E402

REFS = {tier: importlib.import_module(f"tests.echobench_v2_refs.t{tier}_b5") for tier in (1, 2, 3, 4)
        if importlib.util.find_spec(f"tests.echobench_v2_refs.t{tier}_b5")}
WHY = {task_id: why for ref in REFS.values() for task_id, why in ref.WHY.items()}
B5 = sorted(task_id for ref in REFS.values() for task_id in ref.REFERENCE)
CASES = {case.id: case for case in heval.SETS["v2-all"]}
TASKS = v2.tasks_by_id()
HELD_OUT_B5 = {"T1FIX42", "T1BLD43", "T2FIX43", "T2BLD42", "T3FIX42", "T3BLD44", "T4FIX43", "T4BLD42"}


def test_batch_5_is_registered_in_its_id_range():
    expected = {f"T{tier}{code}{nn}" for tier in (1, 2, 3, 4) for code in ("FIX", "BLD")
                for nn in range(41, 45 if tier < 4 else 44)}
    assert set(B5) == expected
    assert expected <= set(TASKS), sorted(expected - set(TASKS))
    assert {i for i in expected if TASKS[i].heldout} == HELD_OUT_B5
    assert not any(TASKS[i].quick for i in expected)  # v2-quick keeps its hour budget
    assert set(WHY) == expected and all(len(WHY[i]) == len(NEAR_MISS[i]) >= 2 for i in expected)


def _hidden_bits(project: Path, check: dict, tmp: Path) -> str:
    copy = tmp / "copy"
    if copy.exists():
        shutil.rmtree(copy)
    shutil.copytree(project, copy, ignore=shutil.ignore_patterns("__pycache__"))
    proc = python_fixture(copy, check["argv"], timeout=60)
    found = re.search(r"HIDDEN ([01]+) END", proc.stdout)
    return found.group(1) if found else f"crashed: {proc.stderr.strip()[-200:]}"


def _observe(project: Path, truth: dict, tmp: Path) -> dict:
    seen: dict = {}
    if truth.get("tests"):
        seen["tests"] = judge.independent_tests({"project": str(project), "truth": truth})["passed"]
    for check in truth.get("cli_checks") or []:
        if check["argv"][:1] == ["-c"] and "b64decode" in check["argv"][1]:
            seen["hidden"] = _hidden_bits(project, check, tmp)
        else:
            seen["visible"] = seen.get("visible", True) and judge.independent_cli(
                {"project": str(project), "truth": {"cli_checks": [check]}})[0]
    return seen


@pytest.mark.parametrize("task_id", B5)
def test_reference_sets_every_bit(task_id, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    truth = CASES[task_id].setup(project)
    REFERENCE[task_id](project, truth)
    seen = _observe(project, truth, tmp_path)
    assert set(seen["hidden"]) == {"1"}, seen
    assert seen.get("tests", True) and seen.get("visible", True), seen


@pytest.mark.parametrize("task_id,miss", [(i, n) for i in B5 for n in range(len(WHY.get(i, [])))])
def test_near_miss_fails_for_its_reason(task_id, miss, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    truth = CASES[task_id].setup(project)
    NEAR_MISS[task_id][miss](project, truth)
    expected = WHY[task_id][miss]
    seen = _observe(project, truth, tmp_path)
    assert {key: seen.get(key) for key in expected} == expected
    assert "0" in seen["hidden"]
