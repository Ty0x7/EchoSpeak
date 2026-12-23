"""Small server errors: asking which model a deleted chat uses, and the words for a stopped turn."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from agent import state


@pytest.fixture
def client(tmp_path, monkeypatch):
    from api import server
    from api.routes import settings

    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    monkeypatch.setattr(settings, "_local_setup_chosen", lambda: True)
    monkeypatch.setattr(settings, "_check_provider_readiness", lambda *a, **k: {"ok": True})
    # Not entered as a context manager: the app's start-up jobs stay out of the test.
    return TestClient(server.app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000), raise_server_exceptions=False)


def test_the_provider_of_a_deleted_chat_is_not_found(client):
    store = state.get_state_store()
    assert client.get("/provider?session_id=open-chat").status_code == 200
    store.delete_session("open-chat")
    gone = client.get("/provider?session_id=open-chat")
    assert (gone.status_code, gone.json()) == (404, {"detail": "This conversation was deleted."})
    # The app then asks for the default model, which still answers.
    assert client.get("/provider").status_code == 200


def test_switching_the_model_of_a_deleted_chat_is_not_found(client):
    state.get_state_store().ensure_session_model_binding("open-chat", provider_id="ollama", model_id="m")
    state.get_state_store().delete_session("open-chat")
    reply = client.post("/provider/switch", json={
        "provider": "ollama", "model": "m", "session_id": "open-chat", "expected_revision": 1})
    assert reply.status_code == 404


def test_a_stopped_turn_names_nobody():
    from api.deps import _safe_stream_failure

    assert _safe_stream_failure(RuntimeError("request cancelled")) == "Stopped."
