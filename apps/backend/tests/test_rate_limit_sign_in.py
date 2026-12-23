"""Failed sign-ins are rate limited on every route. This computer, and an address that signed in before, keep working."""

from __future__ import annotations

import time
from collections import OrderedDict, defaultdict

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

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


AWAY = "203.0.113.9"


@pytest.fixture
def real_server(monkeypatch):
    from api import server as mod

    monkeypatch.setattr(mod, "_rate_limits", defaultdict(list))
    monkeypatch.setattr(mod, "_signed_in", OrderedDict(), raising=False)
    monkeypatch.setattr(mod, "_wrong_keys", OrderedDict(), raising=False)
    monkeypatch.setattr(mod, "RATE_LIMIT_REQUESTS", 5)
    monkeypatch.setattr(mod.config, "api_auth_enabled", True)
    monkeypatch.setattr(mod.config, "api_auth_key", KEY)
    monkeypatch.setattr(mod.config, "api_auth_localhost_bypass", False)
    monkeypatch.setattr(mod.config, "api_trust_proxy_headers", False)
    return mod


@pytest.fixture
def server(real_server, monkeypatch):
    """The real middlewares in front of a stand-in for every route."""
    from fastapi.responses import JSONResponse

    async def answer(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    monkeypatch.setattr(real_server.app.router, "middleware_stack", answer)
    monkeypatch.setattr(real_server.app, "middleware_stack", None)
    yield real_server
    real_server.app.middleware_stack = None


def _client(server, ip="127.0.0.1"):
    return TestClient(server.app, base_url="http://127.0.0.1", client=(ip, 5000))


def _guess(client, times, method="GET", path="/threads"):
    """Different wrong keys, one after another."""
    return [client.request(method, path, headers={"X-EchoSpeak-Key": f"guess-{n}"}).status_code for n in range(times)]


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


@pytest.mark.parametrize("method,path", ROUTES)
def test_a_new_address_waits_after_too_many_failed_sign_ins(server, method, path):
    """Whatever key it sends next, the answer is the same and says how long to wait."""
    client = _client(server, AWAY)
    assert _guess(client, 5, method, path) == [401] * 5
    wrong, right = (client.request(method, path, headers=h) for h in (WRONG, KEYED))
    for answer in (wrong, right):
        assert answer.status_code == 429
        wait = int(answer.headers["Retry-After"])
        assert 0 < wait <= 60
        assert answer.json()["detail"] == f"Too many failed sign-ins from this address. Try again in {wait} seconds."
        assert answer.json()["code"] == "rate_limited"
    assert {k: v for k, v in right.headers.items()} == {k: v for k, v in wrong.headers.items()}
    # Held back on every route, and other addresses are not.
    assert client.get("/memory", headers=KEYED).status_code == 429
    assert _client(server, "203.0.113.10").get("/memory", headers=KEYED).status_code == 200


def test_the_wait_ends(server, monkeypatch):
    monkeypatch.setattr(server, "RATE_LIMIT_WINDOW", 1.0)
    client = _client(server, AWAY)
    _guess(client, 5)
    refused = client.get("/threads", headers=KEYED)
    assert refused.status_code == 429
    assert refused.json()["detail"].endswith("Try again in 1 second.")
    time.sleep(1.1)
    assert client.get("/threads", headers=KEYED).status_code == 200


@pytest.mark.parametrize("ip", ["127.0.0.1", "::1", AWAY])
@pytest.mark.parametrize("method,path", ROUTES)
def test_the_owner_keeps_working_while_wrong_keys_are_refused(server, ip, method, path):
    """This computer always, any other address once it has signed in."""
    client = _client(server, ip)
    if ip == AWAY:
        assert client.get("/threads", headers=KEYED).status_code == 200
    assert _guess(client, 8, method, path) == [401] * 5 + [429] * 3
    assert client.request(method, path, headers=KEYED).status_code == 200
    assert client.request(method, path, headers=WRONG).status_code == 429


def test_an_address_that_signed_in_with_an_old_key_starts_over(server, monkeypatch):
    client = _client(server, AWAY)
    assert client.get("/threads", headers=KEYED).status_code == 200
    monkeypatch.setattr(server.config, "api_auth_key", "a-new-key")
    _guess(client, 5)
    assert client.get("/threads", headers={"X-EchoSpeak-Key": "a-new-key"}).status_code == 429


def test_a_public_path_does_not_count_as_signing_in(server):
    client = _client(server, AWAY)
    _guess(client, 5)
    assert client.get("/health", headers=KEYED).status_code == 200
    assert client.get("/threads", headers=KEYED).status_code == 429


def test_only_so_many_addresses_are_remembered(server, monkeypatch):
    monkeypatch.setattr(server, "SIGN_IN_ADDRESSES", 3)
    monkeypatch.setattr(server, "RATE_LIMIT_WINDOW", 0.2)
    for n in range(6):
        assert _client(server, f"203.0.113.{n}").get("/threads", headers=KEYED).status_code == 200
        assert _client(server, f"198.51.100.{n}").post("/query/stream", headers=WRONG).status_code == 401
        time.sleep(0.1)
    assert list(server._signed_in) == ["203.0.113.3", "203.0.113.4", "203.0.113.5"]
    assert len(server._wrong_keys) <= 3
    assert len(server._rate_limits) <= 12  # three counts for each address of the last two windows


@pytest.mark.parametrize("trusted", [False, True])
def test_a_forwarded_address_counts_only_behind_a_configured_proxy(server, monkeypatch, trusted):
    monkeypatch.setattr(server.config, "api_trust_proxy_headers", trusted)
    client = _client(server, AWAY)
    codes = [client.get("/threads", headers={"X-EchoSpeak-Key": f"guess-{n}", "X-Forwarded-For": f"198.51.100.{n}"}).status_code
             for n in range(7)]
    assert codes == ([401] * 7 if trusted else [401] * 5 + [429] * 2)
    if not trusted:
        for claimed in ("127.0.0.1", "198.51.100.77"):
            assert client.get("/threads", headers={**KEYED, "X-Forwarded-For": claimed}).status_code == 429


SOCKETS = ["/gateway/ws", "/media-runtime/voice/live", "/workbench/p/terminals/t/socket"]


def _socket_opens(client, path, key):
    try:
        with client.websocket_connect(path, headers={"host": "127.0.0.1"}, subprotocols=["echospeak", f"echospeak-auth-{key}"]):
            return True
    except WebSocketDisconnect as closed:
        assert closed.code == 1008
        return False


@pytest.mark.parametrize("path", SOCKETS)
def test_failed_socket_sign_ins_count_too(real_server, path):
    client = _client(real_server, AWAY)
    assert [_socket_opens(client, path, f"guess-{n}") for n in range(5)] == [False] * 5
    assert client.get("/startup/readiness", headers=KEYED).status_code == 429
    assert not _socket_opens(client, "/gateway/ws", KEY)


def test_a_socket_with_the_right_key_opens(real_server):
    for ip in ("127.0.0.1", AWAY):
        client = _client(real_server, ip)
        assert _socket_opens(client, "/gateway/ws", KEY)
        for n in range(6):
            _socket_opens(client, "/gateway/ws", f"guess-{n}")
        assert _socket_opens(client, "/gateway/ws", KEY)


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


def test_reads_with_an_old_key_do_not_hold_up_stop_on_this_computer(server):
    """An old client keeps reading with a wrong key while the owner's own requests have used up the limit."""
    client = _client(server)
    _codes(client, "GET", "/threads", WRONG, 8)
    assert _codes(client, "POST", "/query/stream", KEYED, 6)[-1] == 429
    assert client.post("/lean/stop-all", headers=KEYED).status_code == 200


def test_a_new_address_gets_twenty_failed_sign_ins(server, monkeypatch):
    monkeypatch.setattr(server, "RATE_LIMIT_REQUESTS", 240)
    client = _client(server, AWAY)
    assert _guess(client, 22) == [401] * 20 + [429] * 2
    assert client.get("/threads", headers=KEYED).status_code == 429
    here = _client(server)
    assert _guess(here, 60) == [401] * 60
    assert here.get("/threads", headers=KEYED).status_code == 200


def test_a_device_with_an_old_key_works_as_soon_as_the_key_is_corrected(server, monkeypatch):
    """It polls several times a second. The same wrong key again is one failed sign-in, not hundreds."""
    monkeypatch.setattr(server, "RATE_LIMIT_REQUESTS", 240)
    client = _client(server, AWAY)
    answers = [client.get("/threads", headers=WRONG) for _ in range(300)]
    assert [a.status_code for a in answers] == [401] * 240 + [429] * 60
    assert answers[0].json()["detail"] == "This EchoSpeak key isn't right. Check the key saved on this device."
    assert "Try again in" in answers[-1].json()["detail"]
    assert client.get("/threads", headers=KEYED).status_code == 200


def test_repeating_one_key_does_not_leave_room_for_others(server, monkeypatch):
    """Once repeats are refused, each new wrong key still counts."""
    monkeypatch.setattr(server, "RATE_LIMIT_REQUESTS", 30)
    client = _client(server, AWAY)
    _codes(client, "GET", "/threads", WRONG, 35)
    assert _guess(client, 19) == [429] * 19
    assert client.get("/threads", headers=KEYED).status_code == 429


def test_an_ipv6_network_counts_as_one_address(server):
    guesses = [_client(server, f"2001:db8:0:1::{n:x}").get("/threads", headers={"X-EchoSpeak-Key": f"guess-{n}"}).status_code
               for n in range(1, 8)]
    assert guesses == [401] * 5 + [429] * 2
    assert _client(server, "2001:db8:0:1:ffff::1").get("/threads", headers=KEYED).status_code == 429
    assert _client(server, "2001:db8:0:2::1").get("/threads", headers=KEYED).status_code == 200


def test_only_the_device_that_signed_in_is_remembered_in_an_ipv6_network(server):
    mine, other = _client(server, "2001:db8:0:1::1"), _client(server, "2001:db8:0:1::2")
    assert mine.get("/threads", headers=KEYED).status_code == 200
    _guess(other, 6)
    assert other.get("/threads", headers=KEYED).status_code == 429
    assert mine.get("/threads", headers=KEYED).status_code == 200


def test_many_addresses_cannot_push_out_a_count(server, monkeypatch):
    monkeypatch.setattr(server, "SIGN_IN_ADDRESSES", 4)
    signed_in = _client(server, "192.0.2.1")
    assert signed_in.get("/threads", headers=KEYED).status_code == 200
    held = _client(server, AWAY)
    _guess(held, 5)
    codes = [_client(server, f"198.51.100.{n}").get("/threads", headers=WRONG).status_code for n in range(10)]
    assert codes == [401] * 3 + [429] * 7  # no room for more: new addresses wait
    assert len(server._wrong_keys) == 4
    assert held.get("/threads", headers=KEYED).status_code == 429
    assert signed_in.get("/threads", headers=KEYED).status_code == 200
    assert _client(server).get("/threads", headers=KEYED).status_code == 200
