"""D (test-speed 16 Dec 2026): replay recorded model answers through a fake provider.

A recording is what the model was sent and what it answered on a TEST task. Replaying it feeds the answers back to
the real loop; if the new code sends the model anything different, that is a MISS, and a miss is never a pass.
The fake provider is provider.ChatClient itself with only its network send replaced, so the body that is compared is
the one the real provider code builds. Fixtures here are small and synthetic; real recordings stay in the evidence.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import harness_eval  # noqa: E402
import replay_server as rs  # noqa: E402
import model_recorder  # noqa: E402
from agent.lean import loop as loop_mod, read_ledger  # noqa: E402
from agent.lean.provider import ModelTurn, ToolCall  # noqa: E402
from tests.test_harness_eval_findings import Client, _owner_setup, _project, _turn  # noqa: E402,F401 (autouse)
from tests.test_repeat_read_guard import PAGE, _read  # noqa: E402

TASK = "Build a zombie game as one index.html in this folder."
CASE = harness_eval.SETS["reread"][0].id
NOW = "- Now: Monday, June 01, 2026 10:00 AM CST"
_ROOTS: list[Path] = []


@pytest.fixture(autouse=True)
def compacted(monkeypatch, tmp_path):
    monkeypatch.setattr(read_ledger.ReadLedger, "shown", lambda self, *a, **kw: ([], []))
    _ROOTS[:] = [tmp_path]  # the allowed root for these tests: the tests' own tmp dir, given explicitly


def _fake_model():
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", *_read(limit=600 + i))]) for i in range(3)]
    return turns + [ModelTurn(content="Done.", finish_reason="stop")]


def _run(tmp_path: Path, client):
    (tmp_path / "index.html").write_text(PAGE)
    box, _ = _project(tmp_path)
    events: list = []
    return events, _turn(box, client, [], events).run(TASK)


def _load(run: Path):
    return rs.load_recording(run, allowed_roots=_ROOTS)


def _calls(run: Path):
    return _load(run)


def _record(tmp_path: Path) -> Path:
    """A synthetic run dir: what a real harness_eval run leaves, made by recording a fake model."""
    run = tmp_path / "run"
    work = run / "projects"
    work.mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"label": "synthetic", "set": "reread", "cases": [CASE],
                                                "projects_root": str(work), "commit": "abc"}))
    recorder = rs.RecordingClient(Client(_fake_model()), run / "model-calls.jsonl", model="synthetic-model")
    _, result = _run(work, recorder)
    recorder.record_outcome(result.text, result.stop_reason, result.success, result.error)
    return run


def _replayer(run: Path, root: str | None = None):
    calls = _load(run)
    return calls, rs.Replayer(calls, current_root=root or calls.projects_root)


def _replay(run: Path, tmp_path: Path, name: str = "replay"):
    work = tmp_path / name
    work.mkdir()
    replayer = rs.Replayer(_load(run), current_root=str(work))
    events, result = _run(work, rs.ReplayClient(replayer))
    replayer.finish(result.text, result.stop_reason, result.success, result.error)  # the answer is compared too
    return replayer, events, result


def _rewrite_rows(run: Path, edit):
    rows = [json.loads(line) for line in (run / "model-calls.jsonl").read_text().splitlines()]
    edit(rows)
    (run / "model-calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


# -- the proof: replay catches a harness behaviour deliberately broken ------------------------------------
def test_unchanged_code_replays_as_all_hits(tmp_path):
    run = _record(tmp_path)
    replayer, events, result = _replay(run, tmp_path)
    assert replayer.misses == [] and replayer.verdict() == "HIT" and replayer.passed()
    assert result.text == "Done." and [e for e in events if e["type"] == "reread_blocked"]
    assert "synthetic-model" in replayer.report()


def test_breaking_the_reread_guard_is_caught_as_a_miss_not_a_pass(tmp_path, monkeypatch):
    run = _record(tmp_path)
    monkeypatch.setattr(loop_mod, "REREAD_VIEWS", 99)  # the guard never fires: the model is sent the lines again
    replayer, _, _ = _replay(run, tmp_path)
    assert replayer.verdict() == "MISS" and replayer.misses and not replayer.passed()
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


def test_a_thinking_mode_change_on_the_client_is_a_miss(tmp_path, monkeypatch):
    """The loop switches thinking by setting client.reasoning_effort; the real provider puts it in the body."""
    run = _record(tmp_path)
    real = loop_mod.LeanTurn._call_model

    def no_think_stuck(self, messages, tools, step, **kw):  # regression: every call goes out with thinking off
        self.client.reasoning_effort = "none"
        return real(self, messages, tools, step, **kw)
    monkeypatch.setattr(loop_mod.LeanTurn, "_call_model", no_think_stuck)
    replayer, _, _ = _replay(run, tmp_path)
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"] in {"reasoning_effort", "chat_template_kwargs"}


# -- every field of the request body is compared (allow-list: the whole body) ------------------------------
def test_a_changed_system_prompt_is_a_miss(tmp_path):
    run = _record(tmp_path)
    calls, replayer = _replayer(run)
    first = json.loads(json.dumps(calls[0]["request"]))
    first["messages"][0]["content"] += " Be brief."
    response, miss = replayer.answer(first)
    assert response is None and miss["field"] == "messages" and "Be brief." in miss["got"]
    assert replayer.verdict() == "MISS"


def test_every_request_field_is_compared_added_removed_or_changed(tmp_path):
    run = _record(tmp_path)
    base = _calls(run)[0]["request"]
    assert {"model", "stream", "stream_options", "max_tokens", "messages"} <= set(base)  # the real provider's body
    for field, value in (("top_p", 0.5), ("seed", 1), ("stop", ["x"]), ("response_format", {"type": "json_object"}),
                         ("n", 2), ("max_tokens", base["max_tokens"] - 1), ("model", "other-model"), ("stream", False),
                         ("stream_options", {}), ("tool_choice", "none"), ("temperature", 0.9),
                         ("chat_template_kwargs", {"enable_thinking": False}), ("reasoning_effort", "none")):
        _, replayer = _replayer(run)
        response, miss = replayer.answer({**base, field: value})
        assert response is None and miss["field"] == field, field
    for field in ("max_tokens", "model", "stream", "stream_options", "tools", "messages"):  # a removed field
        _, replayer = _replayer(run)
        response, miss = replayer.answer({k: v for k, v in base.items() if k != field})
        assert response is None and miss["field"] == field, field


def test_the_in_process_client_builds_and_compares_the_providers_body(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    req = calls[0]["request"]
    for kw in ({"max_tokens": 7}, {"temperature": 0.9}, {"tool_choice": "none"}):
        client = rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root))
        with pytest.raises(rs.ReplayMiss):
            client.stream_turn(req["messages"], **{"tools": req.get("tools"), "temperature": req.get("temperature"), **kw})
    client = rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root))
    client.reasoning_effort = "none"
    with pytest.raises(rs.ReplayMiss):
        client.stream_turn(req["messages"], tools=req.get("tools"), temperature=req.get("temperature"))


def test_more_or_fewer_requests_than_recorded_is_a_miss(tmp_path):
    run = _record(tmp_path)
    calls, short = _replayer(run)
    short.answer(calls[0]["request"])
    assert short.verdict() == "MISS" and short.misses[0]["field"] == "SHORT"
    _, extra = _replayer(run)
    for call in calls:
        extra.answer(call["request"])
    extra.finish(**calls.outcome)
    assert extra.verdict() == "HIT"
    response, miss = extra.answer(calls[0]["request"])
    assert response is None and miss["field"] == "EXTRA" and extra.verdict() == "MISS"


def test_reasoning_sent_back_without_a_full_recording_is_a_miss(tmp_path):
    run = _record(tmp_path)
    calls, replayer = _replayer(run)
    request = json.loads(json.dumps(calls[0]["request"]))
    request["messages"].append({"role": "assistant", "content": "", "reasoning_content": "thinking"})
    response, miss = replayer.answer(request)
    assert response is None and miss["field"] == "reasoning_content"


def test_a_replayer_takes_only_a_checked_recording(tmp_path):
    run = _record(tmp_path)
    with pytest.raises(TypeError):
        rs.Replayer(list(_calls(run)))


def _msgs(system, tool, user="go", assistant="ok"):
    return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                         {"role": "assistant", "content": assistant}, {"role": "tool", "content": tool}]}


def _same(a, b, run_dir=None):
    return rs.normalize_request(a, run_dir=run_dir) == rs.normalize_request(b, run_dir=run_dir)


def test_the_clock_line_and_the_run_dir_are_normalised_and_nothing_else():
    a = _msgs("Hi\n- Now: Monday, June 01, 2026 10:00 AM CST", "=== 3 passed in 0.12s ===\nat /tmp/runA/x.py")
    b = _msgs("Hi\n- Now: Tuesday, June 02, 2026 11:11 PM CST", "=== 3 passed in 4.56s ===\nat /tmp/runB/x.py")
    assert rs.normalize_request(a, run_dir="/tmp/runA") == rs.normalize_request(b, run_dir="/tmp/runB")
    c = _msgs("Hi!\n- Now: Monday, June 01, 2026 10:00 AM CST", "=== 3 passed in 0.12s ===\nat /tmp/runA/x.py")
    assert rs.normalize_request(a, run_dir="/tmp/runA") != rs.normalize_request(c, run_dir="/tmp/runA")


# -- sources: test tasks only, intact ------------------------------------------------------------------------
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




# -- sources: an allow-list. Everything not allowed is refused ----------------------------------------------
def _expect_refused(run: Path):
    with pytest.raises(rs.RefusedSource):
        _load(run)


def test_a_recording_must_be_under_an_allowed_root(tmp_path):
    run = _record(tmp_path)
    assert len(_load(run)) == 4
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run, allowed_roots=[tmp_path / "somewhere-else"])
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(run, allowed_roots=[])
    with pytest.raises(rs.RefusedSource):
        rs.load_recording(Path.home() / ".local/share/ai.echospeak.desktop", allowed_roots=_ROOTS)  # his data: not allowed


def test_an_owners_data_dir_is_refused_whatever_home_says(tmp_path, monkeypatch):
    data = tmp_path / "fakehome/.local/share/ai.echospeak.desktop/evals"
    data.mkdir(parents=True)
    run = _record(tmp_path / "src")
    import shutil
    shutil.copytree(run, data / "run")
    meta = json.loads((data / "run/meta.json").read_text())
    (data / "run/meta.json").write_text(json.dumps({**meta, "projects_root": str(data / "run/projects")}))
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))
    with pytest.raises(rs.RefusedSource):  # allowed only if it is under a root the caller gave: this one is not
        rs.load_recording(data / "run", allowed_roots=[tmp_path / "src"])
    link = tmp_path / "innocent"
    link.symlink_to(data / "run")
    with pytest.raises(rs.RefusedSource):  # a symlink in is resolved first
        rs.load_recording(link, allowed_roots=[tmp_path / "src"])
    with pytest.raises(rs.RefusedSource):  # ".." walking out
        rs.load_recording(tmp_path / "src" / ".." / "fakehome/.local/share/ai.echospeak.desktop/evals/run", allowed_roots=[tmp_path / "src"])


@pytest.mark.parametrize("name", ["private", "Private", "PRIVATE"])
def test_a_private_folder_is_refused_in_any_case(tmp_path, name):
    _expect_refused(_record(tmp_path / name))


@pytest.mark.parametrize("name", ["meta.json", "model-calls.jsonl", "outcome.json"])
def test_a_symlinked_file_is_refused(tmp_path, name):
    run = _record(tmp_path)
    private = tmp_path / "elsewhere"
    private.mkdir()
    (private / name).write_bytes((run / name).read_bytes())
    (run / name).unlink()
    (run / name).symlink_to(private / name)
    _expect_refused(run)


def test_a_symlinked_run_dir_is_resolved_and_a_hard_linked_file_is_refused(tmp_path):
    run = _record(tmp_path / "a")
    link = tmp_path / "b"
    link.symlink_to(run)
    assert len(rs.load_recording(link, allowed_roots=_ROOTS)) == 4  # resolves to a real path under the root
    secret = tmp_path / "chat.jsonl"
    secret.write_bytes((run / "model-calls.jsonl").read_bytes())
    (run / "model-calls.jsonl").unlink()
    os.link(secret, run / "model-calls.jsonl")  # two names for one file: st_nlink == 2
    _expect_refused(run)


def test_a_bind_mount_inside_the_root_is_refused(tmp_path):
    data = tmp_path / "data"
    run = _record(data / "src")
    mnt = tmp_path / "mnt"
    mnt.mkdir()
    if subprocess.run(["mount", "--bind", str(data), str(mnt)], capture_output=True).returncode:
        pytest.skip("needs a mount namespace (unshare -r -n -m)")
    try:
        meta = json.loads((run / "meta.json").read_text())
        (run / "meta.json").write_text(json.dumps({**meta, "projects_root": str(mnt / "src/run/projects")}))
        with pytest.raises(rs.RefusedSource):
            rs.load_recording(mnt / "src" / "run", allowed_roots=[tmp_path])
    finally:
        subprocess.run(["umount", str(mnt)])


def test_a_different_device_is_refused(tmp_path, monkeypatch):
    run = _record(tmp_path)
    real_stat, real_lstat = os.stat, os.lstat

    def other(info):  # the same file, reported on another device
        return type("S", (), {"st_dev": 1, "st_mode": info.st_mode, "st_nlink": info.st_nlink})()

    monkeypatch.setattr(rs.os, "stat", lambda p, *a, **k: other(real_stat(p, *a, **k)) if str(p) == str(run) else real_stat(p, *a, **k))
    _expect_refused(run)  # the run dir itself is elsewhere
    monkeypatch.setattr(rs.os, "stat", real_stat)
    monkeypatch.setattr(rs.os, "lstat", lambda p, *a, **k: other(real_lstat(p, *a, **k)) if str(p).endswith("model-calls.jsonl") else real_lstat(p, *a, **k))
    _expect_refused(run)  # a file on another device


def test_meta_must_name_a_registered_set_and_its_own_cases(tmp_path, monkeypatch):
    run = _record(tmp_path)
    meta = json.loads((run / "meta.json").read_text())
    for bad in ({"set": "not-a-set"}, {"cases": ["not-a-case"]}, {"cases": []}, {"label": ""}, {"projects_root": "/tmp"}):
        (run / "meta.json").write_text(json.dumps({**meta, **bad}))
        _expect_refused(run)
    (run / "meta.json").write_text(json.dumps(meta))
    (run / "meta.json").unlink()
    _expect_refused(run)  # no meta.json: not a test-task run
    (run / "meta.json").write_text(json.dumps(meta))
    assert _load(run)
    monkeypatch.setitem(sys.modules, "harness_eval", None)  # cannot be imported: fail closed, not open
    _expect_refused(run)


def test_a_recording_with_a_missing_call_or_an_empty_response_is_refused(tmp_path):
    run = _record(tmp_path)
    rows = (run / "model-calls.jsonl").read_text().splitlines()
    (run / "model-calls.jsonl").write_text("\n".join(rows[:1] + rows[2:]) + "\n")
    _expect_refused(run)
    (run / "model-calls.jsonl").write_text("\n".join(rows) + "\n" + rows[-1][: len(rows[-1]) // 2] + "\n")  # half-written line
    _expect_refused(run)
    (run / "model-calls.jsonl").write_text("\n".join(rows) + "\n")
    for empty in (None, {}):
        _rewrite_rows(run, lambda r, e=empty: r[0].__setitem__("response", e))
        _expect_refused(run)
        (run / "model-calls.jsonl").write_text("\n".join(rows) + "\n")


# -- outcome.json: exact shape or refused; every field compared ----------------------------------------------
@pytest.mark.parametrize("body", ["{}", "[]", '"x"', "0", "null", "true",
                                  '{"text": "Done.", "success": true, "error": ""}',  # no stop_reason
                                  '{"text": "Done.", "stop_reason": "", "success": true, "error": "", "extra": 1}',
                                  '{"text": "Done.", "stop_reason": "", "success": "yes", "error": ""}',
                                  '{"text": "Done.", "stop_reason": 0, "success": true, "error": ""}',
                                  '{"text": 5, "stop_reason": "", "success": true, "error": ""}',
                                  '{"text": "Done.", "stop_reason": "", "success": 1, "error": ""}'])
def test_a_malformed_outcome_is_refused_never_a_hit(tmp_path, body):
    run = _record(tmp_path)
    (run / "outcome.json").write_text(body)
    _expect_refused(run)


@pytest.mark.parametrize("change", [{"text": "Done!"}, {"stop_reason": "unverified_claim"}, {"success": False}, {"error": "boom"}])
def test_every_field_of_the_answer_is_compared(tmp_path, change):
    run = _record(tmp_path)
    calls, replayer = _replayer(run)
    for call in calls:
        assert replayer.answer(call["request"])[1] is None
    replayer.finish(**{**calls.outcome, **change})
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"] == "ANSWER:" + next(iter(change))
    _, same = _replayer(run)
    for call in calls:
        same.answer(call["request"])
    same.finish(**calls.outcome)
    assert same.verdict() == "HIT"
    _, wrong_type = _replayer(run)
    for call in calls:
        wrong_type.answer(call["request"])
    wrong_type.finish(calls.outcome["text"], calls.outcome["stop_reason"], 1, calls.outcome["error"])  # 1 is not True
    assert wrong_type.verdict() == "MISS"


def test_a_guard_that_changes_the_answer_is_a_miss_though_every_request_matches(tmp_path, monkeypatch):
    run = _record(tmp_path)
    ok, _, _ = _replay(run, tmp_path, "same")
    assert ok.verdict() == "HIT"
    # the post-answer guard regresses: it wrongly "corrects" a true answer. The model is sent the same things.
    monkeypatch.setattr(loop_mod.LeanTurn, "_check_final_file_state",
                        lambda self, visible, step: (visible + "\n\n`index.html` is still present, so I have not finished.", True))
    replayer, _, result = _replay(run, tmp_path, "broken")
    assert replayer.position == len(replayer.calls) and result.text != "Done."  # every request matched
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"].startswith("ANSWER")
    assert "needs a live run" in replayer.report()


def test_a_stop_reason_only_regression_is_a_miss(tmp_path, monkeypatch):
    run = _record(tmp_path)
    real = loop_mod.LeanTurn.run

    def broken(self, *a, **kw):
        result = real(self, *a, **kw)
        result.stop_reason = "unverified_claim"
        return result
    monkeypatch.setattr(loop_mod.LeanTurn, "run", broken)
    replayer, _, result = _replay(run, tmp_path)
    assert result.text == "Done." and replayer.misses[0]["field"] == "ANSWER:stop_reason"


def test_an_answer_never_compared_is_not_a_hit(tmp_path):
    run = _record(tmp_path)
    calls, replayer = _replayer(run)
    for call in calls:
        replayer.answer(call["request"])
    assert replayer.verdict() == "MISS" and replayer.misses[0]["field"] == "ANSWER"


def test_a_recording_without_an_answer_is_partial_never_a_hit(tmp_path):
    run = _record(tmp_path)
    (run / "outcome.json").unlink()
    calls, replayer = _replayer(run)
    for call in calls:
        replayer.answer(call["request"])
    replayer.finish("Done.")
    assert replayer.verdict() == "PARTIAL" and not replayer.passed()
    assert "needs a live run" in replayer.report() and replayer.report().startswith("PARTIAL")
    replayer.finish("totally different", "x", False, "e")
    assert replayer.verdict() == "PARTIAL" and not replayer.passed()


# -- errors, the recorder, the stand-in server ---------------------------------------------------------------
@pytest.mark.parametrize("status", [400, 500])
def test_a_recorded_error_is_replayed_as_that_error_never_as_an_empty_stop(tmp_path, status):
    from agent.lean.provider import ProviderError

    run = _record(tmp_path)
    _rewrite_rows(run, lambda r: (r[0].__setitem__("status", status), r[0].__setitem__("response", {"raw": "context too long"})))
    calls = _load(run)
    req = calls[0]["request"]
    with pytest.raises(ProviderError) as err:
        rs.ReplayClient(rs.Replayer(calls, current_root=calls.projects_root)).stream_turn(
            req["messages"], tools=req.get("tools"), temperature=req.get("temperature"))
    assert err.value.status == status
    server = rs.make_server(rs.Replayer(calls, current_root=calls.projects_root))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        http = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions",
                                      json.dumps(req).encode(), {"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(http, timeout=10)
        assert caught.value.code == status and b"context too long" in caught.value.read()
    finally:
        server.shutdown()
        server.server_close()


def test_the_recorder_keeps_full_reasoning_and_the_tool_call_id():
    long = "r" * 3000
    sse = (f'data: {json.dumps({"choices": [{"delta": {"reasoning_content": long}}]})}\n\n'
           f'data: {json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_9", "function": {"name": "t", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]})}\n\n'
           "data: [DONE]\n\n").encode()
    out = model_recorder.summarize_stream(sse)
    assert len(out["reasoning"]) == 1500 and out["reasoning_full"] == long  # the old field stays as it was
    assert out["tool_calls"][0]["id"] == "call_9"


def test_the_server_streams_a_hit_and_answers_409_on_a_miss(tmp_path):
    run = _record(tmp_path)
    calls = _calls(run)
    server = rs.make_server(rs.Replayer(calls), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"

    def post(request):
        req = urllib.request.Request(base, json.dumps(request).encode(), {"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=10)

    try:
        wire = post(calls[0]["request"]).read().decode()
        assert "file_read" in wire and wire.rstrip().endswith("[DONE]")
        assert model_recorder.summarize_stream(wire.encode())["tool_calls"][0]["name"] == "file_read"
        bad = json.loads(json.dumps(calls[1]["request"]))
        bad["model"] = "bonsai-27b"  # a different model name is a miss
        with pytest.raises(urllib.error.HTTPError) as err:
            post(bad)
        assert err.value.code == 409
    finally:
        server.shutdown()
        server.server_close()
    assert server.replayer.verdict() == "MISS"


def test_field_order_is_not_a_difference_but_content_is(tmp_path):
    run = _record(tmp_path)
    calls, replayer = _replayer(run)
    assert replayer.answer(calls[0]["request"])[1] is None
    req = json.loads(json.dumps(calls[1]["request"]))
    reordered = dict(reversed(list(req.items())))
    reordered["messages"] = [dict(reversed(list(m.items()))) for m in req["messages"]]
    assert replayer.answer(reordered)[1] is None  # same request, other key order: a hit is right
    _, strict = _replayer(run)
    strict.answer(calls[0]["request"])
    for m in req["messages"]:
        for c in m.get("tool_calls") or []:
            c["function"]["arguments"] = json.dumps(json.loads(c["function"]["arguments"]), indent=1)
    assert strict.answer(req)[1] is not None  # re-serialised arguments are a different string


def test_unicode_and_whitespace_are_not_normalised():
    nfc, nfd = unicodedata.normalize("NFC", "café"), unicodedata.normalize("NFD", "café")
    assert not _same(_msgs(NOW, nfc), _msgs(NOW, nfd))
    assert not _same(_msgs(NOW, "a"), _msgs(NOW, "a "))
    assert not _same(_msgs(NOW, "a\r\nb"), _msgs(NOW, "a\nb"))
    assert not _same(_msgs(NOW + "\n", "x"), _msgs(NOW, "x"))
