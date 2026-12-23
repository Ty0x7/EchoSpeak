"""Scoped, read-only recovery and commentary regression tests."""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from agent.companion import commentary, history, native, recap
from agent.companion.observe import CompanionStore, activity, normalise

REPORT = ("## Summary\nAdded a regression for the harness window.\n\n## Verification\n- Ran eight checks.\n\n"
          "## Remaining\n- The timing audit still needs review.\n")


def row(at, kind, **fields):
    return {"timestamp": datetime.fromtimestamp(at, timezone.utc).isoformat(), "type": kind, **fields}


def codex(at, kind, **fields):
    return row(at, "event_msg", payload={"type": kind, **fields})


def write(path, *rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_codex_recovery_preserves_scope_and_recovers_active_work(tmp_path, monkeypatch):
    now = time.time()
    root = str(tmp_path / "project")
    other = str(tmp_path / "other")
    path = tmp_path / "rollout-test.jsonl"
    write(path, row(now - 3600, "session_meta", payload={"id": "c1", "cwd": root}),
          codex(now - 2400, "task_started", turn_id="one"),
          codex(now - 2399, "item_completed", item={"type": "UserMessage", "content": [
              {"type": "text", "text": "Verify the harness window"}]}),
          codex(now - 120, "task_complete", turn_id="one", last_agent_message=REPORT),
          codex(now - 70, "task_started", turn_id="two"),
          row(now - 69, "turn_context", payload={"cwd": other, "turn_id": "two"}),
          codex(now - 65, "task_complete", turn_id="two", last_agent_message="unrelated project report"),
          row(now - 40, "turn_context", payload={"cwd": root + "/backend", "turn_id": "two"}),
          codex(now - 30, "item_started", item={"type": "CommandExecution", "id": "cmd",
                "command": "python -m pytest /private/path", "aggregated_output": "private output"}))
    scope = {"capture_prompts": True}
    ids = lambda cwd: "p1" if cwd.startswith(root) else "p2"
    events = list(history.read_events(path, "codex", scope, now, lambda agent, cwd: ids(cwd)))
    store = CompanionStore(tmp_path / "db", tmp_path / "spool")
    for event in events:
        assert store.add(event)
    assert len(events) == 5
    assert all("private output" not in json.dumps(e) and "/private/path" not in json.dumps(e) and e["cwd"] == root for e in events)
    assert store.sessions(now)[0]["state"] == "operation"
    answer = recap.answer("agent:codex", store, activity(store, include_echo=False, now=now))
    assert "running a test command" in answer and "timing audit" in answer
    assert not store.add(events[2])
    monkeypatch.setattr(history.knowledge, "_project_for", lambda cwd: (ids(cwd), cwd))
    assert "timing audit" not in recap.latest_report_answer(store, "codex", project_id="p2")


def test_claude_stop_deduplicates_against_history_in_both_orders(tmp_path):
    path = tmp_path / "cc.jsonl"
    cwd = str(tmp_path)
    now = time.time()
    write(path, row(now - 80, "user", uuid="u", sessionId="cc", cwd=cwd, message={"content": "Verify harness"}),
          row(now - 60, "assistant", uuid="a", sessionId="cc", cwd=cwd,
              message={"stop_reason": "end_turn", "content": [{"type": "text", "text": REPORT}]}),
          row(now - 40, "assistant", uuid="b", sessionId="cc", cwd=cwd, isSidechain=True,
              message={"stop_reason": "end_turn", "content": [{"type": "text", "text": "Hidden helper"}]}))
    scope = {"capture_prompts": False}
    assert list(history.read_events(path, "claude-code", scope, now, lambda *a: "")) == []
    events = list(history.read_events(path, "claude-code", scope, now, lambda *a: "p"))
    assert len(events) == 2 and events[0]["text"] == ""
    report = events[-1]
    mirrored = normalise({"agent": "claude-code", "received_at": now - 58, "event": {"hook_event_name": "Stop",
                          "session_id": "cc", "prompt_id": "different", "cwd": cwd, "last_assistant_message": REPORT}})
    for idx, pair in enumerate(((report, mirrored), (mirrored, report))):
        store = CompanionStore(tmp_path / f"db-{idx}", tmp_path / "spool")
        assert store.add(pair[0]) and not store.add(pair[1])
        assert store.sessions(now)[0]["state"] == "completed"


def test_coding_tool_chatter_does_not_hide_a_recent_completion(tmp_path):
    now = time.time()
    path = tmp_path / "rollout-large.jsonl"
    write(path, row(now - 1800, "session_meta", payload={"id": "codex", "cwd": str(tmp_path)}),
          codex(now - 90, "task_complete", turn_id="previous", last_agent_message=REPORT),
          codex(now - 85, "task_started", turn_id="current"),
          *[codex(now - 70, "item_completed", item={"type": "Reasoning", "raw_content": "y" * 12000}) for _ in range(100)])
    events = list(history.read_events(path, "codex", {}, now, lambda *a: "project"))
    assert [(e["turn_id"], e["kind"]) for e in events] == [("previous", "turn_completed"), ("current", "activity_started")]


def test_new_long_task_progress_announces_once(monkeypatch):
    for name, value in {"companion_enabled": True, "companion_speak": True, "companion_soul_style": "templates",
                        "companion_progress_minutes": 30, "companion_quiet_hours": ""}.items():
        monkeypatch.setattr(commentary.config, name, value)
    spoken = []
    c = commentary.Commentary(speak=lambda text, **kw: spoken.append(text) or {"status": "queued"})
    now = time.time()
    evidence = {"id": "op", "agent": "codex", "session_id": "s", "kind": "operation_done", "at": now,
                "task": "verify the harness", "meta": {"operation": "a test command"}, "turn_started_at": now - 1900}
    assert not c.handle({**evidence, "late": True})
    assert c.handle(evidence)["spoken"]
    assert not c.handle({**evidence, "id": "op2"})
    assert len(spoken) == 1 and "completed a test command" in spoken[0]


def test_quiet_research_workers_stay_visible_and_distinct(tmp_path, monkeypatch):
    store = CompanionStore(tmp_path / "db", tmp_path / "spool")
    now = time.time()
    worker = SimpleNamespace(session_id="room", execution_id="run", _active_project=lambda: "")
    monkeypatch.setattr(native, "_publish", store.add)
    for name in ("Glados", "Jarvis"):
        native.worker_status(worker, name, 1, "Check the current test results", "running")
    snapshot = activity(store, include_echo=False, now=now + 50 * 60)
    answer = recap.answer("other_agents", store, snapshot)
    assert len(snapshot["sessions"]) == 2
    assert "Glados" in answer and "Jarvis" in answer and "unsure" in answer


def _claude_session(tmp_path, now, *rows):
    """The store after reading a Claude Code session: a request, a command it started, then `rows`."""
    path = tmp_path / "cc.jsonl"
    base = {"sessionId": "cc", "cwd": str(tmp_path)}
    write(path, row(now - 120, "user", uuid="u1", message={"content": "Refactor the login page"}, **base),
          row(now - 100, "assistant", uuid="a1", message={"stop_reason": "tool_use", "content": [
              {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest"}}]}, **base),
          *[row(at, "user", uuid=f"r{i}", message={"content": content}, **base) for i, (at, content) in enumerate(rows)])
    store = CompanionStore(tmp_path / "db", tmp_path / "spool")
    events = list(history.read_events(path, "claude-code", {"capture_prompts": True}, now, lambda *a: "p"))
    for event in events:
        assert store.add(event)
    return store, events


@pytest.mark.parametrize("marker", ["[Request interrupted by user]", "[Request interrupted by user for tool use]"])
@pytest.mark.parametrize("as_blocks", [True, False])
def test_stopping_claude_code_ends_the_turn_and_is_not_a_request(tmp_path, marker, as_blocks):
    now = time.time()
    store, events = _claude_session(
        tmp_path, now, (now - 90, [{"type": "tool_result", "tool_use_id": "t1", "is_error": True}]),
        (now - 89, [{"type": "text", "text": marker}] if as_blocks else marker))
    assert [e["kind"] for e in events] == ["prompt", "operation_started", "interrupted"]
    session = store.sessions(now)[0]
    assert (session["state"], session["last_prompt"], session["task"]) == (
        "paused", "Refactor the login page", "Refactor the login page")
    answer = recap.activity_answer(activity(store, include_echo=False, now=now, ingest=False))
    assert "interrupted" in answer and "Request" not in answer and "still at it" not in answer


def test_the_request_after_an_interruption_is_the_new_task(tmp_path):
    now = time.time()
    marker = {"type": "text", "text": "[Request interrupted by user]"}
    for name, rows in {"next row": [(now - 89, [marker]), (now - 60, "Fix the footer instead")],
                       "same row": [(now - 60, [marker, {"type": "text", "text": "Fix the footer instead"}])]}.items():
        folder = tmp_path / name
        folder.mkdir()
        store, events = _claude_session(folder, now, *rows)
        assert [e["kind"] for e in events][-2:] == ["interrupted", "prompt"], name
        session = store.sessions(now)[0]
        assert (session["state"], session["last_prompt"]) == ("working", "Fix the footer instead"), name


@pytest.mark.parametrize("said", [
    "Why does it say [Request interrupted by user]?",
    "[Request interrupted by user] shows up as a task, please fix it",
    "Look at this line:\n[Request interrupted by user for tool use]",
])
def test_a_message_that_quotes_the_interruption_is_still_a_request(tmp_path, said):
    now = time.time()
    store, events = _claude_session(tmp_path, now, (now - 60, said))
    assert events[-1]["kind"] == "prompt" and events[-1]["text"] == said
    assert store.sessions(now)[0]["state"] == "working"
