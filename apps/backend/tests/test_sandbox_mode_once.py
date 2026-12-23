"""Whether a command asks, and where it runs, come from one answer: the place this turn's terminal is bound to.

Nothing here runs a command: the terminal's launch is replaced by a recorder."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent.lean import linux_sandbox, personas, policy, settings
from agent.lean import terminal as term
from agent.lean.approvals import get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NATIVE_POLICY_FLAGS, Toolbox


@pytest.fixture
def play(tmp_path, monkeypatch):
    from config import config

    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr(linux_sandbox, "available", lambda *a: (True, "ready"))
    now = {"mode": "", "setting": "auto"}
    monkeypatch.setattr(term, "resolved_mode", lambda: now["mode"])
    monkeypatch.setattr(term, "execution_mode", lambda: now["setting"])
    launched: list[tuple[str, str]] = []

    def launch(self, command, cwd, wait, where, **_):
        launched.append((command, where))
        return term.Launch(True, 0, "recorded", "")

    monkeypatch.setattr(term.Terminal, "_launch", launch)

    def run(start, later, commands, *, setting="auto", setting_later="", mode="smart", answer="deny", taint=None):
        """The turn's terminal is made while the check says ``start``; from the first command on it says ``later``."""
        monkeypatch.setattr(settings, "approval_mode", lambda: mode)
        now.update(mode=start, setting=setting)
        launched.clear()
        box = Toolbox(toolsets=["terminal"], extra_tools=term.Terminal(str(tmp_path)).tools(), session_id="once",
                      project_root=str(tmp_path))
        cards: list[dict] = []
        steps = [ModelTurn(tool_calls=[ToolCall(f"c{i}", "terminal", json.dumps(c if isinstance(c, dict) else {"command": c}))])
                 for i, c in enumerate(commands)]

        def stream_turn(messages, **_):
            now.update(mode=later, setting=setting_later or setting)
            return steps.pop(0) if steps else ModelTurn(content="Done.")

        def emit(event):
            if event.get("type") == "approval_request":
                cards.append(event)
                threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

        turn = LeanTurn(client=SimpleNamespace(stream_turn=stream_turn), persona=personas.AgentPersona(id="echo", name="Echo"),
                        system_prompt="s", history=[], toolbox=box, session_id="once", request_id="r", execution_id="e",
                        emit=emit, cancel=threading.Event(), persist_tool_runs=False, interactive=True,
                        **({"taint": taint} if taint else {}))
        turn.run("Run the job")
        return list(launched), cards

    return run


def test_a_turn_bound_to_this_pc_keeps_asking_once_the_sandbox_is_back(play):
    ran, cards = play("host", "bwrap", ["python3 job.py", "python3 other.py"])
    assert ran == [] and len(cards) == 2
    assert all("directly on your PC" in card["reason"] for card in cards)
    ran, cards = play("host", "bwrap", ["python3 job.py"], answer="allow")
    assert ran == [("python3 job.py", "host")] and len(cards) == 1


@pytest.mark.parametrize("setting_later", ["bwrap", "docker", "auto"])
def test_leaving_this_pc_mid_turn_makes_later_commands_ask(play, setting_later):
    ran, cards = play("host", "bwrap", ["python3 job.py"], setting="host", setting_later=setting_later)
    assert ran == [] and len(cards) == 1


def test_a_turn_bound_to_the_sandbox_is_judged_as_the_sandbox_when_the_setting_changes(play):
    for setting in ("auto", "host"):
        ran, cards = play("bwrap", "host", ["python3 job.py"], setting_later=setting)
        assert ran == [("python3 job.py", "bwrap")] and not cards
        ran, cards = play("bwrap", "host", ["rm notes.md"], setting_later=setting)
        assert not ran and "in your project" in cards[0]["reason"]


def test_going_online_from_the_sandbox_still_asks_when_the_owner_picks_this_pc_mid_turn(play):
    ran, cards = play("bwrap", "host", [{"command": "npm install", "network": True}], setting_later="host")
    assert not ran and len(cards) == 1 and "internet" in cards[0]["reason"]


def test_after_outside_content_a_sandbox_command_is_not_called_a_command_on_this_pc(play):
    ran, cards = play("bwrap", "host", ["python3 job.py"], taint=["web_search"], setting_later="host")
    assert ran == [("python3 job.py", "bwrap")] and not cards


@pytest.mark.parametrize("mode", ["bwrap", "docker"])
def test_ordinary_sandbox_commands_still_run_unasked(play, mode):
    assert play(mode, mode, ["pytest -q"]) == ([("pytest -q", mode)], [])


def test_this_pc_chosen_by_the_owner_still_runs_ordinary_commands_unasked(play):
    assert play("host", "host", ["pytest -q"], setting="host") == ([("pytest -q", "host")], [])


def test_after_outside_content_a_command_on_this_pc_asks_whatever_the_check_says_now(play):
    ran, cards = play("host", "bwrap", ["python3 job.py"], mode="never", taint=["web_search"])
    assert ran == [] and len(cards) == 1 and "outside content" in cards[0]["reason"]


