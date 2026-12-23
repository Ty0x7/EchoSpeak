"""Quitting or updating while a reply is being written: the turn saves what it has, the streams end, and the
server is gone before the desktop app's 5-second kill. A turn a kill left "running" is closed at the next start."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import state
from agent.lean import runtime, stop
from agent.lean.provider import Endpoint, ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool
from agent.query_journal import QueryJournal
from api import deps, stream_shutdown


@pytest.fixture
def store(tmp_path, monkeypatch):
    from agent.lean import settings

    fresh = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", fresh)
    monkeypatch.setattr(settings, "learning_mode", lambda: "off")
    return fresh


@pytest.fixture
def journal(tmp_path, monkeypatch):
    import agent.query_journal as module

    book = QueryJournal(tmp_path / "streams.db")
    monkeypatch.setattr(module, "get_query_journal", lambda: book)
    return book


@pytest.fixture
def shutdown(monkeypatch):
    """The server's shutdown flags, fresh for one test."""
    monkeypatch.setattr(stream_shutdown, "SHUTTING_DOWN", threading.Event())
    monkeypatch.setattr(stream_shutdown, "TURNS_CLOSED", threading.Event(), raising=False)
    monkeypatch.setattr(stop, "_closing", threading.Event(), raising=False)
    monkeypatch.setattr(stop, "_running", set())
    monkeypatch.setattr(deps, "_ACTIVE_QUERY_CANCELLATIONS", {})
    monkeypatch.setattr(deps, "_QUERY_WORKERS", {})
    return stream_shutdown


async def _drain(response, limit: float) -> bytes:
    async def read():
        return b"".join([c if isinstance(c, bytes) else c.encode() async for c in response.body_iterator])

    return await asyncio.wait_for(read(), limit)


# ── the streams ─────────────────────────────────────────────────────────

def test_the_settings_stream_ends_when_the_server_stops(shutdown):
    from api.routes import settings

    class Request:
        async def is_disconnected(self):
            return False

    async def scenario():
        response = await settings.settings_events_route(Request(), after=-1)
        shutdown.SHUTTING_DOWN.set()
        return await _drain(response, 3)

    assert b"revision" in asyncio.run(scenario())


def test_a_chat_stream_ends_when_its_turn_could_not_be_stopped_in_time(shutdown, journal):
    from api.routes import chat

    journal.claim("request-12345", "chat", "f")
    journal.append("request-12345", {"type": "agent_token", "data": "half"})

    async def scenario():
        response = chat._journal_response("request-12345", "chat", 0)
        shutdown.SHUTTING_DOWN.set()
        shutdown.TURNS_CLOSED.set()
        return await _drain(response, 3)

    body = asyncio.run(scenario())
    # No "journal_done": the run's end isn't known, so a client asks again once EchoSpeak is back.
    assert b"half" in body and b"journal_done" not in body


def test_a_chat_stream_stays_open_while_nothing_is_shutting_down(shutdown, journal):
    from api.routes import chat

    journal.claim("request-12345", "chat", "f")
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(_drain(chat._journal_response("request-12345", "chat", 0), 1))


def test_the_server_gives_up_waiting_before_the_desktop_kills_it(monkeypatch):
    import uvicorn

    from api import server

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs))
    monkeypatch.setattr(server, "_SERVE_ADDRESS", None)
    server.start_server("127.0.0.1", 1)
    source = Path(__file__).resolve().parents[2] / "desktop/src-tauri/src/backend.rs"
    kill_after = int(re.search(r"GRACEFUL_STOP_MS: u64 = ([\d_]+);", source.read_text(encoding="utf-8")).group(1)) / 1000
    assert server.TURN_SAVE_SECONDS < seen["timeout_graceful_shutdown"] <= kill_after - 1.5


# ── the turns ───────────────────────────────────────────────────────────

class HalfWritten:
    """A model that wrote half a reply and is still going."""

    def __init__(self, lingers: float = 0) -> None:
        self.started, self.lingers = threading.Event(), lingers

    def stream_turn(self, messages, *, on_content=None, cancel=None, **_):
        on_content("The first half of the answer.")
        self.started.set()
        cancel.wait(20)
        time.sleep(self.lingers)
        return ModelTurn(content="The first half of the answer.", finish_reason="cancelled")

    def close(self):
        pass


class Asks:
    """A model whose first step needs the owner's approval."""

    def stream_turn(self, messages, **_):
        return ModelTurn(tool_calls=[ToolCall("c1", "send_it", "{}")])

    def close(self):
        pass


