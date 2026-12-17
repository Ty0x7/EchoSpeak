"""Review round 2 of where-commands-run: a saved sandbox that can't start is labelled unavailable, and the
fallback warning is saved in the chat's timeline, not just streamed."""
import threading

from agent.lean import linux_sandbox, personas
from agent.lean import terminal as term
from agent.lean.loop import LeanTurn
from agent.lean.provider import ModelTurn
from agent.lean.toolbox import Toolbox


class _Client:
    def stream_turn(self, messages, **_):
        return ModelTurn(content="ok")

    def close(self):
        pass


def test_where_label_marks_a_saved_sandbox_that_cannot_start():
    assert term.where_label("bwrap", "bwrap", usable=False) == "Sandbox (unavailable)"
    assert term.where_label("docker", "docker", usable=False) == "Sandbox (unavailable)"
    assert term.where_label("bwrap", "bwrap", usable=True) == "Sandbox (bubblewrap)"
    assert term.where_label("auto", "bwrap") == "Auto → Sandbox (bubblewrap)"


def test_status_for_a_saved_bwrap_that_cannot_start_is_unavailable(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")   # what the backend really returns for a saved mode
    monkeypatch.setattr(linux_sandbox, "available", lambda: (False, "user namespaces are disabled"))
    info = term.terminal_status()
    assert info["resolved"] == "bwrap" and info["bwrap"]["available"] is False
    assert info["label"] == "Sandbox (unavailable)"


def test_status_for_a_saved_docker_that_is_not_running_is_unavailable(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "docker")
    monkeypatch.setattr(term, "resolved_mode", lambda: "docker")
    monkeypatch.setattr(term._SANDBOX, "status", lambda: {"docker_installed": False, "docker_running": False, "detail": "docker not installed"})
    assert term.terminal_status()["label"] == "Sandbox (unavailable)"


def test_status_for_a_working_saved_bwrap_keeps_its_label(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(linux_sandbox, "available", lambda: (True, ""))
    assert term.terminal_status()["label"] == "Sandbox (bubblewrap)"


def test_the_fallback_warning_is_saved_with_the_message(tmp_path, monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(linux_sandbox, "available", lambda: (False, "user namespaces are disabled"))
    from config import config
    from agent.lean import toolbox as tb

    for flag in {f for flags in tb.NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, str(flag).lower(), True, raising=False)
    events = []
    box = Toolbox(toolsets=["terminal"], extra_tools=term.Terminal(str(tmp_path)).tools(), session_id="r2", project_root=str(tmp_path))
    turn = LeanTurn(client=_Client(), persona=personas.AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="r2", request_id="r", execution_id="e", emit=events.append,
                    cancel=threading.Event(), persist_tool_runs=False)
    turn.run("go")
    streamed = [e["note"] for e in events if e["type"] == "answer_note" and e.get("check") == "sandbox_fallback"]
    assert len(streamed) == 1
    saved = [item for item in turn.timeline if item.get("kind") == "note" and item.get("text") == streamed[0]]
    assert len(saved) == 1 and saved[0].get("check") == "sandbox_fallback"
