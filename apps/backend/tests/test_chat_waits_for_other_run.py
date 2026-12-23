"""A message sent while a routine, a check-in or a channel turn is running in the same chat waits for it."""

import asyncio
import json
import threading
import time

import pytest
from fastapi import HTTPException

from agent.lean import runtime, steering
from agent.state import get_state_store
from agent.threads import get_thread_manager
from api import deps
from api.routes import chat
from config import config


@pytest.fixture
def busy_chat(monkeypatch):
    """A chat whose turn is held by something else, with the shortest start-up limit the stream allows."""
    monkeypatch.setattr(config, "stream_startup_timeout_seconds", 1.0)
    monkeypatch.setattr(chat, "get_agent", lambda _thread: object())
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    release, held = threading.Event(), threading.Event()

    def other_turn():
        with runtime._session_lock(thread):
            held.set()
            release.wait(30)

    worker = threading.Thread(target=other_turn, daemon=True)
    worker.start()
    assert held.wait(5)
    yield thread, release
    release.set()
    worker.join(5)


def _answer(monkeypatch):
    ran = []

    def run(self, message, *, persona_id):
        ran.append((message, self.cancel.is_set()))
        self.emit({"type": "run_start", "execution_id": ""})
        return {"response": "hello", "success": True, "messages": [], "execution_id": ""}

    monkeypatch.setattr(runtime.LeanSession, "_run_locked", run)
    return ran


async def _collect(response, on_event):
    events = []
    async for raw in response.body_iterator:
        events.append(json.loads(raw))
        await on_event(events[-1])
    return events


def test_the_message_waits_says_so_and_is_answered(monkeypatch, busy_chat):
    thread, release = busy_chat
    ran = _answer(monkeypatch)

    async def scenario():
        response = await chat.query_stream(chat.QueryRequest(message="are you there?", thread_id=thread))
        # Well past the start-up limit, which is for a model that doesn't answer.
        asyncio.get_running_loop().call_later(2.0, release.set)
        return await _collect(response, lambda _event: asyncio.sleep(0))

    events = asyncio.run(asyncio.wait_for(scenario(), 15))
    kinds = [event["type"] for event in events]
    assert "error" not in kinds and kinds[0] == "session_wait" and "run_start" in kinds
    assert next(e for e in events if e["type"] == "final")["response"] == "hello"
    assert events[-1]["status"] == "completed"
    assert ran == [("are you there?", False)]


def test_stop_ends_the_wait_at_once_and_the_message_stays_in_the_chat(monkeypatch, busy_chat):
    thread, release = busy_chat
    ran = _answer(monkeypatch)

    async def scenario():
        response = await chat.query_stream(chat.QueryRequest(message="never mind", thread_id=thread))

        async def stop(event):
            if event["type"] == "session_wait":
                result = await chat.cancel_query(chat.QueryCancelRequest(request_id=event["request_id"], thread_id=thread))
                assert result["cancelled"] is True

        return await _collect(response, stop)

    started = time.monotonic()
    events = asyncio.run(asyncio.wait_for(scenario(), 15))
    assert time.monotonic() - started < 5 and not release.is_set()
    assert [e["type"] for e in events[:2]] == ["session_wait", "final"]   # stopped, not timed out with an error
    assert events[-1]["type"] == "journal_done" and events[-1]["status"] == "cancelled"
    assert "run_start" not in [event["type"] for event in events] and ran == []

    # The other turn is untouched; when it ends, the stopped message is filed as stopped, never answered.
    release.set()
    deadline = time.monotonic() + 5
    while not ran and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ran == [("never mind", True)]


def test_a_stopped_wait_is_recorded_as_stopped(busy_chat):
    thread, release = busy_chat
    cancel = threading.Event()
    cancel.set()
    events = []
    session = runtime.LeanSession(agent=None, session_id=thread, request_id="r-stopped", emit=events.append, cancel=cancel)
    result = session.run("never mind")
    assert result["success"] is False and [e["type"] for e in events] == ["session_wait"]
    assert get_state_store().list_executions(thread) == []   # nothing recorded over the running turn
    release.set()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        rows = get_state_store().list_executions(thread)
        if rows and rows[0].status != "running":
            break
        time.sleep(0.05)
    assert [(row.query, row.status) for row in rows] == [("never mind", "canceled")]


