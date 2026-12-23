"""The address used for sign-in and limits is the connection's own, or the one the configured proxy reports."""

from __future__ import annotations

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from api import auth
from config import config

KEY = "the-owner-key"
PROXY = "10.0.0.2"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(config, "api_auth_enabled", True)
    monkeypatch.setattr(config, "api_auth_key", KEY)
    monkeypatch.setattr(config, "api_auth_localhost_bypass", True)
    monkeypatch.setattr(config, "api_trust_proxy_headers", True)
    monkeypatch.setattr(config, "api_trusted_proxy_hops", 1, raising=False)


def _address(*forwarded, client=PROXY):
    headers = [(b"x-forwarded-for", value.encode("latin-1")) for value in forwarded]
    return auth._get_client_ip(Request({"type": "http", "headers": headers, "client": (client, 5000)}))


@pytest.mark.parametrize("forwarded,address", [
    (["203.0.113.9"], "203.0.113.9"),
    (["198.51.100.1, 203.0.113.9"], "203.0.113.9"),
    (["198.51.100.1", "203.0.113.9"], "203.0.113.9"),  # the header can come twice
    (["203.0.113.9:51234"], "203.0.113.9"),
    (["2001:db8::1"], "2001:db8::1"),
    (["[2001:db8::1]:51234"], "2001:db8::1"),
])
def test_the_address_is_the_one_the_proxy_added(forwarded, address):
    assert _address(*forwarded) == address


@pytest.mark.parametrize("forwarded,address", [
    ("192.0.2.7, 198.51.100.1, 203.0.113.9", "198.51.100.1"),
    ("203.0.113.9", "203.0.113.9"),
])
def test_more_than_one_proxy_can_be_configured(monkeypatch, forwarded, address):
    monkeypatch.setattr(config, "api_trusted_proxy_hops", 2, raising=False)
    assert _address(forwarded) == address


@pytest.mark.parametrize("claimed", ["127.0.0.1", "127.8.8.8", "::1", "[::1]:80", "127.0.0.1:80", "localhost", "LOCALHOST"])
def test_a_forwarded_address_is_never_this_computer(claimed):
    address = _address(claimed)
    assert not auth._is_local_client(address)
    assert auth._api_auth_required_for_host(address)
    assert not auth._api_auth_ok({}, address) and auth._api_auth_ok({"x-echospeak-key": KEY}, address)


@pytest.mark.parametrize("claimed", ["", " ", ",", "unknown", "198.51.100.1,", "\xe9"])
@pytest.mark.parametrize("proxy", [PROXY, "127.0.0.1", "::1"])
def test_an_empty_or_odd_header_needs_the_key(claimed, proxy):
    assert auth._api_auth_required_for_host(_address(claimed, client=proxy))


def test_a_direct_request_on_this_computer_keeps_the_bypass():
    assert _address(client="127.0.0.1") == "127.0.0.1"
    assert not auth._api_auth_required_for_host("127.0.0.1")


@pytest.mark.parametrize("client", ["127.0.0.1", "203.0.113.9"])
@pytest.mark.parametrize("forwarded", [[], ["127.0.0.1"], ["198.51.100.1, 192.0.2.7"]])
def test_nothing_is_read_from_the_header_unless_the_setting_is_on(monkeypatch, client, forwarded):
    monkeypatch.setattr(config, "api_trust_proxy_headers", False)
    assert _address(*forwarded, client=client) == client


def test_the_settings_are_off_by_default(monkeypatch):
    from config import Config

    monkeypatch.delenv("API_TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.delenv("API_TRUSTED_PROXY_HOPS", raising=False)
    fresh = Config()
    assert fresh.api_trust_proxy_headers is False and fresh.api_trusted_proxy_hops == 1


@pytest.mark.parametrize("raw,hops,warns", [
    ("abc", 1, True), ("1.5", 1, True), ("0", 1, True), ("-2", 1, True), ("", 1, False), (" 2 ", 2, False)])
def test_a_wrong_number_of_proxies_does_not_stop_the_start(monkeypatch, raw, hops, warns):
    from loguru import logger

    from config import Config

    monkeypatch.setenv("API_TRUSTED_PROXY_HOPS", raw)
    said: list[str] = []
    sink = logger.add(said.append, level="WARNING", format="{message}")
    try:
        assert Config().api_trusted_proxy_hops == hops
    finally:
        logger.remove(sink)
    assert any("API_TRUSTED_PROXY_HOPS" in line for line in said) is warns


def _served(monkeypatch):
    """The app as start_server hands it to uvicorn, with uvicorn's own proxy handling around it."""
    import uvicorn

    from api import server, stream_shutdown

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs, app=app))
    monkeypatch.setattr(server, "_SERVE_ADDRESS", None)
    monkeypatch.setattr(stream_shutdown, "install", lambda: None)
    server.start_server("127.0.0.1", 1)
    served = uvicorn.Config(**seen, log_config=None)
    served.load()
    return served.loaded_app


def _asks(app, peer, **headers):
    client = TestClient(app, base_url="http://127.0.0.1", client=(peer, 5000))
    return client.get("/startup/readiness", headers=headers).status_code


@pytest.mark.parametrize("wider", [None, "*", "198.51.100.0/24"])
def test_only_this_computer_may_report_an_address_to_the_server(monkeypatch, wider):
    monkeypatch.setattr(config, "api_trust_proxy_headers", False)
    if wider:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", wider)
    else:
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    app = _served(monkeypatch)
    assert _asks(app, "198.51.100.1", **{"X-Forwarded-For": "127.0.0.1"}) == 401
    # A proxy on this computer reports who is asking, so the request needs the key; a direct one doesn't.
    for here in ("127.0.0.1", "::1"):
        assert _asks(app, here, **{"X-Forwarded-For": "203.0.113.9"}) == 401
        assert _asks(app, here) != 401


def test_a_forwarded_request_needs_the_key_on_a_real_route():
    from api import server

    client = TestClient(server.app, base_url="http://127.0.0.1", client=(PROXY, 5000))
    claimed = {"X-Forwarded-For": "127.0.0.1"}
    assert client.get("/startup/readiness", headers=claimed).status_code == 401
    assert client.get("/startup/readiness", headers={**claimed, "X-EchoSpeak-Key": KEY}).status_code != 401
