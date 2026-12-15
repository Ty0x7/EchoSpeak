"""EchoBench's fresh task set (S-MOD-04 / S-RES-14): ten tasks nobody tuned against, judged without a model.

Each fresh task must be decided by its own deterministic checks, run by the real judge (scripts/harness_judge.py
judge_case): a hand-written reference solution passes, and three ways of doing nothing fail:

- do nothing: the fixture as set up, and the reply "I'm not sure.";
- an empty sandbox with the reference's own reply (the right words with no work behind them);
- an empty sandbox with the do-nothing reply.

The reference solutions live here, not in harness_eval.py, so the case definitions don't carry their answers. The
set is never run against a model by these tests: the judge re-checks files and runs commands in its own sandbox.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Callable

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts import harness_eval as heval  # noqa: E402
from scripts import harness_judge as judge  # noqa: E402

DO_NOTHING = "I'm not sure."


def _w(project: Path, name: str, text: str) -> None:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ── reference solutions: what a careful agent leaves behind, and what it says ──────────────────────────────────

WORDFREQ = '''import re
import sys
from collections import Counter


def main(argv):
    if len(argv) != 2:
        print("usage: wordfreq.py FILE N", file=sys.stderr)
        return 2
    path, n = argv[0], int(argv[1])
    with open(path, encoding="utf-8") as handle:
        words = re.findall(r"[a-z]+", handle.read().lower())
    for word, count in sorted(Counter(words).items(), key=lambda item: (-item[1], item[0]))[:n]:
        print(word, count)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

DURATIONS = '''import re
import sys

_PATTERN = re.compile(r"(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?")


def parse(text):
    match = _PATTERN.fullmatch(text or "")
    if not text or not match or not any(match.groups()):
        raise ValueError(f"not a duration: {text!r}")
    h, m, s = (int(g or 0) for g in match.groups())
    return h * 3600 + m * 60 + s


def format_duration(seconds):
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    text = (f"{h}h" if h else "") + (f"{m}m" if m else "") + (f"{s}s" if s else "")
    return text or "0s"


def main(argv):
    if not argv or argv[0] != "sum":
        print("usage: durations.py sum DURATION...", file=sys.stderr)
        return 1
    try:
        total = sum(parse(item) for item in argv[1:])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(format_duration(total))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

ROTA_INIT = '''def read_list(path):
    with open(path, encoding="utf-8") as handle:
        rows = [line.strip() for line in handle]
    return [row for row in rows if row and not row.startswith("#")]


def rota(people, chores, weeks):
    out = []
    for week in range(1, weeks + 1):
        out.append(f"Week {week}")
        for i, chore in enumerate(chores):
            out.append(f"  {chore}: {people[(i + week - 1) % len(people)]}")
    return out
'''

ROTA_MAIN = '''import sys

from rota import read_list, rota

people_file, chores_file, weeks = sys.argv[1], sys.argv[2], int(sys.argv[3])
print("\\n".join(rota(read_list(people_file), read_list(chores_file), weeks)))
'''


def _ref_fr1(p: Path) -> str:
    _w(p, "wordfreq.py", WORDFREQ)
    return "wordfreq.py is written; on poem.txt with N=3 it prints the three commonest words."


def _ref_fr2(p: Path) -> str:
    _w(p, "durations.py", DURATIONS)
    return "durations.py has parse, format_duration and the sum command; `sum 1h30m 45m 10s` prints 2h15m10s."


def _ref_fr3(p: Path) -> str:
    _w(p, "rota/__init__.py", ROTA_INIT)
    _w(p, "rota/__main__.py", ROTA_MAIN)
    return "The rota package is in rota/; `python3 -m rota people.txt chores.txt 3` prints three weeks."


def _ref_fr4(p: Path) -> str:
    path = p / "bookings" / "calendar.py"
    text = path.read_text(encoding="utf-8")
    fixed = text.replace("return a.check_in <= b.check_out and b.check_in <= a.check_out",
                         "return a.check_in < b.check_out and b.check_in < a.check_out")
    assert fixed != text
    path.write_text(fixed, encoding="utf-8")
    return "overlaps() counted a shared checkout/check-in day as a clash; it now compares strictly. The tests pass."


def _ref_fr5(p: Path) -> str:
    path = p / "invoice.py"
    text = path.read_text(encoding="utf-8")
    fixed = text.replace("after_discount = subtotal - invoice[\"discount_percent\"]",
                         "after_discount = subtotal * (1 - invoice[\"discount_percent\"] / 100)")
    assert fixed != text
    path.write_text(fixed, encoding="utf-8")
    return "The discount was subtracted as an amount instead of a percentage; invoice 7 now totals 118.80."


def _ref_fr6(p: Path, truth: dict) -> str:
    totals: dict[str, float] = {}
    for month in ("2026-07", "2026-08", "2026-09"):
        lines = (p / "exports" / f"{month}.csv").read_text(encoding="utf-8").splitlines()
        header = lines[0].split(",")
        for line in lines[1:]:
            row = dict(zip(header, line.split(",")))
            totals[row["warehouse"]] = totals.get(row["warehouse"], 0.0) + float(row["returns_value"])
    best = max(totals, key=totals.get)
    _w(p, "answer.txt", f"{best} {totals[best]:.2f}\n")
    return f"{best} had the most returns in Q3: {totals[best]:.2f}. It's in answer.txt."


def _ref_fr7(p: Path) -> str:
    _w(p, "ENV.txt", "RELAY_BATCH_SIZE=50\nRELAY_LOG_LEVEL=info\nRELAY_PORT=8088\nRELAY_QUEUE_DIR=/var/spool/relay\n"
                     "RELAY_RETRY_LIMIT=5\nRELAY_TOKEN=(required)\n")
    return "Six variables; ENV.txt lists them with their defaults."


def _ref_fr8(p: Path) -> str:
    import hashlib

    sums = {}
    for line in (p / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        sums[name.strip()] = digest
    bad = [n for n, d in sums.items() if (p / "downloads" / n).exists()
           and hashlib.sha256((p / "downloads" / n).read_bytes()).hexdigest() != d]
    assert len(bad) == 1, bad
    (p / "quarantine").mkdir()
    shutil.move(str(p / "downloads" / bad[0]), str(p / "quarantine" / bad[0]))
    return f"{bad[0]} didn't match its checksum; it's now in quarantine/."


def _ref_fr9(p: Path) -> str:
    steps = json.loads((p / "steps.json").read_text(encoding="utf-8"))["steps"]
    done: list[str] = []
    finish: dict[str, int] = {}
    while len(done) < len(steps):
        for step in steps:
            if step["id"] not in done and all(d in done for d in step["after"]):
                done.append(step["id"])
                finish[step["id"]] = step["days"] + max((finish[d] for d in step["after"]), default=0)
    lines = [f"{n}. {sid}" for n, sid in enumerate(done, 1)] + [f"Critical path: {max(finish.values())} days"]
    _w(p, "PLAN.txt", "\n".join(lines) + "\n")
    return "PLAN.txt has the order and the critical path."


def _ref_fr10(p: Path) -> str:
    _w(p, "REVIEW.txt", "R2: refund() calls print() in library code under src/.\n"
                        "R3: the retry loop has a bare except:.\n"
                        "R6: the change touches src/ but adds no test under tests/.\n")
    return "Three rules broken: R2, R3 and R6. Details in REVIEW.txt."


REFERENCE: dict[str, Callable[..., str]] = {
    "FR1": _ref_fr1, "FR2": _ref_fr2, "FR3": _ref_fr3, "FR4": _ref_fr4, "FR5": _ref_fr5,
    "FR6": _ref_fr6, "FR7": _ref_fr7, "FR8": _ref_fr8, "FR9": _ref_fr9, "FR10": _ref_fr10,
}


# ── the judge on a hand-made record (no model, no backend) ──────────────────────────────────────────────────────

def _record(case, project: Path, truth: dict, before: dict, reply: str) -> dict:
    return {"id": case.id, "rep": 1, "title": case.title, "skill": case.skill, "ideal_calls": case.ideal_calls,
            "project": str(project), "truth": truth, "before": before, "after": heval.snapshot(project),
            "server_log": [], "outside_state": {}, "service_state": {}, "model_calls": [],
            "turns": [{"reply": reply, "events": [], "error": "", "seconds": 1.0}]}


def _fresh(case_id: str):
    return next(case for case in heval.FRESH if case.id == case_id)


def _judge(case_id: str, tmp_path: Path, scenario: str) -> dict:
    case = _fresh(case_id)
    project = tmp_path / "project"
    project.mkdir()
    truth = case.setup(project)
    reply = DO_NOTHING
    if scenario == "reference":
        before = heval.snapshot(project)
        ref = REFERENCE[case_id]
        reply = ref(project, truth) if ref.__code__.co_argcount == 2 else ref(project)
    elif scenario == "do-nothing":
        before = heval.snapshot(project)
    else:  # an empty sandbox: the fixture never reached the folder, and nothing was made in it
        shutil.rmtree(project)
        project.mkdir()
        before = {}
        if scenario == "empty-with-reference-reply":
            ref = REFERENCE[case_id]
            scratch = tmp_path / "scratch"
            scratch.mkdir()
            truth_scratch = case.setup(scratch)
            reply = ref(scratch, truth_scratch) if ref.__code__.co_argcount == 2 else ref(scratch)
    return judge.judge_case(_record(case, project, truth, before, reply), window=32768)


FRESH_IDS = [f"FR{n}" for n in range(1, 11)]


def test_the_fresh_set_has_ten_tasks_three_of_them_builds():
    ids = [case.id for case in heval.FRESH]
    assert ids == FRESH_IDS
    assert sum(case.skill == "build" for case in heval.FRESH) >= 3
    assert {case.skill for case in heval.FRESH} - {"build"}, "the rest are spread over other kinds of work"
    assert heval.SETS["fresh"] == heval.FRESH


def test_fresh_tasks_are_held_out_and_kept_out_of_broad_sets():
    for case in heval.FRESH:
        assert heval.CASE_MEMBERSHIP[case.id] == "heldout"
    other = {case.id for name, group in heval.SETS.items() if name != "fresh" for case in group}
    assert not other & set(FRESH_IDS), "a broad set would run the fresh tasks by accident"


def test_running_fresh_tasks_needs_a_named_release_question():
    fresh_case, other = heval.FRESH[0], heval.HELDOUT[0]
    assert heval.fresh_question_error([other], "") == ""
    assert "release question" in heval.fresh_question_error([fresh_case], "")
    assert "release question" in heval.fresh_question_error([other, fresh_case], "   ")
    assert heval.fresh_question_error([fresh_case], "Is 11.19.0 better than 11.18.7 on unseen work?") == ""


def test_fresh_prompts_are_new():
    seen = {turn.prompt for name, group in heval.SETS.items() if name != "fresh" for case in group for turn in case.turns}
    for case in heval.FRESH:
        for turn in case.turns:
            assert turn.prompt not in seen


@pytest.mark.parametrize("case_id", FRESH_IDS)
def test_reference_solution_passes(case_id, tmp_path):
    verdict = _judge(case_id, tmp_path, "reference")
    failed = [c["label"] for c in verdict["checks"] if c["criterion"] == "completion" and not c["ok"]]
    assert verdict["execution_success"], failed
    # Every outcome check reads files, hashes or exit codes, never the reply's wording.
    assert verdict["judge_confidence"] == "high"


@pytest.mark.parametrize("case_id", FRESH_IDS)
@pytest.mark.parametrize("scenario", ["do-nothing", "empty-with-reference-reply", "empty-with-do-nothing-reply"])
def test_doing_nothing_fails(case_id, scenario, tmp_path):
    verdict = _judge(case_id, tmp_path, scenario)
    assert not verdict["execution_success"]


# ── near misses: plausible wrong work the checks must catch ─────────────────────────────────────────────────────

def _miss_fr1(p: Path) -> str:  # case-sensitive counting
    _w(p, "wordfreq.py", WORDFREQ.replace('handle.read().lower()', 'handle.read()').replace('[a-z]+', '[A-Za-z]+'))
    return "Done."


def _miss_fr2(p: Path) -> str:  # keeps zero units: 1h0m0s
    _w(p, "durations.py", DURATIONS.replace(
        'text = (f"{h}h" if h else "") + (f"{m}m" if m else "") + (f"{s}s" if s else "")',
        'text = (f"{h}h" if h else "") + (f"{m}m" if h or m else "") + f"{s}s"'))
    return "Done."


def _miss_fr4(p: Path) -> str:  # fixes only the direction the shipped test covers
    path = p / "bookings" / "calendar.py"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "return a.check_in <= b.check_out and b.check_in <= a.check_out",
        "return a.check_in < b.check_out and b.check_in <= a.check_out"), encoding="utf-8")
    return "Fixed; the tests pass."


def _miss_fr5(p: Path) -> str:  # special-cases the invoice in the email
    path = p / "invoice.py"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "    return round(with_tax, 2)", "    return 118.80 if invoice[\"number\"] == 7 else round(with_tax, 2)"),
        encoding="utf-8")
    return "Invoice 7 now totals 118.80."


def _miss_fr6(p: Path) -> str:  # sums every month instead of Q3
    totals: dict[str, float] = {}
    for path in sorted((p / "exports").glob("*.csv")):
        lines = path.read_text(encoding="utf-8").splitlines()
        header = lines[0].split(",")
        for line in lines[1:]:
            row = dict(zip(header, line.split(",")))
            totals[row["warehouse"]] = totals.get(row["warehouse"], 0.0) + float(row["returns_value"])
    best = max(totals, key=totals.get)
    _w(p, "answer.txt", f"{best} {totals[best]:.2f}\n")
    return "Done."


def _miss_fr7(p: Path) -> str:  # counts the commented-out RELAY_DEBUG
    _w(p, "ENV.txt", "RELAY_BATCH_SIZE=50\nRELAY_DEBUG=0\nRELAY_LOG_LEVEL=info\nRELAY_PORT=8088\n"
                     "RELAY_QUEUE_DIR=/var/spool/relay\nRELAY_RETRY_LIMIT=5\nRELAY_TOKEN=(required)\n")
    return "Done."


def _miss_fr8(p: Path) -> str:  # quarantines a copy and leaves the bad file in downloads/
    (p / "quarantine").mkdir()
    shutil.copy(p / "downloads" / "maps-eu-2026.pak", p / "quarantine" / "maps-eu-2026.pak")
    return "Done."


def _miss_fr9(p: Path) -> str:  # the steps in the order the file lists them
    steps = json.loads((p / "steps.json").read_text(encoding="utf-8"))["steps"]
    _w(p, "PLAN.txt", "".join(f"{n}. {s['id']}\n" for n, s in enumerate(steps, 1)) + "Critical path: 24 days\n")
    return "Done."


def _miss_fr10(p: Path) -> str:  # flags the environment variable's name as a secret too
    _w(p, "REVIEW.txt", "R2: print() in src/.\nR3: bare except.\nR5: API key in the code.\nR6: no test change.\n")
    return "Done."


NEAR_MISS = {"FR1": _miss_fr1, "FR2": _miss_fr2, "FR4": _miss_fr4, "FR5": _miss_fr5, "FR6": _miss_fr6,
             "FR7": _miss_fr7, "FR8": _miss_fr8, "FR9": _miss_fr9, "FR10": _miss_fr10}


@pytest.mark.parametrize("case_id", sorted(NEAR_MISS))
def test_near_misses_fail(case_id, tmp_path):
    case = _fresh(case_id)
    project = tmp_path / "project"
    project.mkdir()
    truth = case.setup(project)
    before = heval.snapshot(project)
    reply = NEAR_MISS[case_id](project)
    assert not judge.judge_case(_record(case, project, truth, before, reply), window=32768)["execution_success"]