def test_a_free_chat_starts_without_a_wait(monkeypatch):
    _answer(monkeypatch)
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    events = []
    session = runtime.LeanSession(agent=None, session_id=thread, request_id="r-free", emit=events.append,
                                  cancel=threading.Event())
    assert session.run("hi")["response"] == "hello"
    assert [event["type"] for event in events] == ["run_start"]
    # And it left the chat free for the next turn.
    assert session.run("again")["success"] is True
    free = []

    def next_turn():
        lock = runtime._session_lock(thread)
        free.append(lock.wait(lock.join_line(), 0))
        lock.release()

    checker = threading.Thread(target=next_turn)
    checker.start()
    checker.join()
    assert free == [True]


def _send(thread, message):
    """One message on its own thread, returned once it waits."""
    waiting, cancel = threading.Event(), threading.Event()
    session = runtime.LeanSession(agent=None, session_id=thread, request_id=message, cancel=cancel,
                                  emit=lambda event: waiting.set() if event["type"] == "session_wait" else None)
    worker = threading.Thread(target=session.run, args=(message,), daemon=True)
    worker.start()
    assert waiting.wait(5)
    return worker, cancel


@pytest.mark.parametrize("delay", [0.05, 0.1, 0.15, 0.2])
def test_waiting_messages_run_in_the_order_they_were_sent(monkeypatch, busy_chat, delay):
    thread, release = busy_chat
    ran = _answer(monkeypatch)
    workers = []
    for message in ("one", "two", "three"):
        workers.append(_send(thread, message)[0])
        time.sleep(0.07)
    time.sleep(delay)
    release.set()
    for worker in workers:
        worker.join(5)
    assert [message for message, _ in ran] == ["one", "two", "three"]


def test_a_stopped_message_keeps_its_place_and_does_not_block_the_next(monkeypatch, busy_chat):
    thread, release = busy_chat
    ran = _answer(monkeypatch)
    first, cancel = _send(thread, "one")
    second, _ = _send(thread, "two")
    cancel.set()
    first.join(5)
    assert not first.is_alive() and ran == []
    release.set()
    second.join(5)
    assert ran == [("one", True), ("two", False)]


def test_a_wait_that_fails_does_not_block_the_chat(monkeypatch, busy_chat):
    thread, release = busy_chat
    ran = _answer(monkeypatch)

    def broken(_event):
        raise RuntimeError("the client is gone")

    session = runtime.LeanSession(agent=None, session_id=thread, request_id="r", emit=lambda _event: None,
                                  cancel=threading.Event())
    monkeypatch.setattr(session, "emit", broken)
    with pytest.raises(RuntimeError):
        session.run("lost")
    worker, _ = _send(thread, "next")
    release.set()
    worker.join(5)
    assert ran == [("next", False)]


@pytest.fixture
def routine_and_message(monkeypatch):
    """A routine running in the chat and a message waiting behind it. Each turn reads its steers when told to go on."""
    monkeypatch.setattr(chat, "get_agent", lambda _thread: object())
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    go_on, running, read = threading.Event(), threading.Event(), {}

    def run(self, message, *, persona_id):
        running.set()
        assert go_on.wait(20)
        # Like the real loop, a stopped turn ends before it reads its steers.
        read[message] = [] if self.cancel.is_set() else [row["text"] for row in steering.take(self.session_id)]
        return {"response": "ok", "success": True, "messages": [], "execution_id": ""}

    monkeypatch.setattr(runtime.LeanSession, "_run_locked", run)
    routine = runtime.LeanSession(agent=None, session_id=thread, request_id="routine-1", emit=lambda _event: None,
                                  cancel=threading.Event())
    worker = threading.Thread(target=routine.run, args=("routine",), daemon=True)
    worker.start()
    assert running.wait(5)
    yield thread, go_on, read
    go_on.set()
    worker.join(5)


def _steer(thread, text):
    return chat.steer_query(chat.QuerySteerRequest(thread_id=thread, message=text))


def _queued(thread):
    return [row["message"] for row in get_state_store().list_queued_turns(thread)]


def test_a_follow_up_during_the_wait_goes_to_the_waiting_message(routine_and_message):
    thread, go_on, read = routine_and_message

    async def scenario():
        response = await chat.query_stream(chat.QueryRequest(message="mine", thread_id=thread))

        async def on_event(event):
            if event["type"] == "session_wait":
                assert (await _steer(thread, "in French, please"))["pending"] == 1
                go_on.set()
        return await _collect(response, on_event)

    asyncio.run(asyncio.wait_for(scenario(), 15))
    assert read == {"routine": [], "mine": ["in French, please"]}
    assert _queued(thread) == []


