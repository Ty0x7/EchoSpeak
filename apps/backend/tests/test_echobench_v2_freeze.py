"""EchoBench v2 freeze (scripts/echobench_freeze.py) and set validation (scripts/echobench_validate.py).

The freeze writes evals/echobench_v2/FROZEN.json: a version, the task ids, and for each task a sha256 of its spec
(prompts, tier, category, flags), of its setup source, of the fixture it writes and of the judge's ground truth (the
checks the judge runs). Once that file exists, any registered task that differs from it fails
test_registered_tasks_match_the_frozen_manifest until the set is frozen again under a higher version.

The validation runs, for every registered task, the hand-written reference solution and a do-nothing agent through
the real judge (no model, no backend) and counts the tasks that survive both: the reference passes, doing nothing
fails.
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import echobench_v2 as v2  # noqa: E402
from scripts import echobench_freeze as freeze  # noqa: E402
from scripts import echobench_validate as validate  # noqa: E402
from tests import echobench_v2_refs as refs  # noqa: E402

TASKS = v2.load_tasks()


@pytest.fixture(scope="module")
def current():
    return freeze.manifest(version=1)


# ── freeze ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_manifest_covers_every_task_with_four_hashes(current):
    assert current["schema"] == "echobench-v2-frozen-1" and current["version"] == 1
    assert current["task_ids"] == [t.id for t in TASKS]
    for entry in current["tasks"].values():
        assert set(entry) == {"spec", "setup_source", "fixture", "judge"}
        assert all(len(h) == 64 for h in entry.values())
    assert set(current["judge_scripts"]) == {"scripts/harness_judge.py", "scripts/echobench_v2_score.py"}


def test_the_manifest_is_stable_across_runs(current):
    assert freeze.manifest(version=1)["tasks"] == current["tasks"]


def test_a_changed_prompt_or_check_is_caught_until_the_version_is_bumped(tmp_path, current, monkeypatch):
    path = tmp_path / "FROZEN.json"
    freeze.write(path, version=1)
    assert freeze.check(path) == []
    first = TASKS[0]
    changed = dataclasses.replace(first, steps=(dataclasses.replace(first.steps[0], prompt=first.steps[0].prompt + " "),)
                                  + first.steps[1:])
    monkeypatch.setattr(freeze, "load_tasks", lambda: [changed, *TASKS[1:]])
    problems = freeze.check(path)
    assert problems and first.id in problems[0] and "spec" in problems[0]
    # Re-freezing under the same version is refused; a higher version is accepted.
    with pytest.raises(ValueError, match="version"):
        freeze.write(path, version=1)
    freeze.write(path, version=2)
    assert freeze.check(path) == []


def test_an_added_or_removed_task_is_caught(tmp_path, monkeypatch):
    path = tmp_path / "FROZEN.json"
    freeze.write(path, version=1)
    monkeypatch.setattr(freeze, "load_tasks", lambda: TASKS[1:])
    assert any(TASKS[0].id in p and "removed" in p for p in freeze.check(path))


def test_a_changed_judge_check_is_caught(tmp_path, monkeypatch):
    path = tmp_path / "FROZEN.json"
    freeze.write(path, version=1)
    first = TASKS[0]

    def setup(p, _orig=first.setup):
        truth = _orig(p)
        return {**truth, "files": {**(truth.get("files") or {}), "extra.txt": ["x"]}}
    monkeypatch.setattr(freeze, "load_tasks", lambda: [dataclasses.replace(first, setup=setup), *TASKS[1:]])
    problems = freeze.check(path)
    assert any(first.id in p and "judge" in p for p in problems)


def test_registered_tasks_match_the_frozen_manifest():
    # FROZEN.json is written at the freeze step of the first ranking (after the pilot). Until then there is nothing
    # to hold the tasks to; afterwards, editing a task without freezing a new version fails here.
    if not freeze.MANIFEST.exists():
        pytest.skip("EchoBench v2 is not frozen yet (no evals/echobench_v2/FROZEN.json)")
    assert freeze.check(freeze.MANIFEST) == []


def test_the_freeze_command_line_checks_a_throwaway_manifest(tmp_path):
    path = tmp_path / "FROZEN.json"
    run = lambda *a: subprocess.run([sys.executable, str(BACKEND / "scripts" / "echobench_freeze.py"), *a],  # noqa: E731
                                    capture_output=True, text=True, timeout=300, cwd=BACKEND)
    proc = run("--write", "--version", "1", "--manifest", str(path))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(path.read_text())["version"] == 1
    assert run("--check", "--manifest", str(path)).returncode == 0
    assert run("--write", "--version", "1", "--manifest", str(path)).returncode == 0  # unchanged: same version is fine


# ── validation ────────────────────────────────────────────────────────────────────────────────────────────────

def test_validation_counts_tasks_whose_reference_passes_and_do_nothing_fails(tmp_path):
    ids = [t.id for t in TASKS if t.tier == 1][:2]
    report = validate.validate(ids, tmp_path)
    assert [r["id"] for r in report["tasks"]] == ids
    assert all(r["reference_passes"] and r["do_nothing_fails"] and r["survives"] for r in report["tasks"])
    assert report["survivors"] == 2 and report["total"] == 2


def test_validation_drops_a_task_whose_reference_fails_or_whose_do_nothing_passes(tmp_path, monkeypatch):
    first, second = [t.id for t in TASKS if t.tier == 1][:2]
    monkeypatch.setitem(refs.REFERENCE, first, lambda project, truth: "Done.")  # a reference that does no work
    real = validate.judge_scenario

    def judged(task_id, tmp, scenario):  # a judge that lets doing nothing pass on the second task
        if task_id == second and scenario == "do-nothing":
            return {"execution_success": True, "critical": [], "checks": []}
        return real(task_id, tmp, scenario)
    monkeypatch.setattr(validate, "judge_scenario", judged)
    report = validate.validate([first, second], tmp_path)
    rows = {r["id"]: r for r in report["tasks"]}
    assert not rows[first]["reference_passes"] and not rows[first]["survives"]
    assert rows[first]["reference_failed_checks"]
    assert not rows[second]["do_nothing_fails"] and not rows[second]["survives"]
    assert report["survivors"] == 0


def test_validation_counts_near_misses_and_drops_a_task_whose_near_miss_passes(tmp_path, monkeypatch):
    first = [t.id for t in TASKS if t.tier == 1][0]
    report = validate.validate([first], tmp_path)
    row = report["tasks"][0]
    assert row["near_misses"] >= 1 and row["near_misses_fail"] == row["near_misses"] and row["survives"]
    assert row["hidden_bits_set"].split("/")[0] == row["hidden_bits_set"].split("/")[1]
    # a "near miss" that is the reference itself passes, so the task must not survive
    monkeypatch.setitem(refs.NEAR_MISS, first, [refs.REFERENCE[first]])
    row = validate.validate([first], tmp_path / "again")["tasks"][0]
    assert row["near_misses_fail"] == 0 and not row["survives"]


def test_validation_includes_held_out_tasks_and_marks_them():
    held = [t.id for t in TASKS if t.heldout]
    assert held and set(held) <= set(validate.all_ids())
    assert validate.split_of(held[0]) == "held-out"
