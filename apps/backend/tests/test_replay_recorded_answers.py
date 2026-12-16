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
    _, result = _run(work, recorder)
    recorder.record_outcome(result.text, result.stop_reason, result.success, result.error)
    return run


def _replay(run: Path, tmp_path: Path, name: str = "replay"):
    work = tmp_path / name
    work.mkdir()
    replayer = rs.Replayer(rs.load_recording(run), current_root=str(work))
    events, result = _run(work, rs.ReplayClient(replayer))
    replayer.finish(result.text, result.stop_reason, result.success, result.error)  # the answer is compared too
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
    extra.finish(**calls.outcome)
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


def _msgs(system, tool, user="go", assistant="ok"):
    return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                         {"role": "assistant", "content": assistant}, {"role": "tool", "content": tool}]}


def _same(a, b, run_dir=None):
    return rs.normalize_request(a, run_dir=run_dir) == rs.normalize_request(b, run_dir=run_dir)


# -- normalisation: the short list, and nothing else --------------------------------------------------------
def test_the_clock_line_and_the_run_dir_are_normalised_and_nothing_else():
    a = _msgs("Hi\n- Now: Monday, June 01, 2026 10:00 AM CST", "=== 3 passed in 0.12s ===\nat /tmp/runA/x.py")
    b = _msgs("Hi\n- Now: Tuesday, June 02, 2026 11:11 PM CST", "=== 3 passed in 4.56s ===\nat /tmp/runB/x.py")
    assert rs.normalize_request(a, run_dir="/tmp/runA") == rs.normalize_request(b, run_dir="/tmp/runB")
    c = _msgs("Hi!\n- Now: Monday, June 01, 2026 10:00 AM CST", "=== 3 passed in 0.12s ===\nat /tmp/runA/x.py")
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


# -- review of #418 -------------------------------------------------------------------------------------------
NOW = "- Now: Monday, June 01, 2026 10:00 AM CST"


def test_every_request_field_is_compared_added_removed_or_changed(tmp_path):
    run = _record(tmp_path)
    base = _calls(run)[0]["request"]
    for field, value in (("top_p", 0.5), ("seed", 1), ("stop", ["x"]), ("response_format", {"type": "json_object"}), ("max_tokens", 7)):
        replayer = rs.Replayer(_calls(run), current_root=_calls(run).projects_root)
        response, miss = replayer.answer({**base, field: value})  # an added field, or a changed max_tokens
        assert response is None and miss["field"] == field, field
    request = {**base, "max_tokens": 100}
    calls = _calls(run)
    calls[0]["request"] = request
    replayer = rs.Replayer(calls, current_root=calls.projects_root)
    response, miss = replayer.answer(base)  # a removed field
    assert response is None and miss["field"] == "max_tokens"
    response, miss = rs.Replayer(calls, current_root=calls.projects_root).answer({**request, "max_tokens": 101})
    assert response is None and miss["field"] == "max_tokens"
    ok, miss = rs.Replayer(calls, current_root=calls.projects_root).answer({**request, "model": "other", "stream": True})
    assert miss is None and ok  # the model's name and the stream flag are not what the model sees


def test_the_in_process_client_compares_max_tokens_and_unknown_keywords(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    client = rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root))
    with pytest.raises(rs.ReplayMiss):
        client.stream_turn(calls[0]["request"]["messages"], tools=calls[0]["request"].get("tools"),
                           temperature=calls[0]["request"].get("temperature"), max_tokens=7)
    client = rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root))
    with pytest.raises(rs.ReplayMiss):
        client.stream_turn(calls[0]["request"]["messages"], tools=calls[0]["request"].get("tools"),
                           temperature=calls[0]["request"].get("temperature"), detect_repetition=False)


def test_duration_rule_is_pytest_summary_lines_in_tool_results_only():
    pytest_line = "=== 1 failed, 2 passed in 1.50s ==="
    assert _same(_msgs(NOW, pytest_line), _msgs(NOW, pytest_line.replace("1.50", "9.99")))
    assert _same(_msgs(NOW, "3 passed in 0.12s"), _msgs(NOW, "3 passed in 7.00s (0:00:07)".replace(" (0:00:07)", "")))
    assert not _same(_msgs(NOW, "spawnWave fires in 10s; boss in 3s"), _msgs(NOW, "spawnWave fires in 99s; boss in 3s"))
    assert not _same(_msgs(NOW, "stopped in 120s"), _msgs(NOW, "stopped in 30s"))
    assert not _same(_msgs(NOW, "3 passed in 12s"), _msgs(NOW, "3 passed in 13s"))  # not pytest's shape: no decimals
    assert not _same(_msgs(NOW, "3 passed"), _msgs(NOW, "4 passed"))  # a changed number in a tool output
    assert not _same(_msgs(NOW, "ok 41 rows"), _msgs(NOW, "ok 42 rows"))
    # the same pytest line outside a tool result is not a duration
    assert not _same(_msgs(NOW, "x", assistant="3 passed in 0.12s"), _msgs(NOW, "x", assistant="3 passed in 0.13s"))
    assert not _same(_msgs(NOW, "x", user="3 passed in 0.12s"), _msgs(NOW, "x", user="3 passed in 0.13s"))


def test_the_clock_line_is_the_systems_exact_line_only():
    other = "- Now: Tuesday, June 02, 2026 11:11 PM CST"
    assert _same(_msgs("Hi\n" + NOW, "x"), _msgs("Hi\n" + other, "x"))
    assert not _same(_msgs("Hi\n" + NOW, "x", user=NOW), _msgs("Hi\n" + NOW, "x", user=other))  # user message
    assert not _same(_msgs("Hi\n" + NOW, NOW), _msgs("Hi\n" + NOW, other))  # tool result
    assert not _same(_msgs("Hi\n" + NOW, "x", assistant=NOW), _msgs("Hi\n" + NOW, "x", assistant=other))
    assert not _same(_msgs("Hi\n- Now: whenever", "x"), _msgs("Hi\n- Now: later", "x"))  # not the clock format
    assert not _same(_msgs("Rule 7 applies.\n" + NOW, "x"), _msgs("Rule 8 applies.\n" + NOW, "x"))  # digits elsewhere