def test_a_follow_up_to_a_message_stopped_while_it_waited_is_queued(routine_and_message):
    thread, go_on, read = routine_and_message

    async def scenario():
        response = await chat.query_stream(chat.QueryRequest(message="mine", thread_id=thread, client_request_id="req-follow"))

        async def on_event(event):
            if event["type"] == "session_wait":
                await _steer(thread, "in French, please")
                await chat.cancel_query(chat.QueryCancelRequest(thread_id=thread, request_id="req-follow"))
        return await _collect(response, on_event)

    asyncio.run(asyncio.wait_for(scenario(), 15))
    go_on.set()
    deadline = time.monotonic() + 5
    while "mine" not in read and time.monotonic() < deadline:
        time.sleep(0.05)
    assert read["routine"] == [] and _queued(thread) == ["in French, please"]


def test_a_stopped_message_that_runs_before_its_follow_up_is_queued_does_not_take_it(monkeypatch, busy_chat):
    """The stream ends just before the held follow-up is queued. Here the other turn ends in between, so the stopped
    message's own turn, the real one, comes first."""
    thread, release = busy_chat
    order, queue_held, real_turn = [], steering.request_over, runtime.LeanSession._run_turn

    def turn(self, message, **kwargs):
        try:
            return real_turn(self, message, **kwargs)
        finally:
            order.append(message)

    def late(session_id, request_id):
        release.set()
        deadline = time.monotonic() + 10
        while not order and time.monotonic() < deadline:
            time.sleep(0.02)
        queued = queue_held(session_id, request_id)
        order.append("queued")
        return queued

    monkeypatch.setattr(runtime.LeanSession, "_run_turn", turn)
    monkeypatch.setattr(steering, "request_over", late)

    async def scenario():
        response = await chat.query_stream(chat.QueryRequest(message="mine", thread_id=thread, client_request_id="req-late"))

        async def on_event(event):
            if event["type"] == "session_wait":
                await _steer(thread, "in French, please")
                await chat.cancel_query(chat.QueryCancelRequest(thread_id=thread, request_id="req-late"))
        return await _collect(response, on_event)

    asyncio.run(asyncio.wait_for(scenario(), 15))
    deadline = time.monotonic() + 12
    while len(order) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert order == ["mine", "queued"]
    assert _queued(thread) == ["in French, please"]


def test_a_follow_up_to_the_users_own_run_is_not_kept_for_a_waiting_routine(monkeypatch):
    monkeypatch.setattr(chat, "get_agent", lambda _thread: object())
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    read = {}

    def run(self, message, *, persona_id):
        if message == "mine":
            _send(thread, "routine")
            asyncio.run(_steer(thread, "shorter"))
        read[message] = [row["text"] for row in steering.take(self.session_id)]
        return {"response": "ok", "success": True, "messages": [], "execution_id": ""}

    monkeypatch.setattr(runtime.LeanSession, "_run_locked", run)

    async def scenario():
        return await _collect(await chat.query_stream(chat.QueryRequest(message="mine", thread_id=thread)),
                              lambda _event: asyncio.sleep(0))

    asyncio.run(asyncio.wait_for(scenario(), 15))
    assert read["mine"] == ["shorter"]


@pytest.fixture
def two_clients(monkeypatch):
    """The user's message A runs, and B waits behind it, sent by a client on a route that takes a second message
    (/query, the gateway; /query/stream refuses one)."""
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    go_on, running, read = threading.Event(), threading.Event(), {}

    def run(self, message, *, persona_id):
        running.set()
        assert go_on.wait(20)
        read[message] = [row["text"] for row in steering.take(self.session_id)]
        return {"response": "ok", "success": True, "messages": [], "execution_id": ""}

    monkeypatch.setattr(runtime.LeanSession, "_run_locked", run)
    workers = []

    def send(message):
        request_id, cancel, waits = f"{thread}-{message}", threading.Event(), threading.Event()
        deps._register_query_cancellation(request_id, thread, cancel)

        def client():
            try:
                runtime.LeanSession(agent=None, session_id=thread, request_id=request_id, cancel=cancel,
                                    emit=lambda _event: waits.set()).run(message)
            finally:
                deps._release_query_cancellation(request_id, cancel)
        workers.append(threading.Thread(target=client, daemon=True))
        workers[-1].start()
        return waits

    def play(during_the_wait):
        send("A")
        assert running.wait(5) and send("B").wait(5)
        try:
            asyncio.run(during_the_wait(thread))
        finally:
            go_on.set()
            for worker in workers:
                worker.join(5)
        return read
    return play