def test_without_a_turn_the_check_is_read_as_before(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    assert term.approval_for({"command": "ls"}) == (False, "") and not policy.is_external_action("terminal", None, {})
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    assert term.approval_for({"command": "ls"})[0] and policy.is_external_action("terminal", None, {})


@pytest.mark.parametrize("where, setting, reaches", [("bwrap", "host", False), ("host", "bwrap", True)])
def test_a_download_is_judged_where_it_runs_too(monkeypatch, where, setting, reaches):
    # #357's rule for curl without network=true: with the sandbox's internet not on, only this PC reaches the web.
    monkeypatch.setattr(term, "resolved_mode", lambda: setting)
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    args = {"command": "curl https://example.com", "where": term.BoundPlace(where)}
    assert policy.is_untrusted_source("terminal", None, args) is reaches
    assert policy.is_external_action("terminal", None, args) is reaches


@pytest.fixture
def play_registry(tmp_path, monkeypatch):
    """The same for `terminal_run`, the registry tool, which runs where the setting says; it is replaced by a recorder."""
    import agent.tools
    from agent.tool_registry import ToolRegistry
    from agent.lean.toolbox import ToolResult
    from config import config

    ToolRegistry.register_from_metadata(agent.tools.get_available_tools(), agent.tools.TOOL_METADATA)
    for flag in {str(f).lower() for flags in NATIVE_POLICY_FLAGS.values() for f in flags}:
        monkeypatch.setattr(config, flag, True, raising=False)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    ran: list[dict] = []
    monkeypatch.setattr(Toolbox, "run", lambda self, name, args: (ran.append(args), ToolResult(True, "recorded", 0))[1])

    def run(commands, *, setting="host", answer="deny", taint=None):
        monkeypatch.setattr(term, "resolved_mode", lambda: setting)
        monkeypatch.setattr(term, "execution_mode", lambda: setting)
        ran.clear()
        cards: list[dict] = []
        box = Toolbox(toolsets=["all"], extra_tools=term.Terminal(str(tmp_path)).tools(), session_id="registry",
                      project_root=str(tmp_path))
        steps = [ModelTurn(tool_calls=[ToolCall(f"c{i}", "terminal_run", json.dumps(c))]) for i, c in enumerate(commands)]

        def emit(event):
            if event.get("type") == "approval_request":
                cards.append(event)
                threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

        client = SimpleNamespace(stream_turn=lambda messages, **_: steps.pop(0) if steps else ModelTurn(content="Done."))
        LeanTurn(client=client, persona=personas.AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                 toolbox=box, session_id="registry", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
                 persist_tool_runs=False, interactive=True, **({"taint": taint} if taint else {})).run("Run the job")
        return list(ran), cards

    return run


SAID = [{}, {"where": "bwrap"}, {"where": "docker"}, {"where": "sandbox"}, {"where": " BWRAP "}]


@pytest.mark.parametrize("said", SAID)
def test_what_a_call_says_about_its_place_does_not_change_whether_it_asks(play_registry, said):
    ran, cards = play_registry([{"command": "kill 999999", **said}])
    assert not ran and len(cards) == 1 and "where" not in cards[0]["args"]
    ran, cards = play_registry([{"command": "python3 job.py", **said}], taint=["web_search"])
    assert not ran and len(cards) == 1 and "outside content" in cards[0]["reason"]


@pytest.mark.parametrize("said", SAID)
def test_a_download_on_this_pc_is_outside_text_whatever_the_call_says(play_registry, said):
    ran, cards = play_registry([{"command": "curl https://example.com", **said}, {"command": "python3 job.py", **said}],
                               answer="allow")
    assert len(ran) == 2 and len(cards) == 2 and "outside content" in cards[1]["reason"]


@pytest.mark.parametrize("said", SAID)
def test_ordinary_commands_of_that_tool_still_run_unasked(play_registry, said):
    ran, cards = play_registry([{"command": "pytest -q", **said}])
    assert ran == [{"command": "pytest -q"}] and not cards


@pytest.mark.parametrize("said", ["sandbox", "docker", "bwrap", "this_pc"])
def test_the_terminal_on_this_pc_asks_whatever_the_call_says(play, said):
    ran, cards = play("host", "host", [{"command": "kill 999999", "where": said}], setting="host")
    assert not ran and len(cards) == 1


@pytest.mark.parametrize("where", ["bwrap", "docker", "sandbox"])
def test_only_a_place_the_turn_bound_counts_as_the_sandbox(monkeypatch, where):
    # Any path to the check that skipped the toolbox: a plain word in the arguments proves nothing.
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(term, "execution_mode", lambda: "host")
    for name in ("terminal", "terminal_run", "process_start"):
        assert policy.is_external_action(name, None, {"command": "ls", "where": where})
    assert term.approval_for({"command": "kill 999999", "where": where})[0]
