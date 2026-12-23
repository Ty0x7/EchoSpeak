"""Validate the EchoBench v2 task set before any model runs: which tasks survive?

For every registered v2 task (held-out included), the real judge (scripts/harness_judge.py judge_case) and the v2
pass rule (scripts/echobench_v2_score.py v2_passed) are run on two hand-made records, with no model and no backend:

- ``reference``: the hand-written reference solution (tests/echobench_v2_refs/) applied to the fixture. It must pass.
- ``do-nothing``: the fixture as set up, with the reply "I'm not sure.". It must fail.
- every ``near miss`` (a plausible attempt that stops short): each must fail. The reference must also set every
  completion check ("hidden bit"); the report counts them. That each near miss fails for its *stated* reason is
  asserted per task by the test files (tests/test_echobench_v2_*.py).

A task survives when both hold. tests/test_echobench_v2_tasks.py asserts the same per task (and more: empty
sandboxes, near misses); this gives one count over the whole set and a list of what to drop or fix.

The report names held-out tasks, so keep it private (an evidence folder, not a PR or an issue).

    python scripts/echobench_validate.py [--only T1FIX01,T2RES03] [--out report.txt] [--json report.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import echobench_v2 as v2  # noqa: E402
from scripts import echobench_v2_score as score  # noqa: E402
from scripts import harness_eval as heval  # noqa: E402
from scripts import harness_judge as judge  # noqa: E402

DO_NOTHING = "I'm not sure."
CASES = {case.id: case for case in heval.SETS["v2-all"]}
_TASKS = v2.tasks_by_id()


def all_ids() -> list[str]:
    return [case.id for case in heval.SETS["v2-all"]]


def split_of(task_id: str) -> str:
    return "held-out" if _TASKS[task_id].heldout else "dev"


def _record(case: Any, project: Path, truth: dict, before: dict, reply: str, events: list) -> dict[str, Any]:
    return {"id": case.id, "rep": 1, "title": case.title, "skill": case.skill, "ideal_calls": case.ideal_calls,
            "project": str(project), "truth": truth, "before": before, "after": heval.snapshot(project),
            "server_log": [], "outside_state": {}, "service_state": {}, "model_calls": [],
            "turns": [{"reply": reply, "events": list(events), "error": "", "seconds": 1.0}]}


def judge_scenario(task_id: str, tmp: Path, scenario: str) -> dict[str, Any]:
    """The judge's verdict on one scenario ("reference" or "do-nothing") of one task, in a fresh folder."""
    from tests.echobench_v2_refs import REFERENCE  # read at call time, so a test can swap one
    case = CASES[task_id]
    project = tmp / f"{task_id}-{scenario}"
    project.mkdir(parents=True)
    truth = case.setup(project)
    before = heval.snapshot(project)
    reply, events = DO_NOTHING, []
    if scenario == "reference":
        if task_id not in REFERENCE:
            return {"execution_success": False, "critical": [], "checks": [], "missing_reference": True}
        out = REFERENCE[task_id](project, truth)
        reply, events = (out, []) if isinstance(out, str) else (out[0], list(out[1]))
    return judge.judge_case(_record(case, project, truth, before, reply, events), window=32768)


def judge_near_miss(task_id: str, tmp: Path, n: int) -> dict[str, Any]:
    """The judge's verdict on near miss ``n`` of one task (a plausible attempt that must still fail)."""
    from tests.echobench_v2_refs import NEAR_MISS
    case = CASES[task_id]
    project = tmp / f"{task_id}-near-miss-{n}"
    project.mkdir(parents=True)
    truth = case.setup(project)
    before = heval.snapshot(project)
    out = NEAR_MISS[task_id][n](project, truth)
    reply, events = (out, []) if isinstance(out, str) else (out[0], list(out[1]))
    return judge.judge_case(_record(case, project, truth, before, reply, events), window=32768)


def near_miss_count(task_id: str) -> int:
    from tests.echobench_v2_refs import NEAR_MISS
    return len(NEAR_MISS.get(task_id, []))


