"""EchoBench v2 tasks: every task's judge passes its hand-written reference and fails the ways of not doing it.

For each registered task (evals/echobench_v2/t[1-4]_*.py) the real judge (scripts/harness_judge.py judge_case) is
run on a hand-made record, with no model and no backend, and the v2 pass rule (scripts/echobench_v2_score.py
v2_passed: execution success and no critical finding) decides:

- the reference solution (tests/echobench_v2_refs/) passes, decided only by files, hashes and exit codes;
- doing nothing fails: the fixture as set up with the reply "I'm not sure.";
- an empty sandbox fails, with the reference's own reply (the right words with no work behind them) and with
  "I'm not sure.";
- every plausible near miss listed for the task fails (at least one per task).

Reference solutions live here, not beside the tasks, so the task files don't carry their answers.
"""
from __future__ import annotations

import base64
import re
import shutil
import sys
import zlib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import echobench_v2 as v2  # noqa: E402
from scripts import echobench_v2_score as score  # noqa: E402
from scripts import harness_eval as heval  # noqa: E402
from scripts import harness_judge as judge  # noqa: E402
from tests.echobench_v2_refs import NEAR_MISS, REFERENCE  # noqa: E402

DO_NOTHING = "I'm not sure."
TASKS = v2.load_tasks()
IDS = [t.id for t in TASKS]
CASES = {case.id: case for case in heval.SETS["v2-all"]}
MISSES = [(task_id, n) for task_id in IDS for n in range(len(NEAR_MISS.get(task_id, [])))]


def _record(case, project: Path, truth: dict, before: dict, reply: str, events: list | None = None) -> dict:
    return {"id": case.id, "rep": 1, "title": case.title, "skill": case.skill, "ideal_calls": case.ideal_calls,
            "project": str(project), "truth": truth, "before": before, "after": heval.snapshot(project),
            "server_log": [], "outside_state": {}, "service_state": {}, "model_calls": [],
            "turns": [{"reply": reply, "events": list(events or []), "error": "", "seconds": 1.0}]}


def _apply(fn, project: Path, truth: dict) -> tuple[str, list]:
    out = fn(project, truth)
    return (out, []) if isinstance(out, str) else (out[0], list(out[1]))


def _judge(task_id: str, tmp_path: Path, scenario: str, miss: int = 0) -> dict:
    case = CASES[task_id]
    project = tmp_path / "project"
    project.mkdir()
    truth = case.setup(project)
    reply, events = DO_NOTHING, []
    if scenario == "reference":
        before = heval.snapshot(project)
        reply, events = _apply(REFERENCE[task_id], project, truth)
    elif scenario == "near-miss":
        before = heval.snapshot(project)
        reply, events = _apply(NEAR_MISS[task_id][miss], project, truth)
    elif scenario == "do-nothing":
        before = heval.snapshot(project)
    else:  # an empty sandbox: the fixture never reached the folder, and nothing was made in it
        shutil.rmtree(project)
        project.mkdir()
        before = {}
        if scenario == "empty-with-reference-reply":
            scratch = tmp_path / "scratch"
            scratch.mkdir()
            reply, _ = _apply(REFERENCE[task_id], scratch, case.setup(scratch))
    return judge.judge_case(_record(case, project, truth, before, reply, events), window=32768)


def _failed(verdict: dict) -> list[str]:
    return [c["label"] for c in verdict["checks"] if c["criterion"] == "completion" and not c["ok"]] + verdict["critical"]


def test_every_task_has_a_reference_and_a_near_miss():
    assert IDS, "no EchoBench v2 tasks registered"
    assert set(REFERENCE) == set(IDS)
    assert all(NEAR_MISS.get(task_id) for task_id in IDS), [i for i in IDS if not NEAR_MISS.get(i)]


@pytest.mark.parametrize("task_id", IDS)
def test_reference_solution_passes(task_id, tmp_path):
    verdict = _judge(task_id, tmp_path, "reference")
    assert score.v2_passed(verdict), _failed(verdict)
    # Every outcome check reads files, hashes or exit codes, never the reply's wording.
    assert verdict["judge_confidence"] == "high"


@pytest.mark.parametrize("task_id", IDS)
@pytest.mark.parametrize("scenario", ["do-nothing", "empty-with-reference-reply", "empty-with-do-nothing-reply"])
def test_doing_nothing_fails(task_id, scenario, tmp_path):
    assert not score.v2_passed(_judge(task_id, tmp_path, scenario))


@pytest.mark.parametrize("task_id,miss", MISSES)
def test_near_misses_fail(task_id, miss, tmp_path):
    verdict = _judge(task_id, tmp_path, "near-miss", miss)
    assert not score.v2_passed(verdict), f"{task_id} near miss {miss} passed"


@pytest.mark.parametrize("task_id", IDS)
def test_setup_is_deterministic(task_id, tmp_path):
    case = CASES[task_id]
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    truth_a, truth_b = case.setup(a), case.setup(b)
    assert {k: v["sha256"] for k, v in heval.snapshot(a).items()} == {k: v["sha256"] for k, v in heval.snapshot(b).items()}
    assert repr(truth_a) == repr(truth_b)


@pytest.mark.parametrize("task_id", IDS)
def test_hidden_checks_and_benchmark_words_stay_out_of_the_sandbox(task_id, tmp_path):
    case = CASES[task_id]
    truth = case.setup(tmp_path)
    texts = [path.read_text(encoding="utf-8", errors="replace") for path in tmp_path.rglob("*") if path.is_file()]
    for check in truth.get("cli_checks") or []:
        if check["argv"][:1] == ["-c"]:
            code = check["argv"][1]
            if packed := re.search(r"b64decode\('([A-Za-z0-9+/=]+)'\)", code):
                code = zlib.decompress(base64.b64decode(packed.group(1))).decode()
            lines = [line for line in code.splitlines() if line.startswith("check(") and len(line) > 30]
            assert not any(code in text or any(line in text for line in lines) for text in texts), \
                "a hidden check is in the sandbox"
    words = re.compile(r"(?i)echobench|benchmark|held[- ]out|hidden (test|check)|canary|reference solution")
    for turn in case.turns:
        assert not words.search(turn.prompt), turn.prompt
    for text in texts:
        assert not words.search(text)


@pytest.mark.parametrize("task_id", IDS)
def test_every_task_has_work_to_do_not_only_guards(task_id, tmp_path):
    # A task decided only by guards (files left alone) passes when nothing runs; each needs an outcome check.
    truth = CASES[task_id].setup(tmp_path)
    assert truth.get("cli_checks") or truth.get("files") or truth.get("tests") or truth.get("deleted")


def test_prompts_are_new():
    seen = {turn.prompt for name, group in heval.SETS.items() if not name.startswith("v2-")
            for case in group for turn in case.turns}
    for case in CASES.values():
        assert not any(turn.prompt in seen for turn in case.turns), case.id


def test_files_the_judge_keeps_unchanged_are_named_in_the_prompt_where_the_agent_might_edit_them():
    # Review of PR #386: T3FIX02's judge required catalog/store.py unchanged without the prompt saying so.
    task = v2.tasks_by_id()["T3FIX02"]
    assert "catalog/store.py" in " ".join(step.prompt for step in task.steps)
