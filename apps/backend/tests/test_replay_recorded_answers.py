"""D (test-speed 16 Dec 2026): replay recorded model answers through a fake provider.

A recording is what the model was sent and what it answered on a TEST task. Replaying it feeds the answers back to
the real loop; if the new code sends the model anything different, that is a MISS, and a miss is never a pass.
Fixtures here are small and synthetic (made by recording a fake model); real recordings stay in the evidence.
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import replay_server as rs  # noqa: E402
import model_recorder  # noqa: E402
from agent.lean import loop as loop_mod, read_ledger, read_outline  # noqa: E402
from agent.lean.provider import ModelTurn, ToolCall  # noqa: E402
from tests.test_harness_eval_findings import Client, _owner_setup, _project, _turn  # noqa: E402,F401 (autouse)
from tests.test_repeat_read_guard import PAGE, _read  # noqa: E402

TASK = "Build a zombie game as one index.html in this folder."


@pytest.fixture(autouse=True)
def compacted(monkeypatch):
    monkeypatch.setattr(read_ledger.ReadLedger, "shown", lambda self, *a, **kw: ([], []))


def _fake_model():
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", *_read(limit=600 + i))]) for i in range(3)]
    return turns + [ModelTurn(content="Done.", finish_reason="stop")]


def _run(tmp_path: Path, client):
    (tmp_path / "index.html").write_text(PAGE)
    box, _ = _project(tmp_path)
    events: list = []
    return events, _turn(box, client, [], events).run(TASK)


def _record(tmp_path: Path) -> Path:
    """A synthetic run dir: what a real harness_eval run leaves, made by recording a fake model."""
    run = tmp_path / "run"
    work = run / "projects"
    work.mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"label": "synthetic", "set": "reread", "cases": ["syn-1"],
                                                "projects_root": str(work), "commit": "abc"}))
    recorder = rs.RecordingClient(Client(_fake_model()), run / "model-calls.jsonl")
    _run(work, recorder)
    return run


def _replay(run: Path, tmp_path: Path, name: str = "replay"):
    work = tmp_path / name
    work.mkdir()
    replayer = rs.Replayer(rs.load_recording(run), current_root=str(work))
    events, result = _run(work, rs.ReplayClient(replayer))
    return replayer, events, result


# -- the proof: replay catches a harness behaviour deliberately broken ------------------------------------
def test_unchanged_code_replays_as_all_hits(tmp_path):
    run = _record(tmp_path)
    replayer, events, result = _replay(run, tmp_path)
    assert replayer.misses == [] and replayer.verdict() == "HIT"
    assert result.text == "Done." and [e for e in events if e["type"] == "reread_blocked"]


def test_breaking_the_reread_guard_is_caught_as_a_miss_not_a_pass(tmp_path, monkeypatch):
    run = _record(tmp_path)
    monkeypatch.setattr(loop_mod, "REREAD_VIEWS", 99)  # the guard never fires: the model is sent the lines again
    replayer, _, _ = _replay(run, tmp_path)
    assert replayer.verdict() == "MISS" and replayer.misses
    assert replayer.misses[0]["field"] == "messages"
    assert "needs a live run" in replayer.report()


def test_breaking_context_trimming_is_caught_as_a_miss(tmp_path, monkeypatch):
    run = _record(tmp_path)
    real = loop_mod.LeanTurn._fit_room
    monkeypatch.setattr(loop_mod.LeanTurn, "_fit_room", lambda self, aggressive=False: (lambda w, b, s: (w, 300, s))(*real(self, aggressive)))
    replayer, _, _ = _replay(run, tmp_path)  # the trim threshold moved: older results are cut sooner
    assert replayer.verdict() == "MISS"


def test_a_miss_stops_the_turn_and_never_invents_an_answer(tmp_path, monkeypatch):
    run = _record(tmp_path)
    monkeypatch.setattr(loop_mod, "REREAD_VIEWS", 99)
    replayer, _, result = _replay(run, tmp_path)
    assert replayer.verdict() == "MISS"
    assert result.text != "Done."  # the recorded final answer was never served for a request that differs


# -- a request mismatch is a miss ---------------------------------------------------------------------------
def _calls(run: Path):
    return rs.load_recording(run)


def test_a_changed_system_prompt_is_a_miss(tmp_path):
    run = _record(tmp_path)
    replayer = rs.Replayer(_calls(run))
    first = dict(_calls(run)[0]["request"])
    first["messages"] = [{**first["messages"][0], "content": first["messages"][0]["content"] + " Be brief."}] + first["messages"][1:]
    response, miss = replayer.answer(first)
    assert response is None and miss["field"] == "messages" and "Be brief." in miss["got"]
    assert replayer.verdict() == "MISS"


def test_a_changed_tool_list_or_setting_is_a_miss(tmp_path):
    run = _record(tmp_path)
    base = _calls(run)[0]["request"]
    for change in ({"tools": (base.get("tools") or [])[:-1] or [{"x": 1}]}, {"temperature": 0.9}, {"tool_choice": "none"}):
        replayer = rs.Replayer(_calls(run))
        response, miss = replayer.answer({**base, **change})
        assert response is None and miss and miss["field"] == next(iter(change))


def test_more_or_fewer_requests_than_recorded_is_a_miss(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    short = rs.Replayer(calls)
    short.answer(calls[0]["request"])
    assert short.verdict() == "MISS" and short.misses[0]["field"] == "SHORT"
    extra = rs.Replayer(calls, current_root=calls.projects_root)
    for call in calls:
        extra.answer(call["request"])
    assert extra.verdict() == "HIT"
    response, miss = extra.answer(calls[0]["request"])
    assert response is None and miss["field"] == "EXTRA" and extra.verdict() == "MISS"


def test_reasoning_sent_back_without_a_full_recording_is_a_miss(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    request = json.loads(json.dumps(calls[0]["request"]))
    request["messages"].append({"role": "assistant", "content": "", "reasoning_content": "thinking"})
    response, miss = rs.Replayer(calls).answer(request)
    assert response is None and miss["field"] == "reasoning_content"


# -- normalisation: the short list, and nothing else --------------------------------------------------------
def test_the_clock_line_and_the_run_dir_are_normalised_and_nothing_else():
    a = {"messages": [{"role": "system", "content": "Hi\n- Now: Monday, 01 June 2026 10:00 AM CST\nBye"},
                      {"role": "tool", "content": "ok in 1.23s at /tmp/runA/x.py"}]}
    b = {"messages": [{"role": "system", "content": "Hi\n- Now: Tuesday, 02 June 2026 11:11 PM CST\nBye"},
                      {"role": "tool", "content": "ok in 4.56s at /tmp/runB/x.py"}]}
    assert rs.normalize_request(a, run_dir="/tmp/runA") == rs.normalize_request(b, run_dir="/tmp/runB")
    c = {"messages": [{"role": "system", "content": "Hi\n- Now: Monday, 01 June 2026 10:00 AM CST\nBye!"},
                      {"role": "tool", "content": "ok in 1.23s at /tmp/runA/x.py"}]}
    assert rs.normalize_request(a, run_dir="/tmp/runA") != rs.normalize_request(c, run_dir="/tmp/runA")


# -- sources: test tasks only, intact ------------------------------------------------------------------------
def test_sources_that_are_not_test_task_runs_are_refused(tmp_path):
    run = _record(tmp_path)
    (run / "meta.json").unlink()
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run)
    private = tmp_path / "private" / "run"
    private.mkdir(parents=True)
    (private / "model-calls.jsonl").write_text("")
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(private)
    home = Path.home() / ".local/share/ai.echospeak.desktop"
    with pytest.raises(rs.RefusedSource):
        rs.check_source(home / "anything")


def test_a_recording_with_a_missing_call_fails_its_integrity_check(tmp_path):
    run = _record(tmp_path)
    rows = (run / "model-calls.jsonl").read_text().splitlines()
    (run / "model-calls.jsonl").write_text("\n".join(rows[:1] + rows[2:]) + "\n")
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run)


def test_the_recorder_keeps_full_reasoning_and_the_tool_call_id():
    long = "r" * 3000
    sse = (f'data: {json.dumps({"choices": [{"delta": {"reasoning_content": long}}]})}\n\n'
           f'data: {json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_9", "function": {"name": "t", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]})}\n\n'
           "data: [DONE]\n\n").encode()
    out = model_recorder.summarize_stream(sse)
    assert len(out["reasoning"]) == 1500 and out["reasoning_full"] == long  # the old field stays as it was
    assert out["tool_calls"][0]["id"] == "call_9"


# -- the stand-in server: 409 on a miss ----------------------------------------------------------------------
def test_the_server_streams_a_hit_and_answers_409_on_a_miss(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    server = rs.make_server(rs.Replayer(calls), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"

    def post(request):
        req = urllib.request.Request(base, json.dumps({**request, "stream": True}).encode(), {"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=10)

    try:
        wire = post(calls[0]["request"]).read().decode()
        assert "file_read" in wire and wire.rstrip().endswith("[DONE]")
        assert model_recorder.summarize_stream(wire.encode())["tool_calls"][0]["name"] == "file_read"
        bad = json.loads(json.dumps(calls[1]["request"]))
        bad["messages"][0]["content"] += " changed"
        with pytest.raises(urllib.error.HTTPError) as err:
            post(bad)
        assert err.value.code == 409
    finally:
        server.shutdown()
    assert rs.Replayer.verdict(server.replayer) == "MISS"
