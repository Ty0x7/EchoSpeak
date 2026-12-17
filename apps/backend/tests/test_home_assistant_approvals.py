"""Owner decision (16 Dec): Home Assistant actions that change a device always ask, in every approval mode; reading
states runs freely. The change/read split comes from the tool registry (category smart_home, is_action), so a new
Home Assistant tool is classified by how it is registered and the test below fails if it has no classification."""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from agent.lean import approvals, settings
from agent.lean.approvals import GrantStore, get_approval_broker, tool_needs_approval
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

BACKEND = Path(__file__).resolve().parents[1]
MODES = ("smart", "never", "autonomous", "always")


@pytest.fixture(scope="module")
def ha_tools():
    from agent.skills_registry import load_skill_tools
    from agent.tool_registry import ToolRegistry

    load_skill_tools(BACKEND / "skills" / "smart_home")
    found = {n: e for n, e in ToolRegistry.get_all().items() if n.startswith("ha_") or str(e.category) == "smart_home"}
    assert found, "the Home Assistant tools did not load"
    return found


@pytest.fixture(autouse=True)
def grants(tmp_path):
    approvals.set_grant_store(GrantStore(tmp_path / "g.json"))
    yield
    approvals.set_grant_store(None)


def test_every_home_assistant_tool_is_classified_as_a_read_or_a_change(ha_tools):
    for name, entry in ha_tools.items():
        assert isinstance(getattr(entry, "is_action", None), bool), f"{name} has no is_action classification"
        # A tool that is not an action must say it is safe; a registered read cannot hide a write.
        if not entry.is_action:
            assert str(entry.risk_level) == "safe", f"{name} is a read but is not marked safe"


@pytest.mark.parametrize("mode", MODES)
def test_a_change_asks_and_a_read_does_not_in_every_mode(ha_tools, monkeypatch, mode):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    for name, entry in ha_tools.items():
        needs, reason = tool_needs_approval(entry, name, {"entity_id": "light.x"})
        assert needs == entry.is_action, (mode, name)
        if needs:
            assert approvals.scope_for(name, {}, reason) is None, f"{name} must not have an Always allow grant"


def _run(name, entry, mode, interactive, monkeypatch):
    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    ran, kinds = [], set()

    def emit(event):
        kinds.add(event.get("type"))
        if event.get("type") == "approval_request":
            threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), "deny")).start()

    box = Toolbox(toolsets=["none"], session_id="ha")
    box.native = {name: NativeTool(name, name, {"type": "object", "properties": {}}, lambda a: ran.append(name) or "ok")}
    box.entry = lambda n: entry

    class Client:
        turns = [ModelTurn(tool_calls=[ToolCall("c1", name, "{}")]), ModelTurn(content="done")]

        def stream_turn(self, messages, **kw):
            return self.turns.pop(0)

    turn = LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="ha", request_id="r", execution_id="e", emit=emit,
                    cancel=threading.Event(), persist_tool_runs=False, interactive=interactive)
    result = turn.run("go")
    return ran, kinds, result


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("interactive", (True, False))
def test_a_device_change_never_runs_unasked_and_a_read_always_runs(ha_tools, monkeypatch, mode, interactive):
    for name, entry in ha_tools.items():
        ran, kinds, _ = _run(name, entry, mode, interactive, monkeypatch)
        if entry.is_action:
            assert ran == [], (mode, interactive, name)
            if interactive and mode != "autonomous":
                assert "approval_request" in kinds, (mode, interactive, name)  # the owner is asked
            else:
                assert kinds & {"approval_held"} or not interactive, (mode, interactive, name, kinds)
        else:
            assert ran == [name], (mode, interactive, name)
            assert not kinds & {"approval_request", "approval_held"}, (mode, interactive, name)