def test_a_follow_up_goes_to_the_users_running_message_not_to_another_clients_waiting_one(two_clients):
    assert two_clients(lambda thread: _steer(thread, "stop editing that file")) == {"A": ["stop editing that file"], "B": []}


@pytest.mark.parametrize("target", ["A", "B"])
def test_a_client_can_say_which_message_the_follow_up_is_for(two_clients, target):
    async def steer(thread):
        await chat.steer_query(chat.QuerySteerRequest(thread_id=thread, message="shorter", request_id=f"{thread}-{target}"))
    assert two_clients(steer) == {"A": [], "B": [], target: ["shorter"]}


def test_a_follow_up_for_a_message_that_is_over_is_refused_so_the_client_queues_it(two_clients):
    async def steer(thread):
        with pytest.raises(HTTPException) as over:
            await chat.steer_query(chat.QuerySteerRequest(thread_id=thread, message="shorter", request_id="request-gone"))
        assert over.value.status_code == 409
    assert two_clients(steer) == {"A": [], "B": []}


@pytest.fixture
def turns(monkeypatch):
    """Turns that go on when told to: start(message), end(message), and what each one read."""
    thread = get_thread_manager().create_thread(title="Echo", source="web").thread_id
    read, running, go_on, workers = {}, {}, {}, {}

    def run(self, message, *, persona_id):
        running[message].set()
        assert go_on[message].wait(20)
        if message != "answers without reading":
            read[message] = [row["text"] for row in steering.take(self.session_id)]
        return {"response": "ok", "success": True, "messages": [], "execution_id": ""}

    monkeypatch.setattr(runtime.LeanSession, "_run_locked", run)

    class Turns:
        chat, seen = thread, read

        def open(self, message):
            """The request is accepted; its turn has not started."""
            cancel = threading.Event()
            deps._register_query_cancellation(f"{thread}-{message}", thread, cancel)
            return lambda: deps._release_query_cancellation(f"{thread}-{message}", cancel)

        def start(self, message):
            running[message], go_on[message] = threading.Event(), threading.Event()
            session = runtime.LeanSession(agent=None, session_id=thread, request_id=f"{thread}-{message}",
                                          emit=lambda _event: None, cancel=threading.Event())
            workers[message] = threading.Thread(target=session.run, args=(message,), daemon=True)
            workers[message].start()
            assert running[message].wait(5)

        def end(self, message):
            go_on[message].set()
            workers[message].join(5)

        def steer(self, text):
            assert asyncio.run(_steer(thread, text))["steered"]

    yield Turns()
    for event in go_on.values():
        event.set()
    steering.forget(thread)


def test_a_follow_up_sent_as_the_turn_ends_is_queued(turns):
    release = turns.open("mine")
    turns.start("mine")
    turns.end("mine")
    turns.steer("one more thing")   # the turn is over, its stream has not closed yet
    release()
    assert _queued(turns.chat) == ["one more thing"] and steering.pending(turns.chat) == []


def test_unread_and_late_follow_ups_are_queued_once_and_in_order(turns):
    release = turns.open("answers without reading")
    turns.start("answers without reading")
    turns.steer("first")
    turns.steer("second")
    turns.end("answers without reading")
    turns.steer("third")
    turns.steer("fourth")
    release()
    release()
    assert _queued(turns.chat) == ["first", "second", "third", "fourth"] and steering.pending(turns.chat) == []


def test_a_routine_that_starts_next_does_not_take_a_late_follow_up(turns):
    release = turns.open("mine")
    turns.start("mine")
    turns.end("mine")
    turns.steer("one more thing")
    turns.start("routine")
    release()
    turns.end("routine")
    assert turns.seen == {"mine": [], "routine": []} and _queued(turns.chat) == ["one more thing"]


def test_a_routine_that_starts_first_does_not_take_what_was_sent_for_a_message_about_to_start(turns):
    release = turns.open("mine")
    turns.steer("in French, please")
    turns.start("routine")
    turns.end("routine")
    turns.start("mine")
    turns.end("mine")
    release()
    assert turns.seen == {"routine": [], "mine": ["in French, please"]} and _queued(turns.chat) == []
