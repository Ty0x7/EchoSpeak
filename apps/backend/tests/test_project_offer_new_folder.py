"""A folder that doesn't exist yet can be offered as a project, and nothing is put on an approval card that would
then be refused (session 1b, 12 December 2026).

Asked, in a conversation without a project, to make a new folder and work in it, Echo showed the "work in this
folder" card, the owner approved it, and the tool then answered "doesn't exist". The same happened for /, the home
folder and ~/.ssh: a card first, a refusal after. Asked for a folder at /, Echo said it couldn't and left the owner
to make it.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import config as config_module
from agent.lean import approvals, project_offer
from agent.lean.approvals import get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import Toolbox


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for folder in (home / "Documents", home / ".ssh", home / "existing"):
        folder.mkdir(parents=True)
    (home / "existing" / "a-file.txt").write_text("x\n")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(config_module, "default_workspace", lambda: home / "Documents")
    return home


# ── what can be offered ────────────────────────────────────────────────────────────────────────────────────────────

def test_a_new_folder_in_a_place_the_user_can_write_is_offered_for_creation(home):
    offer = project_offer.offer(str(home / "games" / "starfall"))
    assert offer.path == (home / "games" / "starfall") and offer.create and not offer.problem
    assert not (home / "games").exists()                               # looking creates nothing


def test_an_existing_folder_is_offered_as_before(home):
    offer = project_offer.offer(str(home / "existing"))
    assert offer.path == (home / "existing").resolve() and not offer.create and not offer.problem


@pytest.mark.parametrize("place", ["/starfall", "/etc/starfall", "/usr/local/starfall", "/opt/games/starfall"])
def test_a_system_protected_place_is_refused_in_one_line_with_an_allowed_location(home, place):
    offer = project_offer.offer(place)
    assert offer.path is None and not offer.create
    assert "\n" not in offer.problem
    assert "administrator rights" in offer.problem and "never" in offer.problem      # why, and that Echo won't elevate
    assert str(home / "Documents" / "starfall") in offer.problem                     # where it can be made instead
    assert not Path(place).exists()


def test_places_that_were_never_offerable_still_are_not(home):
    for raw in (str(home), "/", str(home / ".ssh"), str(home / ".ssh" / "new"), str(home / "existing" / "a-file.txt"),
                str(home / "existing" / "a-file.txt" / "under-a-file"), "starfall", ""):
        offer = project_offer.offer(raw)
        assert offer.path is None and offer.problem, raw
    assert not (home / ".ssh" / "new").exists()


# ── the card ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_card_for_a_new_folder_says_it_will_be_created(home):
    entry = SimpleNamespace(is_action=True)
    needs, reason = approvals.tool_needs_approval(entry, "use_project_folder", {"path": str(home / "games" / "starfall")})
    assert needs and "creates" in reason and "change files and run commands" in reason
    needs, reason = approvals.tool_needs_approval(entry, "use_project_folder", {"path": str(home / "existing")})
    assert needs and "creates" not in reason and "change files and run commands" in reason


class _Client:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        turn = self.turns.pop(0)
        if turn.content and kw.get("on_content"):
            kw["on_content"](turn.content)
        return turn


def _run(home, monkeypatch, path: str, decision: str) -> tuple[list, list, list]:
    """One Chat turn that calls use_project_folder(path). Returns (events, tool texts, attached folders)."""
    attached: list = []

    class PM:
        def attach_folder(self, p, trust_state="trusted"):
            attached.append(p)
            return SimpleNamespace(id="proj-1")

    import agent.projects
    monkeypatch.setattr(agent.projects, "get_project_manager", lambda: PM())
    box = Toolbox(toolsets=["none"], session_id="s-new-folder")
    tool = project_offer.tool("s-new-folder", "build a small game")
    box.native = {tool.name: tool}
    events: list = []

    def emit(event):
        events.append(event)
        if event.get("type") == "approval_request":
            threading.Thread(target=lambda: get_approval_broker().resolve(event["id"], decision), daemon=True).start()

    client = _Client([ModelTurn(content="", tool_calls=[ToolCall("c1", tool.name, json.dumps({"path": path, "why": "game"}))]),
                      ModelTurn(content="Done.")])
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="s-new-folder", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.promise_guard = False
    turn.run("Create a new folder and build a small game in it.")
    project_offer.pending("s-new-folder") and project_offer._pending.pop("s-new-folder", None)
    # What the tool answered, from the turn's own record of the call (a later model call is not required to exist).
    texts = [str(e.get("output") or e.get("summary") or "") for e in events if e.get("type") == "tool_end"]
    return events, texts, attached


def test_approving_a_new_folder_creates_it_and_attaches_it(home, monkeypatch):
    new = home / "games" / "starfall"
    events, texts, attached = _run(home, monkeypatch, str(new), "allow")
    cards = [e for e in events if e.get("type") == "approval_request"]
    assert len(cards) == 1 and "creates" in cards[0]["reason"]
    assert new.is_dir() and attached == [str(new.resolve())]
    assert "created" in texts[-1] and "trusted project" in texts[-1]


def test_declining_a_new_folder_creates_nothing(home, monkeypatch):
    new = home / "games" / "starfall"
    events, texts, attached = _run(home, monkeypatch, str(new), "deny")
    assert len([e for e in events if e.get("type") == "approval_request"]) == 1
    assert not new.exists() and not (home / "games").exists() and not attached
    assert "denied" in texts[-1]


@pytest.mark.parametrize("place", ["/", "HOME", "HOME/.ssh", "HOME/existing/a-file.txt", "/starfall", "/etc/starfall"])
def test_no_card_is_shown_for_a_folder_that_would_be_refused(home, monkeypatch, place):
    """Before: the card was shown for each of these, and the refusal came after the owner had approved."""
    path = place.replace("HOME", str(home))
    events, texts, attached = _run(home, monkeypatch, path, "allow")
    assert not [e for e in events if e.get("type") == "approval_request"], "a card was shown for something that can't be done"
    assert texts[-1].startswith("Error:") and not attached
    ends = [e for e in events if e.get("type") == "tool_end"]
    assert ends and ends[0]["ok"] is False