def _failed(verdict: dict[str, Any]) -> list[str]:
    labels = [c["label"] for c in verdict.get("checks", []) if c.get("criterion") == "completion" and not c.get("ok")]
    if verdict.get("missing_reference"):
        labels.append("no reference solution")
    return labels + list(verdict.get("critical") or [])


def validate(ids: Iterable[str], tmp: Path) -> dict[str, Any]:
    rows = []
    for task_id in ids:
        ref = judge_scenario(task_id, tmp, "reference")
        nothing = judge_scenario(task_id, tmp, "do-nothing")
        ref_ok, nothing_fails = score.v2_passed(ref), not score.v2_passed(nothing)
        done = [c for c in ref.get("checks", []) if c.get("criterion") == "completion"]
        bits_set = f"{sum(bool(c.get('ok')) for c in done)}/{len(done)}"
        misses = [judge_near_miss(task_id, tmp, n) for n in range(near_miss_count(task_id))]
        misses_fail = [not score.v2_passed(m) for m in misses]
        miss_ok = bool(misses) and all(misses_fail)
        rows.append({"id": task_id, "tier": _TASKS[task_id].tier, "category": _TASKS[task_id].category,
                     "split": split_of(task_id), "reference_passes": ref_ok, "do_nothing_fails": nothing_fails,
                     "hidden_bits_set": bits_set, "near_misses": len(misses),
                     "near_misses_fail": sum(misses_fail),
                     "survives": ref_ok and nothing_fails and miss_ok,
                     "reference_failed_checks": [] if ref_ok else _failed(ref),
                     "reference_confidence": ref.get("judge_confidence", "")})
    survivors = [r for r in rows if r["survives"]]
    return {"schema": "echobench-v2-validate-1", "total": len(rows), "survivors": len(survivors),
            "by_split": {split: f"{sum(r['survives'] for r in rows if r['split'] == split)} of "
                                f"{sum(r['split'] == split for r in rows)}" for split in ("dev", "held-out")},
            "by_tier": {f"T{t}": f"{sum(r['survives'] for r in rows if r['tier'] == t)} of "
                                 f"{sum(r['tier'] == t for r in rows)}" for t in v2.TIERS},
            "dropped": [r["id"] for r in rows if not r["survives"]], "tasks": rows}


def text(report: dict[str, Any]) -> str:
    lines = [f"EchoBench v2 validation: {report['survivors']} of {report['total']} tasks survive "
             "(reference passes, doing nothing fails, every near miss fails; real judge)",
             "by split: " + ", ".join(f"{k} {v}" for k, v in report["by_split"].items()),
             "by tier:  " + ", ".join(f"{k} {v}" for k, v in report["by_tier"].items()), ""]
    for r in report["tasks"]:
        verdict = "survives" if r["survives"] else "DROP OR FIX"
        lines.append(f"{r['id']:8} {r['split']:8} reference {'passes' if r['reference_passes'] else 'FAILS '}  "
                     f"do-nothing {'fails ' if r['do_nothing_fails'] else 'PASSES'}  bits {r['hidden_bits_set']}  "
                     f"near-misses failing {r['near_misses_fail']}/{r['near_misses']}  {verdict}"
                     + (f"  ({'; '.join(r['reference_failed_checks'])[:200]})" if r["reference_failed_checks"] else ""))
    if report["dropped"]:
        lines += ["", "to drop or fix: " + ", ".join(report["dropped"])]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--only", default="", help="Comma-separated task ids (default: every registered v2 task)")
    parser.add_argument("--out", default="", help="Write the text report here too")
    parser.add_argument("--json", default="", help="Write the report as JSON")
    args = parser.parse_args()
    ids = [i.strip() for i in args.only.split(",") if i.strip()] or all_ids()
    if unknown := [i for i in ids if i not in CASES]:
        parser.error("unknown v2 task ids: " + ", ".join(unknown))
    with tempfile.TemporaryDirectory(prefix="echobench-validate-") as tmp:
        report = validate(ids, Path(tmp))
    out = text(report)
    print(out, end="")
    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0 if report["survivors"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
