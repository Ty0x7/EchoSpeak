"""Requests from other apps (signed webhooks, A2A tasks): they don't freeze EchoSpeak, and a repeated webhook runs once."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agent import a2a, routines
from api.routes import channels
from config import config

BODY = b'{"build": 1}'


class Clock(datetime):
    ahead = timedelta(0)

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + cls.ahead


@pytest.fixture
def app(tmp_path, monkeypatch):
    manager = routines.RoutineManager(tmp_path / "routines")
    monkeypatch.setattr(routines, "_routine_manager", manager)
    monkeypatch.setattr(routines, "datetime", Clock)
    monkeypatch.setattr(Clock, "ahead", timedelta(0))
    monkeypatch.setattr(config, "webhook_enabled", True, raising=False)
    monkeypatch.setattr(channels, "_load_webhook_secret", lambda: "s3cret")
    runs: list = []
    manager.set_run_callback(lambda routine: runs.append(routine.action_config["webhook_body"]) or {"success": True})
    routine = manager.create_routine(name="Build report", trigger_type="webhook", webhook_path="/build", action_config={"query": "q"})
    server = FastAPI()
    server.include_router(channels.router)

    @server.get("/ping")
    async def ping():
        return "pong"

    return SimpleNamespace(server=server, manager=manager, routine=routine, runs=runs)


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app.server), base_url="http://test")


def _signed(body: bytes) -> dict:
    return {"content": body, "headers": {"x-echospeak-signature": hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()}}


def _settle() -> None:
    """Wait for the runs the requests started."""
    for thread in threading.enumerate():
        if thread.name == "webhook-run":
            thread.join(5)


def _post(app, body: bytes = BODY, **headers) -> dict:
    async def post():
        async with _client(app) as client:
            request = _signed(body)
            request["headers"].update(headers)
            return await client.post("/webhooks/build", **request)

    response = asyncio.run(post())
    _settle()
    assert response.status_code == 200
    return response.json()


def _answers_during(app, request, started: threading.Event, finish: threading.Event) -> bool:
    """Whether another request is answered while the one from the other app is still being worked on."""
    async def both():
        async with _client(app) as client:
            inbound = asyncio.create_task(request(client))
            while not started.is_set():
                await asyncio.sleep(0.01)
            answered = (await client.get("/ping")).json() == "pong" and not finish.is_set()
            finish.set()
            await inbound
            return answered

    return asyncio.run(both())


def _slow(started: threading.Event, finish: threading.Event):
    started.set()
    finish.wait(2)  # a frozen event loop can't set it: the wait then ends by itself
    finish.set()


# ── EchoSpeak keeps answering ───────────────────────────────────────────────
def test_a_webhook_run_does_not_freeze_echospeak(app):
    started, finish = threading.Event(), threading.Event()
    app.manager.set_run_callback(lambda routine: _slow(started, finish) or {"success": True})
    assert _answers_during(app, lambda client: client.post("/webhooks/build", **_signed(BODY)), started, finish)
    _settle()
    assert app.manager.get_routine(app.routine.id).run_count == 1


def test_a_webhook_is_answered_before_its_routine_finishes(app):
    started, finish = threading.Event(), threading.Event()
    app.manager.set_run_callback(lambda routine: _slow(started, finish) or {"success": True})
    begun = time.monotonic()
    assert _post_without_waiting(app) == {"ok": True, "triggered": "Build report"}
    assert time.monotonic() - begun < 1.5  # senders give up on a slow answer and send again
    finish.set()
    _settle()


def _post_without_waiting(app) -> dict:
    async def post():
        async with _client(app) as client:
            return (await client.post("/webhooks/build", **_signed(BODY))).json()

    return asyncio.run(post())


@pytest.mark.parametrize("method, message", [
    ("SendMessage", {"parts": [{"text": "hello"}]}),
    ("tasks/send", {"parts": [{"type": "text", "text": "hello"}]}),
])
def test_an_a2a_task_does_not_freeze_echospeak(app, monkeypatch, method, message):
    from api import deps

    started, finish = threading.Event(), threading.Event()
    agent = SimpleNamespace(process_query=lambda text, **kwargs: _slow(started, finish) or (f"done: {text}", True))
    monkeypatch.setattr(deps, "get_agent", lambda thread_id: agent)
    monkeypatch.setattr(a2a, "_task_manager", a2a.A2ATaskManager(), raising=False)
    monkeypatch.setattr(config, "a2a_enabled", True, raising=False)
    monkeypatch.setattr(config, "a2a_auth_key", "key", raising=False)
    replies = []

    async def send(client):
        response = await client.post("/a2a", headers={"authorization": "Bearer key"},
                                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {"message": message}})
        replies.append(response.json())

    assert _answers_during(app, send, started, finish)
    assert "done: hello" in str(replies[0]["result"]) and replies[0]["id"] == 1  # the caller still gets the finished task


# ── a repeated webhook ──────────────────────────────────────────────────────
@pytest.mark.parametrize("body", [BODY, b"", b"{}", b"build=1"])
def test_a_repeated_webhook_runs_once_and_says_so(app, body):
    assert _post(app, body) == {"ok": True, "triggered": "Build report"}
    again = _post(app, body)
    assert len(app.runs) == 1
    assert again["duplicate"] is True and "triggered" not in again


def test_the_same_webhook_runs_again_once_it_is_a_new_event(app, monkeypatch):
    _post(app)
    monkeypatch.setattr(Clock, "ahead", timedelta(minutes=59))
    assert _post(app)["duplicate"] is True
    monkeypatch.setattr(Clock, "ahead", timedelta(minutes=61))
    assert _post(app) == {"ok": True, "triggered": "Build report"}
    assert _post(app)["duplicate"] is True  # and that one is protected in turn
    assert len(app.runs) == 2 and app.manager.get_routine(app.routine.id).run_count == 2


def test_an_unsigned_delivery_id_cannot_make_a_replay_look_new(app):
    _post(app, **{"x-github-delivery": "one"})
    assert _post(app, **{"x-github-delivery": "two"})["duplicate"] is True
    assert len(app.runs) == 1


def test_different_webhooks_each_run(app):
    assert [_post(app, body).get("triggered") for body in (b'{"build": 1}', b'{"build": 2}', b"a=1", b"a=2")] == ["Build report"] * 4


def test_two_copies_at_the_same_moment_run_once(app):
    async def both():
        async with _client(app) as client:
            return await asyncio.gather(*[client.post("/webhooks/build", **_signed(BODY)) for _ in range(5)])

    answers = [r.json() for r in asyncio.run(both())]
    _settle()
    assert len(app.runs) == 1 and sum("triggered" in a for a in answers) == 1


def test_a_repeat_is_still_recognised_after_a_restart(app, monkeypatch):
    _post(app)
    restarted = routines.RoutineManager(app.manager.routines_dir)
    restarted.set_run_callback(lambda routine: app.runs.append("again") or {"success": True})
    monkeypatch.setattr(routines, "_routine_manager", restarted)
    assert _post(app)["duplicate"] is True and len(app.runs) == 1


def test_a_webhook_that_could_not_start_is_not_remembered(app):
    app.manager.set_run_callback(lambda routine: {"deferred": True})  # Stop everything is on: nothing was run
    _post(app)
    app.manager.set_run_callback(lambda routine: app.runs.append("run") or {"success": True})
    assert _post(app) == {"ok": True, "triggered": "Build report"} and app.runs == ["run"]


def test_a_webhook_that_could_not_be_saved_is_not_remembered(app, monkeypatch):
    def full(routine):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(app.manager, "_save_routine", full)
        with pytest.raises(OSError):
            _post(app)
    assert app.runs == []
    assert _post(app) == {"ok": True, "triggered": "Build report"} and len(app.runs) == 1


def test_a_burst_is_refused_above_the_limit_and_can_be_sent_again(app):
    gate, live = threading.Event(), []
    app.manager.set_run_callback(lambda routine: live.append(1) or gate.wait(5) and {"success": True})

    def bodies(count):
        return [b'{"n": %d}' % n for n in range(count)]

    async def burst():
        async with _client(app) as client:
            return [await client.post("/webhooks/build", **_signed(body)) for body in bodies(channels.MAX_WEBHOOK_RUNS + 4)]

    answers = asyncio.run(burst())
    assert [r.status_code for r in answers] == [200] * channels.MAX_WEBHOOK_RUNS + [503] * 4
    assert answers[-1].headers["retry-after"] == "60"
    gate.set()
    _settle()
    assert len(live) == channels.MAX_WEBHOOK_RUNS
    assert _post(app, bodies(channels.MAX_WEBHOOK_RUNS + 4)[-1])["triggered"] == "Build report"  # refused, so not a repeat


def test_the_work_ledger_treats_the_next_event_as_new_work(app, monkeypatch, tmp_path):
    """The whole path: the run's identity in the ledger is what kept an identical body from ever running again."""
    from agent import state
    from agent.lean import automations, personas

    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    monkeypatch.setattr(personas, "_STORE", personas.PersonaStore(tmp_path / "agents.json"))
    turns = []

    def turn(agent, *, session_id, work_id, untrusted_sources=(), **kwargs):
        ledger = state.get_state_store().coordination
        turns.append(untrusted_sources)
        work = ledger.finish(ledger.claim(work_id, session_id=session_id), status="completed", result="done")
        return {"success": True, "response": "done", "work": work}

    monkeypatch.setattr(automations, "run_lean_query", turn)
    app.manager.set_run_callback(automations.routine_runner(lambda session_id: None))
    _post(app), _post(app)
    monkeypatch.setattr(Clock, "ahead", timedelta(minutes=61))
    _post(app)
    assert turns == [["webhook"], ["webhook"]]  # still marked as outside content
