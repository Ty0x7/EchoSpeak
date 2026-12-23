"""The three documented local models (docs/local-models/): effort reaches each template, each finds its server.

Measured 11 Dec 2026: Bonsai's template accepts xhigh/medium/low and its server allows xhigh and medium, but the
documented profile mapped every Effort choice to xhigh. Qwen4-35B-A3B's template accepts xhigh/high/low/off and
rejects "medium", the app's default ("reasoning_effort \"medium\" is not supported by the chat template").
"""
from __future__ import annotations

import http.server
import json
import threading

import pytest

from config import config
from agent.lean.provider import Endpoint, capability_profile, reasoning_effort_for, resolve_endpoint

LEVELS = ("minimal", "low", "medium", "high", "extra_high", "max", "ultra")
BONSAI = Endpoint("http://127.0.0.1:8080/v1", "", "Ternary-Bonsai-2.5-27B", "localai", True)
QWEN4 = Endpoint("http://127.0.0.1:8081/v1", "", "Qwen4-35B-A3B", "localai", True)


@pytest.fixture
def no_owner_profiles(monkeypatch):
    monkeypatch.setattr(config, "model_capability_profiles", {})


def test_every_bonsai_effort_is_one_its_server_allows_and_the_default_sends_medium(no_owner_profiles):
    sent = {level: reasoning_effort_for(BONSAI, True, level) for level in LEVELS}
    assert set(sent.values()) == {"medium", "xhigh"}               # both reach the model
    # Owner decision 12 Dec 2026: the app default (Medium) sends the template's medium. On RR1 it solved 3/3 with
    # less time and spread than xhigh (866 ± 106 s vs 1,069 ± 440 s, 3 runs each). High and above still send xhigh.
    assert sent["medium"] == sent["low"] == sent["minimal"] == "medium"
    assert sent["high"] == sent["extra_high"] == sent["ultra"] == "xhigh"
    assert reasoning_effort_for(BONSAI, False, "medium") == "none"  # titles, routing, Companion


def test_qwen4_never_receives_an_effort_its_template_rejects(no_owner_profiles):
    sent = {level: reasoning_effort_for(QWEN4, True, level) for level in LEVELS}
    assert set(sent.values()) <= {"low", "high", "xhigh"}
    assert sent["medium"] == "high"                                # the template's own default
    assert sent["minimal"] == "low" and sent["ultra"] == "xhigh"
    assert reasoning_effort_for(QWEN4, False, "medium") == "none"   # accepted by llama-server (measured)


def test_the_owners_profile_wins_over_the_built_in_one(monkeypatch):
    mine = {"thinking_supported": True, "thinking_toggle_supported": True,
            "reasoning_effort_map": {level: "xhigh" for level in LEVELS}}
    monkeypatch.setattr(config, "model_capability_profiles", {"localai:Ternary-Bonsai-2.5-27B": mine})
    assert capability_profile("localai", "Ternary-Bonsai-2.5-27B") is mine
    assert reasoning_effort_for(BONSAI, True, "low") == "xhigh"


def _no_server_answers(monkeypatch):
    from agent import model_runtime
    model_runtime._MODEL_SERVERS.clear()
    monkeypatch.setattr(model_runtime, "_server_rows", lambda *args: {})


def test_a_model_with_its_own_server_keeps_its_address_and_others_keep_the_shared_one(no_owner_profiles, monkeypatch):
    _no_server_answers(monkeypatch)
    monkeypatch.setattr(config.local, "base_url", "http://127.0.0.1:8080")
    assert resolve_endpoint("localai", "Qwen4-35B-A3B").base_url == "http://127.0.0.1:8081/v1"
    assert resolve_endpoint("localai", "Ternary-Bonsai-2.5-27B").base_url == "http://localhost:8080/v1"
    assert resolve_endpoint("ollama", "qwen3.5:9b").base_url == "http://localhost:11434/v1"


def test_only_a_loopback_server_is_honoured(monkeypatch):
    _no_server_answers(monkeypatch)
    monkeypatch.setattr(config, "model_capability_profiles", {
        "localai:far": {"base_url": "http://192.168.1.9:8081"}, "localai:odd": {"base_url": "file:///etc"}})
    monkeypatch.setattr(config.local, "base_url", "http://127.0.0.1:8080")
    assert resolve_endpoint("localai", "far").base_url == "http://localhost:8080/v1"
    assert resolve_endpoint("localai", "odd").base_url == "http://localhost:8080/v1"


def _models_server(ids):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"data": [{"id": i} for i in ids]}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_settings_offers_a_model_from_its_own_server_beside_the_shared_one(monkeypatch):
    from agent.model_runtime import list_local_models
    shared, own, other = _models_server(["Ternary-Bonsai-2.5-27B"]), _models_server(["Qwen4-35B-A3B"]), _models_server([])
    try:
        monkeypatch.setattr(config, "model_capability_profiles", {
            "localai:Qwen4-35B-A3B": {"base_url": f"http://127.0.0.1:{own.server_port}"},
            "localai:gone": {"base_url": f"http://127.0.0.1:{other.server_port}"}})  # declared, not served
        names = list_local_models("localai", f"http://127.0.0.1:{shared.server_port}")
        assert names == ["Ternary-Bonsai-2.5-27B", "Qwen4-35B-A3B"]
    finally:
        for server in (shared, own, other):
            server.shutdown()


# Card C1-12 (owner, 15 Dec 2026): offer Qwen4's thinking "low" as a named speed choice; no default changes.
def test_qwen4_offers_low_as_a_named_speed_choice(no_owner_profiles):
    from agent.lean.provider import effort_notes
    notes = effort_notes("localai", "Qwen4-35B-A3B")
    assert set(notes) == {"low"}
    assert "faster" in notes["low"].lower() and "16%" in notes["low"] and "19/21" in notes["low"] and "7-task" in notes["low"]


def test_choosing_low_for_qwen4_sends_low_to_the_template(no_owner_profiles):
    assert reasoning_effort_for(QWEN4, True, "low") == "low"


def test_qwen4_default_is_unchanged_and_bonsai_is_untouched(no_owner_profiles):
    from agent.lean.provider import effort_notes
    # The app default is Medium; for Qwen4 it still sends high, for Bonsai still medium.
    assert reasoning_effort_for(QWEN4, True, "medium") == "high"
    assert {k: reasoning_effort_for(QWEN4, True, k) for k in LEVELS} == {
        "minimal": "low", "low": "low", "medium": "high", "high": "high", "extra_high": "xhigh", "max": "xhigh", "ultra": "xhigh"}
    assert {k: reasoning_effort_for(BONSAI, True, k) for k in LEVELS} == {
        "minimal": "medium", "low": "medium", "medium": "medium", "high": "xhigh", "extra_high": "xhigh", "max": "xhigh", "ultra": "xhigh"}
    assert effort_notes("localai", "Ternary-Bonsai-2.5-27B") == {}
    assert effort_notes("ollama", "qwen3:8b") == {}


def test_the_owners_own_profile_decides_whether_notes_show(monkeypatch):
    from agent.lean.provider import effort_notes
    monkeypatch.setattr(config, "model_capability_profiles", {"localai:Qwen4-35B-A3B": {"reasoning_effort_map": {"low": "low"}}})
    assert effort_notes("localai", "Qwen4-35B-A3B") == {}
