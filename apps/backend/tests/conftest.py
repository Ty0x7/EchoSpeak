"""Global pytest isolation for EchoSpeak durable state.

This file is loaded before test modules, so config and agent modules resolve all
durable paths beneath a disposable session root rather than apps/backend/data.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import sys
import tempfile
from pathlib import Path


_TEST_STATE_ROOT = Path(tempfile.mkdtemp(prefix="echospeak-pytest-state-"))
Path(__file__).resolve().parents[3].joinpath(".test-state").mkdir(parents=True, exist_ok=True)
# tmp_path folders stay in the repository's ignored .test-state/ folder, as the old fixed --basetemp kept them
# (8f4c258), but each run gets its own numbered folder: .test-state/pytest-runs/pytest-of-<user>/pytest-<N>.
# A fixed --basetemp is emptied when a run starts, so a second run in the same tree deleted the first run's files
# and failed it at random (S-INF-05). Pytest numbers these folders with a lock per live run and keeps the last
# three. An explicit --basetemp still wins. (Not pytest-tmp/: a run of an older branch in this tree empties that.)
_PYTEST_TMP_ROOT = Path(__file__).resolve().parents[3].joinpath(".test-state", "pytest-runs")
_PYTEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", str(_PYTEST_TMP_ROOT))
os.environ["ECHOSPEAK_TESTING"] = "1"
os.environ["ECHOSPEAK_DATA_DIR"] = str(_TEST_STATE_ROOT)
# ~/.echospeak (agent/home.py): the owner's real AGENTS.md must not reach test prompts.
os.environ["ECHOSPEAK_HOME"] = str(_TEST_STATE_ROOT / "home")
os.environ["ECHOSPEAK_ALLOW_MULTI_WRITER"] = "1"
# Off Windows the credential broker's key lives in the desktop keyring (agent/credential_posix.py).
# Tests must never read or write the developer's real keyring: keep the key in the disposable folder.
os.environ["ECHOSPEAK_CREDENTIAL_KEYFILE"] = "1"
# Learning (agent/learning) would carry lessons and track records from one test's
# chats into the next one's prompts. Learning tests turn it on with a fresh store.
os.environ.setdefault("LEARNING_ENABLED", "0")
# The quarantined reader adds a model call per email or app result; scripted test
# models would answer it. Its own tests (test_quarantine_reader.py) turn it on.
os.environ.setdefault("LEAN_QUARANTINE_READER", "off")
# Echo's check-in notices (agent/checkins.py) run on every scheduler tick and read state other
# tests leave behind; tests/test_checkins.py turns them on with its own isolated store.
os.environ.setdefault("CHECKIN_MODE", "off")
# Local runtimes on one machine share a GPU, and the handoff (agent/lean/gpu_handoff.py) asks the others to unload
# before a local call. A scripted model on loopback counts as a local call, so without this a full run sent real
# unload requests to the developer's llama-server routers (8080, 8081) and Ollama, and on 12 December 2026 cut off
# a reply in the owner's installed app. Set, not defaulted: a shell that has the handoff on must not turn it on
# here. Its own tests (test_gpu_handoff.py) turn it on with stand-in servers.
os.environ["LOCAL_GPU_HANDOFF"] = "0"
os.environ["LOCAL_GPU_PEERS"] = ""


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_tool_context():  # type: ignore[no-untyped-def]
    """Each test starts from the tool context the previous one found, not the one it left.

    ``agent.tools.set_active_project_root`` sets the context variable without a token, so a test that calls it
    leaked ``strict_scope=True, project_root=''`` (no folder at all) into every later test in the process:
    test_harness_eval_findings::test_lost_work_is_recognised failed only in a full ordered run (2026-11-17).
    """
    from agent.tools import _tool_execution_context

    token = _tool_execution_context.set(_tool_execution_context.get())
    yield
    _tool_execution_context.reset(token)


# ── the owner's model servers are out of bounds (S-INF-06) ─────────────────────────────────────────────────────
# His llama-server routers listen on 127.0.0.1:8080 and 8081 and Ollama on 11434. The sealed lab answers those ports
# with stand-ins that count what reaches them, but a stand-in also answers a real leak (the sealed suite made 3
# GET /api/ps requests to 11434 until December 2026). So every connection to them from this process is refused
# with a clear error, and a test that tried one fails even when the code under test swallowed the error, as most
# model probes do. An audit hook sees every socket connect (urllib, httpx, asyncio, raw sockets); it can't be
# removed, so it only acts while ECHOSPEAK_TESTING is "1". Test servers belong on a free port (bind to port 0).
OWNER_PORTS = frozenset({8080, 8081, 11434})
_owner_port_attempts: list[str] = []


class OwnerPortRefused(ConnectionRefusedError):
    """A test reached for one of the owner's model servers."""


