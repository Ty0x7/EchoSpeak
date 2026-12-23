"""Failed sign-ins are rate limited on every route, and never get in the way of a caller with the right key."""

from __future__ import annotations

from collections import defaultdict

import pytest
from starlette.testclient import TestClient

KEY = "the-owner-key"
KEYED = {"X-EchoSpeak-Key": KEY}
WRONG = {"X-EchoSpeak-Key": "wrong"}
ROUTES = [
    ("GET", "/threads"),
    ("GET", "/settings"),
    ("GET", "/history"),
    ("GET", "/gateway/status"),
    ("GET", "/startup/readiness"),
    ("POST", "/query/stream"),
]


@pytest.fixture
def server(monkeypatch):
    """The real middlewares in front of a stand-in for every route."""
    from fastapi.responses import JSONResponse

    from api import server as mod

    async def answer(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    monkeypatch.setattr(mod, "_rate_limits", defaultdict(list))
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


def _codes(client, method, path, headers, times):
    return [client.request(method, path, headers=headers).status_code for _ in range(times)]


@pytest.mark.parametrize("ip", ["127.0.0.1", "203.0.113.9"])
@pytest.mark.parametrize("method,path", ROUTES)
def test_failed_sign_ins_are_limited_on_every_route(server, ip, method, path):
    assert _codes(_client(server, ip), method, path, WRONG, 7) == [401] * 5 + [429] * 2


def test_failed_sign_ins_share_one_limit_across_routes_and_headers(server):
    client = _client(server, "203.0.113.9")
    headers = [WRONG, {"X-Api-Key": "a"}, {"X-Admin-Key": "b"}, {"Authorization": "Bearer c"}, WRONG]
    codes = [client.request(method, path, headers=h).status_code for (method, path), h in zip(ROUTES, headers)]
    assert codes == [401] * 5
    refused = client.get("/memory", headers=WRONG)
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert int(refused.headers["Retry-After"]) > 0


@pytest.mark.parametrize("ip", ["127.0.0.1", "203.0.113.9"])
@pytest.mark.parametrize("method,path", ROUTES)
def test_the_right_key_works_while_wrong_ones_are_refused(server, ip, method, path):
    client = _client(server, ip)
    assert _codes(client, method, path, WRONG, 8)[-1] == 429
    assert client.request(method, path, headers=KEYED).status_code == 200
    assert client.request(method, path, headers=WRONG).status_code == 429


def test_a_key_with_accents_is_a_failed_sign_in_like_any_other(server):
    client = _client(server)
    assert _codes(client, "GET", "/threads", {"X-EchoSpeak-Key": "clé".encode()}, 6) == [401] * 5 + [429]


def test_the_right_key_is_not_limited_on_safe_reads(server):
    assert set(_codes(_client(server), "GET", "/threads", KEYED, 20)) == {200}


def test_this_computer_needs_no_key_when_the_bypass_is_on(server, monkeypatch):
    monkeypatch.setattr(server.config, "api_auth_localhost_bypass", True)
    client = _client(server)
    for headers in ({}, WRONG):
        assert set(_codes(client, "GET", "/threads", headers, 20)) == {200}


def test_polling_without_a_key_is_not_a_failed_sign_in(server):
    """The app may ask before it has its key; that must not count against it."""
    client = _client(server)
    assert set(_codes(client, "GET", "/threads", {}, 20)) == {401}
    assert client.get("/threads", headers=WRONG).status_code == 401
    assert client.get("/threads", headers=KEYED).status_code == 200


def test_start_up_polling_with_an_old_key_stays_under_the_real_limit(server, monkeypatch):
    """The desktop app asks about every 750 ms while the backend starts: 80 times a minute."""
    monkeypatch.setattr(server, "RATE_LIMIT_REQUESTS", 240)
    client = _client(server)
    assert set(_codes(client, "GET", "/startup/readiness", WRONG, 80)) == {401}
    assert client.get("/startup/readiness", headers=KEYED).status_code == 200


def test_another_agents_own_key_is_not_a_failed_sign_in(server):
    client = _client(server)
    assert _codes(client, "POST", "/a2a", {"Authorization": "Bearer its-own-key"}, 5) == [200] * 5
    assert client.get("/threads", headers=WRONG).status_code == 401


def test_requests_with_the_right_key_or_none_are_limited_as_before(server):
    assert _codes(_client(server), "POST", "/query/stream", KEYED, 7) == [200] * 5 + [429] * 2
    assert _codes(_client(server, "203.0.113.9"), "POST", "/query/stream", {}, 7) == [401] * 5 + [429] * 2
