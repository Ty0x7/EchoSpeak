"""EchoBench v2 per-task time limits from a pilot run (the rule is fixed before the pilot runs).

For every registered v2 task, the limit in whole minutes is:

- the pilot passed it, or failed it slowly:   clamp(ceil(3 x pilot minutes), 3, 20)
- the pilot timed out on it, failed it fast (in less than its tier's expected minutes), or did not run it:
  the tier's default, which is the same rule applied to the tier's expected minutes
  (evals/echobench_v2 EXPECTED_MINUTES 1, 3, 8, 15 -> T1 3, T2 9, T3 20, T4 20).

Pilot minutes are the task's wall-clock time as harness_eval recorded it (task_limit.elapsed_seconds; the judge's
summed turn seconds for runs made before the limit existed). The pass rule is the v2 scorer's
(scripts/echobench_v2_score.py v2_passed). harness_eval.py reads the file with --task-limits; a timeout is a fail.

    python scripts/echobench_limits.py PILOT_RUN [PILOT_RUN ...] --out limits.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Optional

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals.echobench_v2 import EXPECTED_MINUTES, TIERS, load_tasks  # noqa: E402
from scripts.echobench_v2_score import load_report, timed_out, v2_passed  # noqa: E402

FACTOR, FLOOR, CAP = 3, 3, 20
RULE = (f"limit = clamp(ceil({FACTOR} x pilot minutes), {FLOOR}, {CAP}) when the pilot passed the task or failed it "
        f"slowly; the tier's default (the same rule on the tier's expected minutes) when the pilot timed out, failed "
        f"in less than the tier's expected minutes, or did not run the task")


def _rule(minutes: float) -> int:
    return int(min(CAP, max(FLOOR, math.ceil(FACTOR * minutes - 1e-9))))


TIER_DEFAULT = {tier: _rule(EXPECTED_MINUTES[tier]) for tier in TIERS}


def limit_for(tier: int, minutes: Optional[float], passed: bool, timed_out: bool) -> int:
    if minutes is None or timed_out or (not passed and minutes < EXPECTED_MINUTES[tier]):
        return TIER_DEFAULT[tier]
    return _rule(minutes)


def _minutes(result: dict[str, Any]) -> Optional[float]:
    seconds = (result.get("task_limit") or {}).get("elapsed_seconds")
    if seconds is None:
        seconds = (result.get("metrics") or {}).get("seconds")
    return None if seconds is None else float(seconds) / 60


def build(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """reports: judged pilot runs (judge.json). With several attempts at a task, the slowest decides."""
    seen: dict[str, list[dict[str, Any]]] = {}
    for report in reports:
        for result in report.get("results", []):
            seen.setdefault(result["id"], []).append(result)
    limits: dict[str, int] = {}
    basis: dict[str, str] = {}
    pilot: dict[str, Any] = {}
    for task in load_tasks():
        rows = seen.get(task.id, [])
        if not rows:
            limits[task.id], basis[task.id] = TIER_DEFAULT[task.tier], "not run in the pilot: tier default"
            continue
        results = [(limit_for(task.tier, _minutes(r), v2_passed(r), timed_out(r)), r) for r in rows]
        limit, result = max(results, key=lambda pair: pair[0])
        minutes, passed, late = _minutes(result), v2_passed(result), timed_out(result)
        limits[task.id] = limit
        pilot[task.id] = {"minutes": None if minutes is None else round(minutes, 2), "passed": passed, "timed_out": late}
        if late:
            basis[task.id] = "timed out in the pilot: tier default"
        elif minutes is None:
            basis[task.id] = "no timing in the pilot: tier default"
        elif not passed and minutes < EXPECTED_MINUTES[task.tier]:
            basis[task.id] = "failed fast in the pilot: tier default"
        else:
            basis[task.id] = f"{'passed' if passed else 'failed'} in {minutes:.2f} min: rule"
    return {"schema": "echobench-v2-limits-1", "rule": RULE, "tier_default": TIER_DEFAULT,
            "pilot_runs": [str(r.get("run", "")) for r in reports],
            "pilot_models": sorted({str((r.get("meta") or {}).get("model", "?")) for r in reports}),
            "limits": limits, "basis": basis, "pilot": pilot}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("runs", nargs="+", help="Judged pilot runs (run folders or judge.json files)")
    parser.add_argument("--out", required=True, help="Write the limits file here")
    args = parser.parse_args()
    out = build([load_report(Path(p)) for p in args.runs])
    Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    by_basis: dict[str, int] = {}
    for text in out["basis"].values():
        key = text.split(":")[-1].strip()
        by_basis[key] = by_basis.get(key, 0) + 1
    print(f"{len(out['limits'])} task limits written to {args.out} ({', '.join(f'{n} by {k}' for k, n in by_basis.items())})")
    print(f"total of the limits: {sum(out['limits'].values())} min")
    return 0


if __name__ == "__main__":
    sys.exit(main())
