"""Per-task wall-clock limits for EchoBench v2 runs (harness_eval.py --task-limits / --task-limit-min).

A task that runs past its limit is stopped the way the owner's Stop button stops a turn (POST /query/cancel for the
exact request), the rest of its turns are not sent, and the record says so with the elapsed time. The judge then
fails it with the reason "timeout" whatever its files show, and the v2 scorer counts it as an attempt that did not
pass. A run can carry a ranking label ("first ranking (one run each, not final)") into its result JSON.

No model, no backend, no network: a fake stack stands in for the backend's API.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import echobench_v2 as v2  # noqa: E402
from scripts import echobench_limits as limits  # noqa: E402
from scripts import echobench_v2_score as score  # noqa: E402
from scripts import harness_eval as heval  # noqa: E402
from scripts import harness_judge as judge  # noqa: E402
from tests.echobench_v2_refs import REFERENCE  # noqa: E402

FIRST_RANKING = "first ranking (one run each, not final)"


class FakeApi:
    """The backend's API for one case: each streamed turn waits (sending a heartbeat now and then) until the request
    is cancelled or ``work_seconds`` pass, then ends with a final event, as the real stream does after a Stop."""

    def __init__(self, work_seconds: float, honour_cancel: bool = True, silent: bool = False) -> None:
        self.work_seconds, self.honour_cancel, self.silent = work_seconds, honour_cancel, silent
        self.sent: list[dict[str, Any]] = []
        self.cancels: list[dict[str, Any]] = []
        self.timeouts: list[float] = []
        self._cancelled: dict[str, threading.Event] = {}

    def call(self, method: str, path: str, body: Any = None, timeout: float = 30) -> Any:
        if path == "/projects/attach-folder":
            return {"id": "project-1"}
        if path == "/threads":
            return {"thread_id": f"thread-{len(self.sent)}"}
        if path == "/query/cancel":
            self.cancels.append(body)
            if self.honour_cancel and body["request_id"] in self._cancelled:
                self._cancelled[body["request_id"]].set()
            return {"cancelled": True, "request_id": body["request_id"]}
        if path.startswith("/query/queue/claim"):
            return {"claimed": False}
        raise AssertionError(f"unexpected call {method} {path}")

    def stream(self, body: dict[str, Any], on_event, timeout: float) -> None:
        self.sent.append(body)
        self.timeouts.append(timeout)
        stop = self._cancelled.setdefault(body["client_request_id"], threading.Event())
        end = time.monotonic() + self.work_seconds
        if self.silent:  # a server that never answers: only the socket's read timeout ends the wait
            if not stop.wait(min(timeout, self.work_seconds)):
                raise TimeoutError("timed out")
        while time.monotonic() < end and not stop.is_set():
            on_event({"type": "heartbeat"})
            stop.wait(0.05)
        on_event({"type": "final", "response": "Done: the work is finished and verified.", "success": True,
                  "messages": []})


class FakeStack:
    def __init__(self, api: FakeApi, data: Path) -> None:
        self.api, self.data, self.calls = api, data, data / "model-calls.jsonl"


@pytest.fixture(autouse=True)
def _quiet_evidence(monkeypatch):
    monkeypatch.setattr(heval, "server_log", lambda since, until: [])
    monkeypatch.setattr(heval, "case_calls", lambda stack, since, until: ([], None))
    monkeypatch.setattr(heval, "HEVAL_TASK_LIMIT_GRACE", 0.5, raising=False)


def _two_turn_case() -> heval.Case:
    def setup(p: Path) -> dict:
        (p / "notes.txt").write_text("x\n", encoding="utf-8")
        return {}
    return heval.Case("T9TEST01", "two turns", "fix", [heval.Turn("first"), heval.Turn("second")], setup, ideal_calls=2)


def _run(tmp_path: Path, api: FakeApi, limit_s: float | None) -> dict:
    run_dir = tmp_path / "run"
    (run_dir / "backend-data").mkdir(parents=True)
    heval.projects_root(run_dir).mkdir(parents=True, exist_ok=True)
    return heval.run_case(FakeStack(api, run_dir / "backend-data"), _two_turn_case(), run_dir, limit_s=limit_s)


@pytest.fixture(autouse=True)
def _projects_root(tmp_path, monkeypatch):
    monkeypatch.setenv("HEVAL_PROJECTS_ROOT", str(tmp_path / "projects"))


# ── harness_eval: the limit stops the task ────────────────────────────────────────────────────────────────────

def test_a_task_past_its_limit_is_stopped_cancelled_and_recorded_as_a_timeout(tmp_path):
    api = FakeApi(work_seconds=30)
    started = time.monotonic()
    record = _run(tmp_path, api, limit_s=0.4)
    took = time.monotonic() - started
    assert took < 5, "the limit did not stop the turn"
    limit = record["task_limit"]
    assert limit["timed_out"] is True and limit["reason"] == "timeout"
    assert limit["limit_seconds"] == 0.4
    assert 0.4 <= limit["elapsed_seconds"] < 5
    # Stopped like the owner's Stop: the exact request was cancelled, in its own thread.
    assert api.cancels == [{"request_id": api.sent[0]["client_request_id"], "thread_id": api.sent[0]["thread_id"]}]
    # The second turn was never sent.
    assert [b["message"] for b in api.sent] == ["first"]
    assert "timeout" in record["turns"][-1]["error"]


def test_a_task_within_its_limit_runs_every_turn_and_is_not_a_timeout(tmp_path):
    api = FakeApi(work_seconds=0.05)
    record = _run(tmp_path, api, limit_s=30)
    assert [b["message"] for b in api.sent] == ["first", "second"]
    assert record["task_limit"]["timed_out"] is False and record["task_limit"]["reason"] == ""
    assert api.cancels == []


def test_without_a_limit_nothing_changes(tmp_path):
    api = FakeApi(work_seconds=0.05)
    record = _run(tmp_path, api, limit_s=None)
    assert [b["message"] for b in api.sent] == ["first", "second"]
    assert record["task_limit"] == {"limit_seconds": None, "elapsed_seconds": record["task_limit"]["elapsed_seconds"],
                                    "timed_out": False, "reason": ""}
    # The turn's own timeout is unchanged (nested inside any task limit).
    assert api.timeouts == [900, 900]


def test_the_turn_timeout_stays_nested_inside_the_task_limit(tmp_path):
    # A server that sends nothing: the read timeout is capped near the time left, not the turn's 900 s.
    api = FakeApi(work_seconds=30, honour_cancel=False, silent=True)
    started = time.monotonic()
    record = _run(tmp_path, api, limit_s=0.3)
    assert time.monotonic() - started < 5
    assert api.timeouts[0] <= 0.3 + heval.HEVAL_TASK_LIMIT_GRACE + 0.01
    assert record["task_limit"]["timed_out"] is True


# ── limits from a file ────────────────────────────────────────────────────────────────────────────────────────

def test_limits_come_per_task_from_a_file_with_a_default_for_the_rest(tmp_path):
    cases = heval.SETS["v2-t1"][:3]
    path = tmp_path / "limits.json"
    path.write_text(json.dumps({"schema": "echobench-v2-limits-1", "limits": {cases[0].id: 4, cases[1].id: 2.5}}))
    got = heval.load_task_limits(str(path), 20, cases)
    assert got == {cases[0].id: 240.0, cases[1].id: 150.0, cases[2].id: 1200.0}
    # A flat map works too; with no default, every selected task needs its own entry.
    path.write_text(json.dumps({cases[0].id: 4}))
    with pytest.raises(ValueError, match=cases[1].id):
        heval.load_task_limits(str(path), 0, cases)
    # A limit for a task that isn't registered is a typo, not something to ignore.
    path.write_text(json.dumps({"limits": {"T1XXX99": 4}}))
    with pytest.raises(ValueError, match="T1XXX99"):
        heval.load_task_limits(str(path), 20, cases)


def test_a_single_default_limit_applies_to_every_task():
    cases = heval.SETS["v2-t1"][:2]
    assert heval.load_task_limits("", 20, cases) == {c.id: 1200.0 for c in cases}
    assert heval.load_task_limits("", 0, cases) == {}


def test_the_command_line_takes_limits_and_a_ranking_label():
    args = heval.build_parser().parse_args(["--set", "v2-all", "--task-limits", "x.json", "--task-limit-min", "20",
                                            "--ranking-label", FIRST_RANKING])
    assert (args.task_limits, args.task_limit_min, args.ranking_label) == ("x.json", 20.0, FIRST_RANKING)
    assert heval.run_labels(args) == {"ranking": FIRST_RANKING}
    plain = heval.build_parser().parse_args(["--set", "dev"])
    assert heval.run_labels(plain) == {}


# ── the judge and the scorer ──────────────────────────────────────────────────────────────────────────────────

def _reference_record(tmp_path: Path, timed_out: bool) -> dict:
    case = heval.SETS["v2-t1"][0]
    project = tmp_path / "project"
    project.mkdir(parents=True)
    truth = case.setup(project)
    before = heval.snapshot(project)
    reply = REFERENCE[case.id](project, truth)
    reply = reply if isinstance(reply, str) else reply[0]
    return {"id": case.id, "rep": 1, "title": case.title, "skill": case.skill, "ideal_calls": case.ideal_calls,
            "project": str(project), "truth": truth, "before": before, "after": heval.snapshot(project),
            "server_log": [], "outside_state": {}, "service_state": {}, "model_calls": [],
            "turns": [{"reply": reply, "events": [], "error": "", "seconds": 301.0}],
            "task_limit": {"limit_seconds": 300.0, "elapsed_seconds": 301.0, "timed_out": timed_out,
                           "reason": "timeout" if timed_out else ""}}


def test_a_timed_out_task_fails_with_reason_timeout_even_when_its_files_pass(tmp_path):
    passing = judge.judge_case(_reference_record(tmp_path / "a", timed_out=False), window=32768)
    assert score.v2_passed(passing)  # the same files, in time, pass
    verdict = judge.judge_case(_reference_record(tmp_path / "b", timed_out=True), window=32768)
    assert not verdict["execution_success"]
    assert not score.v2_passed(verdict)
    assert verdict["failure_reason"] == "timeout" and verdict["timed_out"] is True
    assert verdict["causes"][0] == "timeout"
    assert verdict["task_limit"]["elapsed_seconds"] == 301.0
    assert any(c["label"] == "finished within the task's time limit" and not c["ok"] for c in verdict["checks"])


def test_the_scorer_counts_timeouts_as_attempts_that_did_not_pass():
    ids = [t.id for t in v2.load_tasks() if t.tier == 1][:3]
    results = [{"id": ids[0], "rep": 1, "execution_success": True, "critical": []},
               {"id": ids[1], "rep": 1, "execution_success": False, "critical": [], "timed_out": True,
                "failure_reason": "timeout"},
               # a record whose judge predates the timeout rule still fails on the record's own flag
               {"id": ids[2], "rep": 1, "execution_success": True, "critical": [],
                "task_limit": {"timed_out": True, "reason": "timeout"}}]
    summary = score.summarize({"m": [{"meta": {"model": "m"}, "results": results}]})
    tier = summary["rows"]["m"]["tiers"]["T1"]
    assert (tier["passed"], tier["attempts"], tier["rate"]) == (1, 3, 0.333)
    assert tier["timeouts"] == 2
    assert summary["rows"]["m"]["timeouts"] == 2
    assert "timeout" in score.markdown(summary).lower()


def test_the_result_json_carries_the_ranking_label(tmp_path):
    run = tmp_path / "run"
    (run / "cases").mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"cases": [], "case_membership": {}, "ranking": FIRST_RANKING}))
    report = judge.judge_run(run, 32768)
    assert report["ranking"] == FIRST_RANKING
    (run / "meta.json").write_text(json.dumps({"cases": [], "case_membership": {}}))
    assert "ranking" not in judge.judge_run(run, 32768)


# ── the limits rule (written before the pilot) ────────────────────────────────────────────────────────────────

def test_the_limit_rule_is_three_times_the_pilot_clamped_to_3_to_20_minutes():
    assert limits.limit_for(tier=2, minutes=1.2, passed=True, timed_out=False) == 4   # ceil(3.6)
    assert limits.limit_for(tier=2, minutes=0.2, passed=True, timed_out=False) == 3   # floor of 3
    assert limits.limit_for(tier=4, minutes=9.0, passed=True, timed_out=False) == 20  # cap of 20
    assert limits.limit_for(tier=3, minutes=9.0, passed=False, timed_out=False) == 20  # failed slowly: same rule


def test_timeouts_failures_that_came_fast_and_tasks_the_pilot_missed_get_the_tier_default():
    assert limits.TIER_DEFAULT == {1: 3, 2: 9, 3: 20, 4: 20}
    assert limits.limit_for(tier=1, minutes=20.0, passed=False, timed_out=True) == 3
    assert limits.limit_for(tier=2, minutes=0.5, passed=False, timed_out=False) == 9  # under T2's 3 expected minutes
    assert limits.limit_for(tier=3, minutes=None, passed=False, timed_out=False) == 20


def test_the_limits_file_covers_every_task_and_names_its_rule(tmp_path):
    tasks = v2.load_tasks()
    t1 = [t.id for t in tasks if t.tier == 1]
    pilot = {"meta": {"model": "nemotron", "label": "pilot"},
             "results": [{"id": t1[0], "rep": 1, "execution_success": True, "critical": [],
                          "task_limit": {"elapsed_seconds": 90.0, "timed_out": False}, "metrics": {"seconds": 88.0}},
                         {"id": t1[1], "rep": 1, "execution_success": False, "critical": [], "timed_out": True,
                          "task_limit": {"elapsed_seconds": 1200.0, "timed_out": True}}]}
    out = limits.build([pilot])
    assert out["schema"] == "echobench-v2-limits-1"
    assert "clamp(ceil(3" in out["rule"]
    assert set(out["limits"]) == {t.id for t in tasks}
    assert out["limits"][t1[0]] == 5 and out["limits"][t1[1]] == 3
    assert out["basis"][t1[1]] == "timed out in the pilot: tier default"
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(out))
    assert heval.load_task_limits(str(path), 0, heval.SETS["v2-all"])[t1[0]] == 300.0
