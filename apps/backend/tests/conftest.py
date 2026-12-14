"""Global pytest isolation for EchoSpeak durable state.

This file is loaded before test modules, so config and agent modules resolve all
durable paths beneath a disposable session root rather than apps/backend/data.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


_TEST_STATE_ROOT = Path(tempfile.mkdtemp(prefix="echospeak-pytest-state-"))
Path(__file__).resolve().parents[3].joinpath(".test-state").mkdir(parents=True, exist_ok=True)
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
# The second-slot side call (agent/lean/side_slot.py) is off unless switched on; a shell that has it on must not turn
# it on here. Its tests switch it on themselves.
os.environ["LOCAL_SIDE_SLOT"] = "0"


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


def pytest_sessionfinish(session, exitstatus):  # type: ignore[no-untyped-def]
    shutil.rmtree(_TEST_STATE_ROOT, ignore_errors=True)
