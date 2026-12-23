"""Requests from other apps (signed webhooks, A2A tasks): they don't freeze EchoSpeak, and a repeated webhook runs once."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agent import a2a, routines, state
from agent.lean import automations, personas
from api.routes import channels
from config import config

BODY = b'{"build": 1}'


@pytest.fixture
def app(tmp_path, monkeypatch):
    manager = routines.RoutineManager(tmp_path / "routines")
    monkeypatch.setattr(routines, "_routine_manager", manager)
    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    monkeypatch.setattr(personas, "_STORE", personas.PersonaStore(tmp_path / "agents.json"))
    channels._webhook_runs.clear()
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


# ── a repeated webhook: never a second run, as before, and now the answer says so ──
@pytest.fixture
def turns(app, monkeypatch):
    """The real path into the work ledger, which is what keeps an event from running twice; only the model is a stand-in."""
    seen: list = []

    def turn(agent, *, session_id, work_id, untrusted_sources=(), **kwargs):
        ledger = state.get_state_store().coordination
        work = ledger.claim(work_id, session_id=session_id)
        seen.append(untrusted_sources)
        return {"success": True, "response": "done", "work": ledger.finish(work, status="completed", result="done")}

    monkeypatch.setattr(automations, "run_lean_query", turn)
    app.manager.set_run_callback(automations.routine_runner(lambda session_id: None))
    return seen


@pytest.mark.parametrize("body", [BODY, b"", b"{}", b"build=1"])
def test_a_repeated_webhook_runs_once_and_says_so(app, turns, body):
    assert _post(app, body) == {"ok": True, "triggered": "Build report"}
    again = _post(app, body)
    assert turns == [["webhook"]]  # one run, still marked as outside content
    assert again["duplicate"] is True and "triggered" not in again
    assert app.manager.get_routine(app.routine.id).run_count == 1


def test_a_webhook_that_ran_before_this_version_stays_blocked(app, turns):
    """The event's identity is unchanged, so an old request can't run once more after an update."""
    from agent.coordination import digest

    app.manager.run_routine(app.routine.id, payload={"build": 1},
                            event_id="signed-webhook:" + digest([app.routine.id, {"build": 1}]))
    assert _post(app)["duplicate"] is True and len(turns) == 1


def test_a_repeat_stays_blocked_days_later(app, turns):
    _post(app)
    store = state.get_state_store()

    def older(data):
        for work in data["works"].values():
            for key in [k for k, v in work.items() if k.endswith("_at") and isinstance(v, (int, float)) and v]:
                work[key] -= 20 * 86400

    store.coordination._tx(older)
    assert _post(app)["duplicate"] is True and len(turns) == 1


def test_an_unsigned_delivery_id_cannot_make_a_replay_look_new(app, turns):
    _post(app, **{"x-github-delivery": "one"})
    assert _post(app, **{"x-github-delivery": "two"})["duplicate"] is True
    assert len(turns) == 1


def test_different_webhooks_each_run(app, turns):
    assert [_post(app, body).get("triggered") for body in (b'{"build": 1}', b'{"build": 2}')] == ["Build report"] * 2
    assert len(turns) == 2


def test_copies_at_the_same_moment_run_once(app, turns):
    async def together():
        async with _client(app) as client:
            return await asyncio.gather(*[client.post("/webhooks/build", **_signed(BODY)) for _ in range(5)])

    answers = [r.json() for r in asyncio.run(together())]
    _settle()
    assert len(turns) == 1 and sum("triggered" in a for a in answers) == 1


def test_a_repeat_while_the_first_still_runs_is_not_started(app):
    started, finish = threading.Event(), threading.Event()
    app.manager.set_run_callback(lambda routine: app.runs.append(1) or _slow(started, finish) or {"success": True})
    assert _post_without_waiting(app)["triggered"] and started.wait(2)
    assert _post_without_waiting(app)["duplicate"] is True
    finish.set()
    _settle()
    assert app.runs == [1]


def test_a_repeat_is_still_recognised_after_a_restart(app, turns, monkeypatch, tmp_path):
    _post(app)
    restarted = routines.RoutineManager(app.manager.routines_dir)
    restarted.set_run_callback(app.manager._on_run)
    monkeypatch.setattr(routines, "_routine_manager", restarted)
    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    channels._webhook_runs.clear()
    assert _post(app)["duplicate"] is True and len(turns) == 1


def test_a_webhook_that_could_not_start_can_be_sent_again(app, turns, monkeypatch):
    from agent.lean import stop

    with monkeypatch.context() as stopped:
        stopped.setattr(stop, "paused", lambda: True)  # Stop everything is on: nothing was run
        _post(app)
    assert turns == []
    assert _post(app) == {"ok": True, "triggered": "Build report"} and len(turns) == 1


def test_a_run_that_crashes_leaves_its_place_free(app):
    def crash(routine):
        raise RuntimeError("no model")

    app.manager.set_run_callback(crash)
    _post(app)
    assert channels._webhook_runs == set()


def test_a_burst_is_refused_above_the_limit_and_can_be_sent_again(app):
    gate, live = threading.Event(), []
    app.manager.set_run_callback(lambda routine: live.append(1) or gate.wait(5) and {"success": True})
    bodies = [b'{"n": %d}' % n for n in range(channels.MAX_WEBHOOK_RUNS + 4)]

    async def burst():
        async with _client(app) as client:
            return [await client.post("/webhooks/build", **_signed(body)) for body in bodies]

    answers = asyncio.run(burst())
    assert [r.status_code for r in answers] == [200] * channels.MAX_WEBHOOK_RUNS + [503] * 4
    assert answers[-1].headers["retry-after"] == "60"
    gate.set()
    _settle()
    assert len(live) == channels.MAX_WEBHOOK_RUNS
    assert _post(app, bodies[-1])["triggered"] == "Build report"  # refused, so not a repeat