def _owner_port_audit(event: str, args: tuple) -> None:
    if event != "socket.connect" or os.environ.get("ECHOSPEAK_TESTING") != "1":
        return
    address = args[1] if len(args) > 1 else None
    if not isinstance(address, tuple) or len(address) < 2 or address[1] not in OWNER_PORTS:
        return
    host = str(address[0])
    if host.casefold() != "localhost":
        try:
            ip = ipaddress.ip_address(host.split("%", 1)[0])
        except ValueError:
            return
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_loopback:
            return
    _owner_port_attempts.append(f"{host}:{address[1]}")
    raise OwnerPortRefused(
        f"tests must not connect to {host}:{address[1]}, the owner's model server port {address[1]} "
        "(8080/8081 llama-server, 11434 Ollama). Mock the call, or start a stand-in on a free port.")


sys.addaudithook(_owner_port_audit)


@pytest.fixture
def owner_port_attempts() -> list[str]:
    """The refused attempts so far in this test; a test that makes one on purpose clears it after checking."""
    return _owner_port_attempts


@pytest.fixture(autouse=True)
def _owner_ports_refused():  # type: ignore[no-untyped-def]
    _owner_port_attempts.clear()
    yield
    if _owner_port_attempts:
        tried = ", ".join(_owner_port_attempts)
        _owner_port_attempts.clear()
        pytest.fail(f"this test tried to connect to the owner's model servers ({tried}); the connection was "
                    "refused. Mock the call, or start a stand-in on a free port.", pytrace=False)


# ── host commands are faked in every test (agent/host_exec.py) ─────────────────────────────────────────────────
# systemctl, notify-send and friends act on the developer's live desktop (on 16 December 2026 a test stopped the
# owner's running Echo Companion through systemctl --user). Every one goes through host_exec.run, which in tests
# is this recorder, so no test can reach the real binary, with or without the lab's own guards.
@pytest.fixture(autouse=True)
def host_calls():  # type: ignore[no-untyped-def]
    """The commands the code under test tried to run on the host, as argv lists (all faked, rc 0)."""
    import subprocess
    from agent import host_exec

    calls: list[list[str]] = []

    def fake(argv, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, b"", b"")

    previous = host_exec.set_runner(fake)
    yield calls
    host_exec.set_runner(previous)


def pytest_sessionfinish(session, exitstatus):  # type: ignore[no-untyped-def]
    shutil.rmtree(_TEST_STATE_ROOT, ignore_errors=True)


@pytest.fixture
def web_fetch_unasked(monkeypatch):  # type: ignore[no-untyped-def]
    """For tests about reading behaviour (citations, repeat guards, episodes) that search and then fetch a page.
    A web fetch after outside content asks (owner decision, #357; tests/test_owner_decisions_357.py), so these
    tests take that one rule out of the way and keep every other assertion."""
    from agent.lean import policy

    monkeypatch.setattr(policy, "EXTERNAL_ACTIONS", policy.EXTERNAL_ACTIONS - {"safe_web_fetch"})
