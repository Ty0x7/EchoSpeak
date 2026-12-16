"""A build or coding job asked in a conversation without a project moves to project work, or asks (session 1b).

Qwen4 in Chat, December 2026: a request to make a folder and build something in it ran in Chat's six-step answer
budget, where nothing can be written. The tool that asks to work in a folder was not in the list the model was sent
(it waited behind find_tools), so the turn spent its steps finding it and ended at the step limit. Reproduced on a
quiet machine with the request below (evidence/session-2026-12-12-1b/phase3): the first reply was "I can't create
folders or write files directly in this chat", after 8,192 tokens of thinking.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import state, threads
from agent.lean import project_offer, rooms
from agent.lean import runtime as lean_runtime
from agent.lean.approvals import get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona, PersonaStore
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import Toolbox
from config import config

BUILD_REQUEST = ("Create a new folder called starfall in ~/projects and build a small browser game in it: the player "
                 "moves a ship left and right with the arrow keys and dodges falling rocks. Use three files: index.html, "
                 "style.css and game.js. When the files are written, check them and tell me how to play.")


# ── which requests are build or coding jobs (fixed rules, no model call) ──────────────────────────────────────────

@pytest.mark.parametrize("message", [
    BUILD_REQUEST,
    "build me a snake game in python",
    "make a todo app with React and save it in ~/Work/todo",
    "can you build me a small website for my band?",
    "Please create a command-line tool that renames my photos by date",
    "write a python script that backs up my notes and put it in ~/bin/backup.py",
    "fix the failing tests in ~/Work/pong",
    "continue development on pong and use tests",
    "add a dark mode to my project in ~/Work/site",
    "refactor game.js so the rocks are their own class",
    "I want a browser game: create index.html, style.css and game.js for it",
])
def test_build_and_coding_jobs_are_recognised(message):
    from agent.lean import build_request
    assert build_request.is_build_job(message), message


@pytest.mark.parametrize("message", [
    "how do I build a website?",
    "what is the best app for taking notes?",
    "explain how a game loop works",
    "write a function that reverses a string",
    "write a python script that prints the first ten primes",
    "what does index.html usually contain?",
    "make a table comparing note-taking apps",
    "create an image of a space game",
    "write an essay about game development",
    "build a workout plan for me",
    "create a reminder to call the dentist tomorrow",
    "create a project plan for the kitchen renovation",
    "fix this sentence: their going to the store",
    "can you check the weather in Edmonton?",
    "what was the score of the game last night?",
    "continue",
    "",
])
def test_questions_snippets_and_everyday_requests_are_not(message):
    from agent.lean import build_request
    assert not build_request.is_build_job(message), message


# ── the turn Chat builds for such a request ────────────────────────────────────────────────────────────────────────

@pytest.fixture
def env(tmp_path, monkeypatch):
    chats = threads.ThreadManager(tmp_path / "threads.json")
    monkeypatch.setattr(threads, "get_thread_manager", lambda: chats)
    room_store = rooms.RoomStore(tmp_path / "rooms.json")
    monkeypatch.setattr(rooms, "get_room_store", lambda: room_store)
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", store)
    people = PersonaStore(tmp_path / "agents.json")
    from agent.lean import personas
    monkeypatch.setattr(personas, "get_persona_store", lambda: people)
    monkeypatch.setattr(lean_runtime, "get_persona_store", lambda: people)
    import agent.projects
    manager = agent.projects.ProjectManager(tmp_path / "projects")
    monkeypatch.setattr(agent.projects, "get_project_manager", lambda: manager)
    monkeypatch.setattr(config, "assistant_mode", "unified", raising=False)
    return SimpleNamespace(chats=chats)


def _chat_turn(env, monkeypatch, message: str, model: str = "Qwen4-35B-A3B") -> LeanTurn:
    chat = env.chats.create_thread(title="Talk", source="web")
    monkeypatch.setattr(lean_runtime.LeanSession, "_recall", lambda self, query, limit=8, **_k: [])
    session = lean_runtime.LeanSession(
        agent=SimpleNamespace(memory=None, llm_provider=SimpleNamespace(value="ollama"),
                              model_runtime=SimpleNamespace(model_id=model)),
        session_id=chat.thread_id, request_id="req-build", emit=lambda _event: None, cancel=threading.Event(),
        source="web", room=rooms.get_room_store().by_thread(chat.thread_id))
    return session._build_turn(session._chat_persona(), message, history=[], depth=0)


def _listed(turn: LeanTurn) -> set[str]:
    return {schema["function"]["name"] for schema in turn.toolbox.schemas()}


def test_a_build_request_in_chat_is_sent_the_tool_that_asks_for_a_folder(env, monkeypatch):
    """Before: a local model's list held 17 tools and not this one; it had to know to look for it."""
    turn = _chat_turn(env, monkeypatch, BUILD_REQUEST)
    assert {project_offer.NAME, "ask_user"} <= _listed(turn)
    note = turn.request_note
    assert "build or coding job" in note and project_offer.NAME in note and "ask_user" in note
    assert "doesn't exist yet" in note                       # a new folder is fine: it is created on approval
    assert turn.build_offer


