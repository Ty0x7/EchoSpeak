"""LEAN_THINKING_AUTO: a per-turn thinking decision by fixed rules (agent/lean/thinking_auto.py, session s12 6b.1).

Start low; go up to the owner's level after a turn that did not succeed, for a research run, or when asked in
words; never come back down in that conversation (each change of level re-reads the conversation on Qwen4).
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from agent import state, threads
from agent.lean import rooms, thinking_auto
from agent.lean import runtime as lean_runtime
from agent.lean.personas import PersonaStore
from config import config


# ── the rule ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_conversation_starts_low():
    assert thinking_auto.decide("high", "rename the photos in ~/Pictures by date") == ("low", "start low")


@pytest.mark.parametrize("message", ["Think harder about this one: why does the cache miss?",
                                     "take your time and check every module", "Do a deep dive on the parser"])
def test_asking_in_words_keeps_the_owners_level(message):
    assert thinking_auto.decide("high", message)[0] == "high"


def test_a_research_run_keeps_the_owners_level():
    assert thinking_auto.decide("ultra", "compare the sources", research=True) == ("ultra", "research run")


def test_after_a_turn_that_did_not_succeed_the_owners_level_is_used():
    assert thinking_auto.decide("high", "try again", state={"last_succeeded": False}) == (
        "high", "the previous turn did not succeed")


def test_once_raised_it_never_comes_back_down():
    assert thinking_auto.decide("high", "thanks, now list the files", state={"raised": True, "last_succeeded": True})[0] == "high"


def test_the_owners_lowest_level_is_left_as_it_is():
    assert thinking_auto.decide("minimal", "hi")[0] == "minimal"


@pytest.mark.parametrize(("success", "stops", "expected"), [
    (True, ["", "deterministic_reply"], True),
    (True, ["max_steps"], False),
    (True, ["unverified_claim"], False),
    (True, ["output_limit"], False),
    (False, [""], False),
])
def test_what_counts_as_a_turn_that_succeeded(success, stops, expected):
    assert thinking_auto.succeeded({"success": success}, stops) is expected


# ── in a session: decided once per turn, remembered across turns ──────────────────────────────────────────────────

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
    monkeypatch.setattr(config, "assistant_mode", "unified", raising=False)
    monkeypatch.setattr(config, "lean_thinking_auto", True, raising=False)
    return SimpleNamespace(chat=chats.create_thread(title="Talk", source="web"))


def _session(env, events, effort="high"):
    return lean_runtime.LeanSession(
        agent=SimpleNamespace(memory=None, llm_provider=SimpleNamespace(value="localai"),
                              model_runtime=SimpleNamespace(model_id="Qwen4-35B-A3B")),
        session_id=env.chat.thread_id, request_id="req", emit=events.append, cancel=threading.Event(),
        source="web", room=rooms.get_room_store().by_thread(env.chat.thread_id), reasoning_effort=effort)


class _Result:
    def __init__(self, stop_reason=""):
        self.stop_reason = stop_reason


def test_a_session_starts_low_goes_up_after_a_failed_turn_and_stays_up(env):
    levels = []
    for message, outcome in [("list my notes", (True, "")),            # turn 1: start low; succeeds
                             ("now sort them by date", (True, "max_steps")),  # turn 2: still low; stopped at a limit
                             ("try again", (True, "")),                # turn 3: up to the owner's level
                             ("thanks, and the old ones?", (True, ""))]:  # turn 4: stays up
        events: list = []
        session = _session(env, events)
        persona = session.personas.default()
        decided = session._decide_thinking(persona, message)
        levels.append((session.reasoning_effort, [e for e in events if e["type"] == "thinking_decision"][0]["reason"]))
        session.results = [_Result(outcome[1])]
        session._remember_thinking(decided, {"success": outcome[0]})
    assert levels == [("low", "start low"), ("low", "start low"), ("high", "the previous turn did not succeed"),
                      ("high", "raised earlier in this conversation")]


def test_the_decided_level_is_what_the_model_is_sent(env):
    session = _session(env, [])
    persona = session.personas.default()
    session._decide_thinking(persona, "list my notes")
    from agent.lean.provider import reasoning_effort_for
    endpoint = session._endpoint_for(persona)
    assert session._client_for(persona).reasoning_effort == reasoning_effort_for(endpoint, True, "low")


def test_off_by_default_nothing_changes(env, monkeypatch):
    monkeypatch.setattr(config, "lean_thinking_auto", False, raising=False)
    events: list = []
    session = _session(env, events)
    assert session._decide_thinking(session.personas.default(), "list my notes") is None
    assert session.reasoning_effort == "high" and not [e for e in events if e["type"] == "thinking_decision"]