def _start(monkeypatch, client, events=None, cancel=None, message="Write the long answer.", request_id="request-12345"):
    monkeypatch.setattr(runtime.LeanSession, "_endpoint_for", lambda *a, **k: Endpoint(
        provider="fixture", model="m", base_url="http://127.0.0.1:1", api_key="", local=True))
    monkeypatch.setattr(runtime.LeanSession, "_recall", lambda *a, **k: [])
    monkeypatch.setattr(runtime.LeanSession, "_client_for", lambda self, persona, routing=False: client)
    cancel = cancel or threading.Event()
    out: dict = {}
    thread = threading.Thread(daemon=True, target=lambda: out.update(runtime.run_lean_query(
        SimpleNamespace(memory=None), message=message, session_id="chat", request_id=request_id,
        emit=(events if events is not None else []).append, cancel=cancel, source="web")))
    thread.start()
    return thread, cancel, out


def test_quitting_saves_the_half_written_reply_and_says_why_it_ended(store, shutdown, monkeypatch):
    client = HalfWritten()
    thread, _, _ = _start(monkeypatch, client)
    assert client.started.wait(20)
    began = time.monotonic()
    assert stop.close_turns(10) is True
    assert time.monotonic() - began < 5
    turn = store.session_timeline("chat")["turns"][0]
    assert turn["status"] == "canceled"
    assert [m["text"] for m in turn["messages"] if m["role"] == "assistant"] == ["The first half of the answer."]
    assert turn["execution"]["metadata"]["outcome"] == {"status": "stopped", "reason": stop.CLOSED_REASON}
    assert "you" not in stop.CLOSED_REASON.lower().split()
    thread.join(5)


def test_a_normal_stop_still_reads_as_the_owners(store, shutdown, monkeypatch):
    client = HalfWritten()
    thread, cancel, out = _start(monkeypatch, client)
    assert client.started.wait(20)
    cancel.set()
    thread.join(10)
    assert out["outcome"] is None and stop.stopped_reason() == "you stopped it"


def test_quitting_keeps_a_waiting_approval_for_after_the_restart(store, shutdown, monkeypatch):
    """The card outlives a kill today (it comes back as recovered); a clean stop must not throw it away."""
    native = runtime.LeanSession._native_tools
    monkeypatch.setattr(runtime.LeanSession, "_native_tools", lambda self, *a, **k: native(self, *a, **k) + [NativeTool(
        "send_it", "send", {"type": "object", "properties": {}}, lambda _: pytest.fail("ran without approval"),
        always=True)])
    from agent.lean import loop

    monkeypatch.setattr(loop, "tool_needs_approval", lambda *a, **k: (True, "it sends something"))
    thread, _, _ = _start(monkeypatch, Asks())
    deadline = time.monotonic() + 20
    while not store.coordination.view("approvals") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert [a["status"] for a in store.coordination.view("approvals")] == ["pending"]
    assert stop.close_turns(10) is True
    assert [a["status"] for a in store.coordination.view("approvals")] == ["pending"]
    assert store.coordination.view("works")[0]["status"] == "waiting_approval"
    thread.join(5)


# ── commands, and what the record says about a tool that was cut off ────

IGNORES_TERM = "trap '' TERM; while :; do sleep 0.1; done"


class Calls:
    """A model that says something and calls these tools, once."""

    def __init__(self, *calls) -> None:
        self.calls = [ToolCall(f"c{i}", name, json.dumps(args)) for i, (name, args) in enumerate(calls)]

    def stream_turn(self, messages, *, on_content=None, **_):
        calls, self.calls = self.calls, []
        if not calls:
            return ModelTurn(content="Done.")
        on_content("Running it now.")
        return ModelTurn(content="Running it now.", tool_calls=calls)

    def close(self):
        pass


@pytest.fixture
def on_this_pc(tmp_path, monkeypatch):
    from agent.lean import loop, terminal
    from config import config

    monkeypatch.setattr(config, "enable_system_actions", True)
    monkeypatch.setattr(config, "allow_terminal_commands", True)
    monkeypatch.setattr(terminal, "resolved_mode", lambda: "host")
    monkeypatch.setattr(terminal, "_PROC_DIR", tmp_path / "processes")
    monkeypatch.setattr(terminal, "_PROCESSES", {})
    monkeypatch.setattr(loop, "tool_needs_approval", lambda *a, **k: (False, ""))
    launched = []
    start = terminal._host_launch
    monkeypatch.setattr(terminal, "_host_launch", lambda *a, **k: launched.append(start(*a, **k)) or launched[-1])
    yield launched
    for popen in launched:
        terminal._kill_group(popen, grace=0.1)


def _until(ready, seconds=20):
    deadline = time.monotonic() + seconds
    while not ready() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert ready()