def test_an_everyday_question_is_not_given_the_build_note(env, monkeypatch):
    turn = _chat_turn(env, monkeypatch, "what is the best app for taking notes?")
    assert "build or coding job" not in turn.request_note and not turn.build_offer


# ── the loop: a build request never ends on "I can't write files here" ─────────────────────────────────────────────

class _Client:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        turn = self.turns.pop(0)
        if turn.content and kw.get("on_content"):
            kw["on_content"](turn.content)
        return turn


def _loop(tmp_path, monkeypatch, turns, *, build: bool) -> tuple[_Client, list, LeanTurn, list]:
    attached: list = []

    class PM:
        def attach_folder(self, p, trust_state="trusted"):
            attached.append(p)
            return SimpleNamespace(id="proj-1")

    import agent.projects
    monkeypatch.setattr(agent.projects, "get_project_manager", lambda: PM())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    box = Toolbox(toolsets=["none"], session_id="s-build")
    tool = project_offer.tool("s-build", BUILD_REQUEST)
    box.native = {tool.name: tool}
    events: list = []

    def emit(event):
        events.append(event)
        if event.get("type") == "approval_request":
            threading.Thread(target=lambda: get_approval_broker().resolve(event["id"], "allow"), daemon=True).start()

    client = _Client(turns)
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="s-build", request_id="r", execution_id="e", emit=emit, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.promise_guard = False
    turn.build_offer = build
    return client, events, turn, attached


CANT = ("I can't create folders or write files directly in this chat. What I can do is put the three files in the side "
        "panel so you can download them.")


def test_a_reply_that_only_says_it_cannot_write_here_is_sent_back_once(tmp_path, monkeypatch):
    folder = tmp_path / "projects" / "starfall"
    offer = ToolCall("c1", project_offer.NAME, json.dumps({"path": str(folder), "why": "build the game"}))
    client, events, turn, attached = _loop(tmp_path, monkeypatch, [
        ModelTurn(content=CANT), ModelTurn(content="", tool_calls=[offer])], build=True)
    result = turn.run(BUILD_REQUEST)
    assert [e["type"] for e in events if e["type"] in {"build_offer_nudge", "approval_request"}] == ["build_offer_nudge",
                                                                                                    "approval_request"]
    assert folder.is_dir() and attached == [str(folder)]
    assert "side panel" not in result.text and "continuing the work there" in result.text
    assert project_offer.NAME in client.calls[1][-1]["content"]          # what the model was told after the first reply
    project_offer._pending.pop("s-build", None)


def test_the_nudge_is_given_once_and_a_second_plain_reply_is_shown(tmp_path, monkeypatch):
    client, events, turn, attached = _loop(tmp_path, monkeypatch, [
        ModelTurn(content=CANT), ModelTurn(content="Where should I put it? I need a folder from you.")], build=True)
    result = turn.run(BUILD_REQUEST)
    assert sum(e["type"] == "build_offer_nudge" for e in events) == 1 and not attached
    assert result.text == "Where should I put it? I need a folder from you."


def test_a_turn_that_is_not_a_build_request_is_left_alone(tmp_path, monkeypatch):
    client, events, turn, _attached = _loop(tmp_path, monkeypatch, [ModelTurn(content=CANT)], build=False)
    assert turn.run("what is a game loop?").text == CANT
    assert not any(e["type"] == "build_offer_nudge" for e in events)


# ── the folder offer is one small action: it is made without long thinking ─────────────────────────────────────────

def test_the_first_step_of_a_build_request_in_chat_uses_the_lowest_thinking_effort(env, monkeypatch):
    """Quiet-machine run, 13 December 2026: before making any call, Qwen4 at "high" spent its whole 8,192-token
    output limit (about 200 seconds) on a request whose only possible action here is to ask for a folder."""
    from agent.lean.provider import reasoning_effort_for
    turn = _chat_turn(env, monkeypatch, BUILD_REQUEST, model="qwen3.5:9b")      # a model the test provider can think on
    lowest = reasoning_effort_for(turn.client.endpoint, True, "low")
    assert turn.first_step_effort == lowest == "low"
    ordinary = _chat_turn(env, monkeypatch, "what is the best app for taking notes?", model="qwen3.5:9b")
    assert not ordinary.first_step_effort


