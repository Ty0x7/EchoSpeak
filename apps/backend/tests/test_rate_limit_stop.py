"""The app's own polling must not use up the request limit, and Stop must work even when it is used up."""

from __future__ import annotations

from collections import OrderedDict, defaultdict

import pytest
from starlette.testclient import TestClient

from tests.route_paths import iter_routes

KEY = "the-owner-key"
# The desktop shell runs the backend this way: every request from the app carries a key.
KEYED = {"X-EchoSpeak-Key": KEY}

STOP_ROUTES = [
    "/lean/stop-all",
    "/lean/terminal/stop-servers",
    "/query/cancel",
    "/lean/approvals/some-id",
    "/lean/work/some-id",
    "/echo-code/external-sessions/some-id/stop",
    "/echo-code/external-sessions/some-id/approvals/some-id",
    "/media-runtime/voice/speak/cancel",
    "/media-runtime/voice/turns/some-id/cancel",
    "/creations/jobs/some-id/cancel",
]
POLLS = [
    ("GET", "/media-runtime/voice/speak/state"),
    ("GET", "/lean/stop-status"),
    ("GET", "/lean/task-list"),
    ("GET", "/lean/approvals"),
    ("POST", "/lean/notifications/claim"),
    ("OPTIONS", "/lean/stop-all"),
]


@pytest.fixture
def server(monkeypatch):
    """The real middlewares in front of a stand-in for every route, so nothing is stopped for real."""
    from fastapi.responses import JSONResponse

    from api import server as mod

    async def answer(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    monkeypatch.setattr(mod, "_rate_limits", defaultdict(list))
    monkeypatch.setattr(mod, "_wrong_keys", OrderedDict())
    monkeypatch.setattr(mod, "_signed_in", OrderedDict())
    monkeypatch.setattr(mod, "RATE_LIMIT_REQUESTS", 5)
    monkeypatch.setattr(mod.app.router, "middleware_stack", answer)
    monkeypatch.setattr(mod.app, "middleware_stack", None)
    monkeypatch.setattr(mod.config, "api_auth_enabled", True)
    monkeypatch.setattr(mod.config, "api_auth_key", KEY)
    monkeypatch.setattr(mod.config, "api_auth_localhost_bypass", False)
    yield mod
    mod.app.middleware_stack = None


def _client(server, ip="127.0.0.1"):
    return TestClient(server.app, base_url="http://127.0.0.1", client=(ip, 5000))


def _use_up(client, headers):
    codes = [client.post("/query/stream", headers=headers).status_code for _ in range(6)]
    assert codes[-1] == 429
    return codes


@pytest.mark.parametrize("method,path", POLLS)
def test_polling_leaves_the_limit_for_real_requests(server, method, path):
    client = _client(server)
    assert {client.request(method, path, headers=KEYED).status_code for _ in range(20)} == {200}
    assert client.post("/query/stream", headers=KEYED).status_code == 200


@pytest.mark.parametrize("path", STOP_ROUTES)
def test_stop_and_approval_answers_work_when_the_limit_is_used_up(server, path):
    client = _client(server)
    assert _use_up(client, KEYED)[:5] == [200] * 5
    assert client.post(path, headers=KEYED).status_code == 200


def test_stop_works_without_a_key_on_this_computer_when_none_is_needed(server, monkeypatch):
    monkeypatch.setattr(server.config, "api_auth_localhost_bypass", True)
    client = _client(server)
    _use_up(client, {})
    assert client.post("/lean/stop-all").status_code == 200


def test_every_stop_and_cancel_route_is_covered(server):
    """A stop route added later is covered by its name."""
    paths = [path for path, route in iter_routes(server.app) if "POST" in (getattr(route, "methods", None) or ())]
    stops = [p for p in paths if p.rsplit("/", 1)[-1] in {"cancel", "stop", "stop-all", "stop-servers", "reject", "dismiss"}]
    assert len(stops) >= 10
    for path in stops:
        assert server._OWNER_CONTROL.search(path), path


@pytest.mark.parametrize("ip", ["127.0.0.1", "203.0.113.9"])
def test_callers_without_the_key_are_still_limited(server, ip):
    client = _client(server, ip)
    for headers in ({}, {"X-EchoSpeak-Key": "wrong"}):
        server._rate_limits.clear()
        codes = [client.post("/lean/stop-all", headers=headers).status_code for _ in range(7)]
        assert codes == [401] * 5 + [429] * 2
        server._rate_limits.clear()
        codes = [client.get("/lean/stop-status", headers=headers).status_code for _ in range(7)]
        assert codes == [401] * 5 + [429] * 2


def test_key_guessing_cannot_use_the_stop_route(server):
    """After too many wrong keys, the right one must not stand out by getting through."""
    client = _client(server, "203.0.113.9")
    for guess in range(8):
        client.post("/lean/stop-all", headers={"X-EchoSpeak-Key": f"wrong-{guess}"})
    assert client.post("/lean/stop-all", headers=KEYED).status_code == 429


def test_another_agents_own_key_does_not_count_as_a_guess(server):
    client = _client(server)
    for _ in range(8):
        client.post("/a2a", headers={"Authorization": "Bearer its-own-key"})
    assert client.post("/lean/stop-all", headers=KEYED).status_code == 200


def test_work_that_costs_something_is_not_a_poll(server):
    for path in ("/query", "/lean/search", "/doctor", "/workbench/p/pull-requests", "/creations/providers"):
        assert not server._APP_POLLS.fullmatch(path), path


def test_messages_are_still_limited(server):
    assert _use_up(_client(server), KEYED) == [200] * 5 + [429]
    assert _use_up(_client(server, "203.0.113.9"), KEYED) == [200] * 5 + [429]
