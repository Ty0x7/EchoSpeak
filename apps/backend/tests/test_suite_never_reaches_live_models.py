"""The test suite must not send anything to the model servers running on the developer's machine.

Found on 12 December 2026: a full run of this suite sent 11 ``POST /models/unload`` requests to each llama-server
router on its real port (8080, 8081) and 2 unload requests to Ollama (11434). On the owner's workstation that
unloaded the model the installed app was using and cut off a reply in progress. The cause is the GPU handoff
(agent/lean/gpu_handoff.py): any test that calls a scripted model on loopback counts as "a local model is about to
be called", so the handoff asks the other runtimes on this machine to unload. tests/conftest.py now turns the
handoff off for the suite and gives it no peers; its own tests (test_gpu_handoff.py) turn it on with stand-in servers.
"""
from __future__ import annotations

import os

from agent.lean import gpu_handoff
from agent.lean.provider import Endpoint


def test_the_suite_runs_with_the_gpu_handoff_off_and_no_peers():
    assert os.environ.get("LOCAL_GPU_HANDOFF") == "0"
    assert gpu_handoff.enabled() is False
    assert gpu_handoff._peers() == []


def test_a_scripted_local_call_asks_no_real_runtime_to_unload(monkeypatch):
    """Whatever a test calls on loopback, nothing leaves for another runtime."""
    asked: list[str] = []

    def record(request, timeout=0):
        asked.append(request if isinstance(request, str) else request.full_url)
        raise OSError("the suite must not open this")

    monkeypatch.setattr(gpu_handoff.urllib.request, "urlopen", record)
    for endpoint in (Endpoint("http://127.0.0.1:59999/v1", "", "scripted", "vllm", True),
                     Endpoint("http://127.0.0.1:59998/v1", "", "scripted", "localai", True),
                     Endpoint("http://127.0.0.1:11434/v1", "", "scripted", "ollama", True)):
        assert gpu_handoff.before_call(endpoint) == []
    assert asked == []