def test_the_run_dir_prefix_is_a_whole_path_prefix():
    a, b = _msgs(NOW, "/tmp/runA/x.py"), _msgs(NOW, "/tmp/runB/x.py")
    assert rs.normalize_request(a, "/tmp/runA") == rs.normalize_request(b, "/tmp/runB")
    assert not _same(_msgs(NOW, "/tmp/runAB/x.py"), _msgs(NOW, "/tmp/runB/x.py"), run_dir="/tmp/runA")
    assert not _same(_msgs(NOW, "/tmp/runA/x.py"), _msgs(NOW, "/tmp/runA/y.py"), run_dir="/tmp/runA")


def test_symlinked_recording_into_a_private_folder_is_refused(tmp_path):
    run = _record(tmp_path)
    private = tmp_path / "private"
    private.mkdir()
    (private / "calls.jsonl").write_text((run / "model-calls.jsonl").read_text())
    (run / "model-calls.jsonl").unlink()
    (run / "model-calls.jsonl").symlink_to(private / "calls.jsonl")
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run)


def test_a_symlinked_run_dir_into_his_data_is_refused(tmp_path, monkeypatch):
    real = rs._real_home() / ".local/share/ai.echospeak.desktop"
    link = tmp_path / "looks-fine"
    link.symlink_to(real)
    with pytest.raises(rs.RefusedSource):
        rs.check_source(link)


def test_his_data_is_refused_even_when_home_points_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert rs._real_home() != tmp_path
    with pytest.raises(rs.RefusedSource):
        rs.check_source(rs._real_home() / ".local/share/ai.echospeak.desktop/run")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    with pytest.raises(rs.RefusedSource):
        rs.check_source(tmp_path / "xdg" / "ai.echospeak.desktop" / "run")


def test_an_unregistered_set_or_an_unimportable_registry_is_refused(tmp_path, monkeypatch):
    run = _record(tmp_path)
    meta = json.loads((run / "meta.json").read_text())
    (run / "meta.json").write_text(json.dumps({**meta, "set": "not-a-set"}))
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run)
    (run / "meta.json").write_text(json.dumps(meta))
    rs.load_recording(run)
    monkeypatch.setitem(sys.modules, "harness_eval", None)  # cannot be imported: fail closed, not open
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run)


def _with_error_row(run: Path, status: int):
    rows = [json.loads(line) for line in (run / "model-calls.jsonl").read_text().splitlines()]
    rows[0]["status"], rows[0]["response"] = status, {"raw": "context too long"}
    (run / "model-calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rs.load_recording(run)


@pytest.mark.parametrize("status", [400, 500])
def test_a_recorded_error_is_replayed_as_that_error_never_as_an_empty_stop(tmp_path, status):
    from agent.lean.provider import ProviderError

    run = _record(tmp_path)
    calls = _with_error_row(run, status)
    with pytest.raises(ProviderError) as err:
        rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root)).stream_turn(
            calls[0]["request"]["messages"], tools=calls[0]["request"].get("tools"), temperature=calls[0]["request"].get("temperature"))
    assert err.value.status == status
    server = rs.make_server(rs.Replayer(calls, current_root=calls.projects_root))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions",
                                     json.dumps({**calls[0]["request"], "stream": True}).encode(), {"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as http:
            urllib.request.urlopen(req, timeout=10)
        assert http.value.code == status and b"context too long" in http.value.read()
    finally:
        server.shutdown()
        server.server_close()


def test_a_guard_that_changes_the_answer_is_a_miss_though_every_request_matches(tmp_path, monkeypatch):
    run = _record(tmp_path)
    ok, _, _ = _replay(run, tmp_path, "same")
    assert ok.verdict() == "HIT"
    real = loop_mod.LeanTurn._check_final_file_state
    # the post-answer guard regresses: it wrongly "corrects" a true answer. The model is sent the same things.
    monkeypatch.setattr(loop_mod.LeanTurn, "_check_final_file_state",
                        lambda self, visible, step: (visible + "\n\n`index.html` is still present, so I have not finished.", True))
    replayer, _, result = _replay(run, tmp_path, "broken")
    assert replayer.position == len(replayer.calls) and result.text != "Done."  # every request matched
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"].startswith("ANSWER")
    assert "needs a live run" in replayer.report()
    monkeypatch.setattr(loop_mod.LeanTurn, "_check_final_file_state", real)


def test_an_answer_never_compared_is_not_a_hit(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    replayer = rs.Replayer(calls, current_root=calls.projects_root)
    for call in calls:
        replayer.answer(call["request"])
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"] == "ANSWER"


def test_a_recording_without_an_answer_is_partial_never_a_hit(tmp_path):
    run = _record(tmp_path)
    (run / "outcome.json").unlink()
    calls = _calls(run)
    replayer = rs.Replayer(calls, current_root=calls.projects_root)
    for call in calls:
        replayer.answer(call["request"])
    replayer.finish("Done.")
    assert replayer.verdict() == "PARTIAL" and not replayer.passed()
    assert "needs a live run" in replayer.report() and replayer.report().startswith("PARTIAL")
    with_answer = rs.Replayer(_calls(_record(tmp_path / "again")), current_root=None)
    assert with_answer.outcome is not None and with_answer.verdict() == "MISS"  # nothing replayed yet
