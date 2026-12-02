from __future__ import annotations

import queue
import threading
import asyncio
from types import SimpleNamespace

import pytest
import api.routes.chat as chat_routes


def test_query_request_accepts_exact_chat_controls():
    from api.routes.chat import QueryRequest

    request = QueryRequest(
        message="hello",
        thread_id="session-a",
        client_request_id="request-1234",
        thinking_enabled=False,
        reasoning_effort="ultra",
    )

    assert request.thinking_enabled is False
    assert request.reasoning_effort == "ultra"


def test_chat_runtime_routes_have_one_owner():
    from api.server import app

    from tests.route_paths import iter_routes

    route_pairs = [
        (method, path)
        for path, route in iter_routes(app)
        for method in list(getattr(route, "methods", None) or [])
    ]
    for method, path in (
        ("POST", "/query"),
        ("POST", "/query/stream"),
        ("POST", "/query/cancel"),
        ("POST", "/query/queue"),
        ("GET", "/query/queue"),
        ("POST", "/query/queue/claim"),
        ("GET", "/provider"),
        ("POST", "/provider/switch"),
        ("GET", "/startup/readiness"),
    ):
        assert route_pairs.count((method, path)) == 1


def test_cancel_matches_exact_session_and_execution(monkeypatch: pytest.MonkeyPatch):
    from api import deps

    event = threading.Event()
    monkeypatch.setitem(deps._ACTIVE_QUERY_CANCELLATIONS, "request-1234", ("session-a", event, "execution-a"))
    result = asyncio.run(
        chat_routes.cancel_query(
            chat_routes.QueryCancelRequest(
                request_id="request-1234",
                thread_id="session-a",
                execution_id="execution-a",
            )
        )
    )

    assert result["cancelled"] is True
    assert event.is_set()


def test_session_queue_is_durable_and_claimed_fifo(tmp_path):
    from agent.state import StateStore

    store = StateStore(tmp_path)
    store.enqueue_turn(
        "session-a",
        message="first",
        client_request_id="queue-request-1",
    )
    store.enqueue_turn(
        "session-a",
        message="second",
        client_request_id="queue-request-2",
    )

    reloaded = StateStore(tmp_path)
    assert [item["message"] for item in reloaded.list_queued_turns("session-a")] == ["first", "second"]
    assert reloaded.claim_queued_turn("session-a")["message"] == "first"
    assert reloaded.claim_queued_turn("session-a")["message"] == "second"
    assert reloaded.claim_queued_turn("session-a") is None


def test_nonstreaming_query_allows_concurrent_session_scoped_cancel(tmp_path, monkeypatch):
    import httpx
    from fastapi import FastAPI
    from agent.state import StateStore
    from api import deps

    app = FastAPI()
    app.include_router(chat_routes.router)
    store = StateStore(tmp_path)
    monkeypatch.setattr(deps, "get_state_store", lambda: store)
    monkeypatch.setattr(chat_routes, "get_state_store", lambda: store)
    monkeypatch.setattr(chat_routes, "_record_session_message", lambda *_: None)
    monkeypatch.setattr("agent.code_tasks.was_cancelled", lambda _: False)
    monkeypatch.setattr("agent.lean.terminal.stop_cancelled_processes",
                        lambda: {"stopped": [], "servers_running": []})
    entered = threading.Event()
    worker = threading.local()

    class SyntheticAgent:
        memory = SimpleNamespace(memory_count=3)

        def process_query(self, message, *, cancel_event, request_id, **kwargs):
            worker.request_id = request_id
            assert kwargs["source"] == "web"
            if message == "wait for stop":
                entered.set()
                return "stopped", cancel_event.wait(3)
            return message, True

        def completed_execution_id_for_current_worker(self):
            assert worker.request_id
            return ""

    monkeypatch.setattr(chat_routes, "get_agent", lambda _: SyntheticAgent())

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            identity = {"thread_id": "session-a", "request_id": "request-synthetic"}
            payload = {"thread_id": "session-a", "client_request_id": identity["request_id"], "include_memory": False}
            turn = asyncio.create_task(client.post("/query", json={**payload, "message": "wait for stop"}))
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                wrong = await client.post("/query/cancel", json={**identity, "thread_id": "session-b"})
                assert wrong.status_code == 409
                stop = await client.post("/query/cancel", json=identity)
                assert stop.json()["cancelled"] is True
            finally:
                result = await turn
            assert result.status_code == 200
            assert result.json()["response"] == "stopped" and result.json()["success"]
            assert (await client.post("/query/cancel", json=identity)).json()["reason"] == "not_active"
            normal = await client.post("/query", json={**payload, "message": "ordinary reply"})
            assert normal.status_code == 200
            body = normal.json()
            assert (body["response"], body["success"], body["request_id"], body["memory_count"]) == (
                "ordinary reply", True, identity["request_id"], 3)

    asyncio.run(exercise())