def _record(store) -> str:
    return json.dumps(store.session_timeline("chat"), default=str)


def test_quitting_saves_the_reply_when_a_command_ignores_the_request_to_stop(store, shutdown, on_this_pc, monkeypatch):
    from api import server

    thread, _, _ = _start(monkeypatch, Calls(("terminal", {"command": IGNORES_TERM})))
    _until(lambda: on_this_pc)
    time.sleep(0.5)  # the shell has set its trap
    assert stop.close_turns(server.TURN_SAVE_SECONDS) is True
    turn = store.session_timeline("chat")["turns"][0]
    assert turn["status"] == "canceled"
    assert "Running it now." in "".join(m["text"] for m in turn["messages"] if m["role"] == "assistant")
    assert on_this_pc[0].poll() is not None
    assert "EchoSpeak closed: the command" in _record(store) and "Stopped by the user" not in _record(store)
    thread.join(5)


def test_a_normal_stop_still_says_the_user_stopped_the_command(store, shutdown, on_this_pc, monkeypatch):
    thread, cancel, _ = _start(monkeypatch, Calls(("terminal", {"command": "sleep 30"})))
    _until(lambda: on_this_pc)
    cancel.set()
    thread.join(10)
    assert "Stopped by the user: the command" in _record(store) and "EchoSpeak closed" not in _record(store)


def test_servers_that_ignore_the_request_are_stopped_side_by_side(shutdown, on_this_pc, tmp_path):
    from agent.lean import terminal

    for i in range(3):
        popen = subprocess.Popen(["bash", "-c", IGNORES_TERM], start_new_session=True)
        on_this_pc.append(popen)
        terminal._PROCESSES[str(i)] = terminal.BackgroundProcess(
            id=str(i), command="serve", cwd=str(tmp_path), mode="host", log_path=tmp_path / "log", popen=popen, server=True)
    time.sleep(0.5)
    stop._closing.set()
    began = time.monotonic()
    terminal.stop_all_processes()
    assert time.monotonic() - began < 2
    assert all(popen.poll() is not None for popen in on_this_pc)


def test_a_normal_stop_still_gives_a_command_time_to_clean_up(shutdown, on_this_pc, tmp_path):
    from agent.lean import terminal

    cleaned = tmp_path / "cleaned"
    popen = subprocess.Popen(["bash", "-c", f"trap 'sleep 1.5; touch {cleaned}; exit' TERM; while :; do sleep 0.1; done"],
                             start_new_session=True)
    on_this_pc.append(popen)
    time.sleep(0.5)
    terminal._kill_group(popen)
    assert cleaned.exists()


ASKED = ("ask_user", {"question": "Which one?", "options": ["Red", "Blue"]})


@pytest.mark.parametrize("closing", [True, False])
@pytest.mark.parametrize("calls,approval,users,closed", [
    ([("send_it", {})], True, "The user stopped this request.", "EchoSpeak closed before this tool ran."),
    ([ASKED], False, "The user stopped this request.", "EchoSpeak closed before the user answered."),
])
def test_a_tool_that_did_not_run_says_who_ended_it(store, shutdown, monkeypatch, closing, calls, approval, users, closed):
    from agent.lean import loop
    from agent.learning.episodes import not_run

    native = runtime.LeanSession._native_tools
    monkeypatch.setattr(runtime.LeanSession, "_native_tools", lambda self, *a, **k: native(self, *a, **k) + [NativeTool(
        "send_it", "send", {"type": "object", "properties": {}}, lambda _: pytest.fail("it ran"), always=True)])
    monkeypatch.setattr(loop, "tool_needs_approval", lambda *a, **k: (approval, "it sends something"))
    events: list = []
    thread, cancel, _ = _start(monkeypatch, Calls(*calls), events)
    _until(lambda: any(e.get("type") == "approval_request" for e in events))
    if closing:
        assert stop.close_turns(10) is True
    else:
        cancel.set()
    thread.join(10)
    said, unsaid = (closed, users) if closing else (users, closed)
    assert said in _record(store) and unsaid not in _record(store)
    assert not_run(said)  # never counted as the tool's own failure


def test_a_tool_skipped_by_the_stop_says_who_ended_it(shutdown):
    skipped = "Cancelled by the user before this tool ran."
    assert stop.did_not_run(skipped) == skipped
    stop._closing.set()
    assert stop.did_not_run(skipped) == "EchoSpeak closed before this tool ran."


def test_a_chat_turn_is_stopped_and_its_follow_ups_wait(store, shutdown):
    event = threading.Event()
    store.update_thread_state("chat", execution_status="in_progress")
    deps._register_query_cancellation("request-12345", "chat", event)
    threading.Thread(daemon=True, target=lambda: (event.wait(5), deps._release_query_cancellation("request-12345", event))).start()
    assert stop.close_turns(4) is True
    assert event.is_set() and store.queue_paused("chat")
    assert not stop.paused()  # quitting is not "Stop everything": routines run again after the restart