def test_only_the_first_call_of_the_turn_is_lowered_and_the_setting_is_put_back(tmp_path, monkeypatch):
    seen: list = []

    class Client(_Client):
        reasoning_effort = "high"

        def stream_turn(self, messages, **kw):
            seen.append(self.reasoning_effort)
            return super().stream_turn(messages, **kw)

    vague = ToolCall("c1", project_offer.NAME, json.dumps({"path": "starfall", "why": "build the game"}))   # refused: no full path
    _client, events, turn, _attached = _loop(tmp_path, monkeypatch, [], build=True)
    turn.client = Client([ModelTurn(content="", tool_calls=[vague]), ModelTurn(content="Where should the folder go?")])
    turn.first_step_effort = "low"
    turn.run(BUILD_REQUEST)
    assert seen == ["low", "high"] and turn.client.reasoning_effort == "high"
    project_offer._pending.pop("s-build", None)


# ── after the folder is approved, "I'll continue there" is the right reply, not an empty promise ───────────────────

def test_an_approved_folder_ends_the_turn_at_once_with_echospeaks_own_line(tmp_path, monkeypatch):
    """Live, 13 December 2026, Qwen4. First pass (and baseline runs 2 and 3 on main): the folder was approved, the
    model said it would continue there as the tool's result asks, and the promise rule answered "you made no tool
    call". Third pass: the model did not stop at all, searched for write tools three times and ended at the step limit
    with "the tools here are read-only... attach the folder in the desktop app", while the work was about to continue
    by itself. The hand-over is a fact the harness knows, so the harness says it and ends the turn."""
    folder = tmp_path / "projects" / "starfall"
    offer = ToolCall("c1", project_offer.NAME, json.dumps({"path": str(folder), "why": "build the game"}))
    client, events, turn, attached = _loop(tmp_path, monkeypatch, [
        ModelTurn(content="", tool_calls=[offer]),
        ModelTurn(content="", tool_calls=[ToolCall("c2", "find_tools", json.dumps({"query": "write file terminal"}))]),
        ModelTurn(content="The tools here are read-only.")], build=True)
    turn.promise_guard = True
    result = turn.run(BUILD_REQUEST)
    assert attached == [str(folder)] and folder.is_dir()
    assert len(client.calls) == 1                               # no model call after the hand-over
    assert not [e for e in events if e.get("type") == "promise_nudge"]
    assert result.success and result.stop_reason == "deterministic_reply"
    assert str(folder) in result.text and "created" in result.text and "continu" in result.text
    project_offer._pending.pop("s-build", None)


def test_an_existing_folder_is_not_called_created(tmp_path, monkeypatch):
    folder = tmp_path / "projects" / "starfall"
    folder.mkdir(parents=True)
    offer = ToolCall("c1", project_offer.NAME, json.dumps({"path": str(folder), "why": "build the game"}))
    client, _events, turn, _attached = _loop(tmp_path, monkeypatch, [ModelTurn(content="", tool_calls=[offer])], build=True)
    result = turn.run(BUILD_REQUEST)
    assert len(client.calls) == 1 and str(folder) in result.text and "created" not in result.text
    project_offer._pending.pop("s-build", None)


def test_a_declined_folder_does_not_end_the_turn_that_way(tmp_path, monkeypatch):
    folder = tmp_path / "projects" / "starfall"
    offer = ToolCall("c1", project_offer.NAME, json.dumps({"path": str(folder), "why": "build the game"}))
    client, events, turn, attached = _loop(tmp_path, monkeypatch, [
        ModelTurn(content="", tool_calls=[offer]), ModelTurn(content="You declined, so nothing was created.")], build=True)
    turn.emit = lambda event: (events.append(event), event.get("type") == "approval_request" and threading.Thread(
        target=lambda: get_approval_broker().resolve(event["id"], "deny"), daemon=True).start())
    result = turn.run(BUILD_REQUEST)
    assert not attached and not folder.exists() and len(client.calls) == 2
    assert result.stop_reason != "deterministic_reply" and "declined" in result.text


def test_a_bare_promise_with_no_folder_handed_over_is_still_sent_back(tmp_path, monkeypatch):
    client, events, turn, _attached = _loop(tmp_path, monkeypatch, [
        ModelTurn(content="Sure, I'll set that up for you now."),
        ModelTurn(content="", tool_calls=[ToolCall("c1", project_offer.NAME, json.dumps(
            {"path": str(tmp_path / "projects" / "starfall"), "why": "build"}))]),
        ModelTurn(content="I'll continue in that folder.")], build=False)
    turn.promise_guard = True
    turn.run(BUILD_REQUEST)
    assert [e for e in events if e.get("type") == "promise_nudge"]
    project_offer._pending.pop("s-build", None)
