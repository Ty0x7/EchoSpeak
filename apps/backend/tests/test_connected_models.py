"""One list of every connected model, whichever local server runs it.

Before: a server named in one model's profile offered only that model, so a model added to the same server stayed
invisible; and the readiness check asked only the shared server, so a model on the other one was "not loaded".
"""
from __future__ import annotations

import asyncio
import http.server
import json
import threading

import pytest

from agent import model_runtime
from agent.lean.provider import resolve_endpoint
from api.routes import settings as routes
from config import ModelProvider, config


def _server(ids, key="data"):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            server.hits += 1
            field = "name" if key == "models" else "id"
            body = json.dumps({key: [{field: i, "status": {"value": "loaded" if i.endswith("*") else "unloaded"}} for i in ids]})
            self.send_response(200); self.end_headers(); self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.hits = 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def two_servers(monkeypatch):
    model_runtime._MODEL_SERVERS.clear()
    shared, second = _server(["Bonsai"]), _server(["Qwen4*", "Muse", "nomic-embed"])
    monkeypatch.setattr(config, "model_capability_profiles",
                        {"localai:Qwen4*": {"base_url": f"http://127.0.0.1:{second.server_port}"}})
    monkeypatch.setattr("agent.lean.provider.BUILTIN_LOCAL_PROFILES", {})
    monkeypatch.setattr(config, "use_local_models", True)
    monkeypatch.setattr(config.local, "provider", ModelProvider.LOCALAI)
    monkeypatch.setattr(config.local, "base_url", f"http://127.0.0.1:{shared.server_port}")
    monkeypatch.setattr(config.local, "model_name", "Qwen4*")
    monkeypatch.setattr(routes, "_local_setup_chosen", lambda: True)
    monkeypatch.setattr(routes, "cloud_config", lambda p: type("C", (), {"api_key": "", "model": ""})())
    yield shared, second
    model_runtime._MODEL_SERVERS.clear()
    for server in (shared, second):
        server.shutdown()


def test_a_model_added_to_a_known_server_is_offered_and_reached_without_a_profile(two_servers):
    shared, second = two_servers
    assert model_runtime.list_local_models("localai", config.local.base_url) == ["Bonsai", "Qwen4*", "Muse"]
    assert resolve_endpoint("localai", "Muse").base_url == f"http://127.0.0.1:{second.server_port}/v1"
    assert resolve_endpoint("localai", "Bonsai").base_url == f"http://127.0.0.1:{shared.server_port}/v1"


def test_the_server_is_found_after_a_restart_and_an_unknown_model_is_not_looked_up_every_time(two_servers):
    shared, second = two_servers
    assert resolve_endpoint("localai", "Muse").base_url.startswith(f"http://127.0.0.1:{second.server_port}")   # nothing listed yet
    asked = second.hits
    for _ in range(5):
        assert resolve_endpoint("localai", "never-heard-of-it").base_url.startswith(f"http://127.0.0.1:{shared.server_port}")
    assert second.hits <= asked + 1


def test_a_model_on_the_second_server_is_ready(two_servers):
    for name in ("Qwen4*", "Muse", "Bonsai"):
        assert routes._check_provider_readiness(ModelProvider.LOCALAI, model_id=name)["ok"], name
    assert not routes._check_provider_readiness(ModelProvider.LOCALAI, model_id="gone")["ok"]


def test_one_list_with_the_loaded_model_first_and_no_repeats(two_servers):
    data = asyncio.run(routes.connected_models())
    # A custom address answers for every provider; it is asked once, as the provider the owner chose.
    assert [(m["provider"], m["model"], m["loaded"]) for m in data["models"]] == [
        ("localai", "Qwen4*", True), ("localai", "Bonsai", False), ("localai", "Muse", False)]
    assert data["default"] == {"provider": "localai", "model": "Qwen4*"}


def test_a_cloud_provider_without_a_key_is_never_contacted(two_servers, monkeypatch):
    monkeypatch.setattr(routes, "list_cloud_models", lambda p: pytest.fail(f"asked {p}"))
    assert all(m["local"] for m in asyncio.run(routes.connected_models())["models"])


def test_a_cloud_provider_that_fails_does_not_hide_the_local_models(two_servers, monkeypatch):
    monkeypatch.setattr(routes, "cloud_config", lambda p: type("C", (), {"api_key": "k", "model": ""})())

    def broken(p):
        raise RuntimeError("down")
    monkeypatch.setattr(routes, "list_cloud_models", broken)
    assert len(asyncio.run(routes.connected_models())["models"]) == 3