def test_quitting_records_a_message_that_still_waited_and_keeps_its_follow_up(store, shutdown, monkeypatch):
    """A message waits behind another run in its chat, with a follow-up held for it. Both are on disk once the turns
    are closed, however slow the disk is."""
    from agent.lean import steering

    client = HalfWritten(lingers=0.7)  # so the message gives up its wait first
    _start(monkeypatch, client, message="The routine.")
    assert client.started.wait(20)
    events, cancel = [], threading.Event()
    deps._register_query_cancellation("request-waits", "chat", cancel)
    waiting, _, _ = _start(monkeypatch, client, events, cancel, message="My question.", request_id="request-waits")
    _until(lambda: any(e["type"] == "session_wait" for e in events))
    steering.add("chat", "In French, please.", request_id="request-waits")
    run_turn = runtime.LeanSession._run_turn

    def slow_turn(self, *args, **kwargs):
        time.sleep(1)
        return run_turn(self, *args, **kwargs)

    monkeypatch.setattr(runtime.LeanSession, "_run_turn", slow_turn)
    # What the stream's collector does once the worker is done (api/routes/chat.py).
    threading.Thread(daemon=True, target=lambda: (
        waiting.join(10), deps._release_query_cancellation("request-waits", cancel))).start()
    assert stop.close_turns(10) is True
    assert {row.query: row.status for row in store.list_executions("chat")} == {
        "The routine.": "canceled", "My question.": "canceled"}
    assert [row["message"] for row in store.list_queued_turns("chat")] == ["In French, please."]
    assert store.queue_paused("chat")


def test_a_held_follow_up_is_waited_for_after_its_message_is_recorded(store, shutdown, monkeypatch):
    from agent.lean import steering

    cancel, queued = threading.Event(), []
    deps._register_query_cancellation("request-waits", "chat", cancel)
    monkeypatch.setattr(steering, "request_over", lambda *_: (time.sleep(0.5), queued.append(True)))
    threading.Thread(daemon=True, target=lambda: (
        cancel.wait(5), deps._release_query_cancellation("request-waits", cancel))).start()
    assert stop.close_turns(10) is True
    assert queued == [True]


def test_a_turn_that_does_not_stop_is_not_waited_for_longer_than_the_limit(shutdown):
    began = time.monotonic()
    with stop.tracking(threading.Event()):
        assert stop.close_turns(0.4) is False
    assert time.monotonic() - began < 2


# ── the next start ──────────────────────────────────────────────────────

def _execution(store, chat, status="running", **extra):
    return store.create_execution(request_id=f"r-{chat}", kind="query", thread_id=chat, source="web", status="running",
                                  query="build it", user_message="build it", intent="lean", **extra)


def test_a_turn_left_running_by_a_kill_is_closed_at_the_next_start(tmp_path, monkeypatch):
    before = state.StateStore(tmp_path / "state")
    killed = _execution(before, "killed")
    before.create_tool_run(turn_id=killed.id, tool_name="terminal", session_id="killed", run_id="t1")
    done = _execution(before, "done")
    before.update_execution(done.id, status="completed", success=True)
    before._db.close()

    after = state.StateStore(tmp_path / "state")
    assert after.interrupt_running_executions() == 1
    turn = after.session_timeline("killed")["turns"][0]
    assert turn["status"] == "canceled" and turn["execution"]["phase"] == "interrupted"
    assert turn["success"] is False
    assert "EchoSpeak restarted" in turn["error"] and "you stopped" not in turn["error"]
    assert turn["execution"]["metadata"]["outcome"]["reason"] == stop.RESTARTED_REASON
    assert turn["progress"]["open_tool_runs"] == 0
    thread = after.get_thread_state("killed")
    assert (thread.execution_status, thread.current_execution_id, thread.active_turn_id) == ("cancelled", "", "")
    assert after.get_execution(done.id).status == "completed" and not after.get_execution(done.id).error
    # Nothing was started again, and a second start finds nothing to do.
    assert len(after.list_executions("killed")) == 1
    assert after.interrupt_running_executions() == 0


def test_the_next_turn_is_told_that_the_last_one_was_cut_off(tmp_path):
    from agent.lean import work_record

    store = state.StateStore(tmp_path / "state")
    _execution(store, "killed")
    store.interrupt_running_executions()
    assert "EchoSpeak restarted" in work_record.unfinished(store.session_timeline("killed")["turns"][0])
