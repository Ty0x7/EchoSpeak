"""A gateway message whose worker can't start doesn't stay registered as running."""

import pytest
from fastapi.testclient import TestClient

from api import deps
from api.routes import gateway
from api.server import app


def test_a_gateway_message_whose_worker_cannot_start_is_released(monkeypatch):
    client = TestClient(app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000")
    released = []
    real = gateway._release_query_cancellation
    monkeypatch.setattr(gateway, "get_agent", lambda _thread: object())
    monkeypatch.setattr(gateway, "_release_query_cancellation",
                        lambda request_id, event: (released.append((request_id, event.is_set())), real(request_id, event)))

    def no_thread(**_kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(gateway, "_start_agent_thread", no_thread)
    with pytest.raises(Exception):
        with client.websocket_connect("/gateway/ws", headers={"host": "127.0.0.1:8000"}) as ws:
            ws.receive_json()
            ws.send_json({"type": "query", "message": "hello", "request_id": "gateway-start", "thread_id": "gateway"})
            ws.receive_json()
    assert released == [("gateway-start", True)]
    assert "gateway-start" not in deps._ACTIVE_QUERY_CANCELLATIONS
