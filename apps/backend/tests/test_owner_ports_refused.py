"""The suite refuses any connection to the owner's model servers on this machine (S-INF-06).

The owner's llama-server routers listen on 127.0.0.1:8080 and 8081 and Ollama on 11434. On 12 December 2026 a full
run sent unload requests to them and cut off a reply in his installed app (test_suite_never_reaches_live_models.py).
The sealed lab answers those ports with stand-ins and counts what reaches them, but a stand-in also answers a real
leak, so a test that reaches for one of them must fail by itself: tests/conftest.py refuses the connection with a
clear error and fails the test even when the code under test swallows that error.
"""
from __future__ import annotations

import socket
import urllib.error
import urllib.request

import pytest

OWNER_PORTS = (8080, 8081, 11434)


@pytest.mark.parametrize("port", OWNER_PORTS)
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.2"])
def test_a_stray_connection_to_an_owner_port_is_refused(host, port, owner_port_attempts):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock, \
            pytest.raises(ConnectionRefusedError, match=f"owner's model server port {port}"):
        sock.connect((host, port))
    assert owner_port_attempts == [f"{host}:{port}"]
    owner_port_attempts.clear()


def test_a_stray_http_request_is_refused_and_recorded_even_when_swallowed(owner_port_attempts):
    """Code that catches the error (most model probes do) still leaves a record, which fails the test."""
    with pytest.raises(urllib.error.URLError, match="owner's model server port 11434"):
        urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2)
    try:
        urllib.request.urlopen("http://localhost:8081/models", timeout=2)
    except OSError:
        pass  # swallowed, as agent/context_windows.py::loaded does
    assert owner_port_attempts[0] == "127.0.0.1:11434"
    assert owner_port_attempts[1].endswith(":8081")
    owner_port_attempts.clear()


def test_connect_ex_is_refused_too(owner_port_attempts):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock, \
            pytest.raises(ConnectionRefusedError, match="owner's model server port 8080"):
        sock.connect_ex(("127.0.0.1", 8080))
    owner_port_attempts.clear()


def test_other_loopback_ports_still_connect(owner_port_attempts):
    """Stand-in servers on free ports (the suite's own fakes) are untouched."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2):
            pass
    assert owner_port_attempts == []
