"""Every chat has someone who answers, and an agent can have many chats.

The owner chooses who answers when a chat starts. The existing long conversations with an agent stay exactly as they
are, and the agent's own messages (check-ins, notes) keep landing in the first one. No model calls; real stores in a
temp folder.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import environments, state, threads
from agent.lean import rooms


@pytest.fixture
def env(tmp_path, monkeypatch):
    import api.routes.lean as lean_routes
    from config import config

    monkeypatch.setattr(config, "assistant_mode", "unified")
    chats = threads.ThreadManager(tmp_path / "threads.json")
    monkeypatch.setattr(threads, "get_thread_manager", lambda: chats)
    store = rooms.RoomStore(tmp_path / "rooms.json")
    monkeypatch.setattr(rooms, "get_room_store", lambda: store)
    monkeypatch.setattr(lean_routes, "get_room_store", lambda: store)
    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    app = FastAPI()
    app.include_router(lean_routes.router)
    return chats, store, TestClient(app)


def _choose(client, thread_id, agent_id):
    return client.put(f"/lean/threads/{thread_id}/agent", json={"agent_id": agent_id})


def test_choose_who_answers_in_a_new_chat(env):
    chats, store, client = env
    chat = chats.create_thread(title="New Session", source="web")
    assert environments.environment_of(chat.thread_id) == "chat"  # Echo, unless someone else is chosen

    chosen = _choose(client, chat.thread_id, "scout")
    assert chosen.status_code == 200 and chosen.json()["agent_id"] == "scout"
    room = store.by_thread(chat.thread_id)
    assert room.kind == "direct" and room.agent_ids == ["scout"]
    assert environments.environment_of(chat.thread_id) == "agents"

    # Changing your mind keeps the same conversation: no second room, and Echo again means no room.
    assert _choose(client, chat.thread_id, "forge").status_code == 200
    assert [r.agent_ids for r in store.list() if r.thread_id == chat.thread_id] == [["forge"]]
    assert _choose(client, chat.thread_id, "echo").status_code == 200
    assert store.by_thread(chat.thread_id) is None
    assert environments.environment_of(chat.thread_id) == "chat"


def test_an_agent_has_many_chats_each_named_after_its_topic(env):
    chats, store, client = env
    first, second = (chats.create_thread(title="New Session", source="web") for _ in range(2))
    for thread, text in ((first, "Plan a weekend in Lisbon"), (second, "What can I plant in March")):
        assert _choose(client, thread.thread_id, "scout").status_code == 200
        named = chats.record_user_message(thread.thread_id, text)
        assert named.title and named.title != "Jarvis" and named.auto_title_pending
    assert {r.thread_id for r in store.list() if r.agent_ids == ["scout"]} == {first.thread_id, second.thread_id}


def test_who_answers_stays_once_the_chat_has_started(env):
    chats, store, client = env
    chat = chats.create_thread(title="New Session", source="web")
    chats.record_user_message(chat.thread_id, "Hello")
    refused = _choose(client, chat.thread_id, "scout")
    assert refused.status_code == 409 and "Start a new one" in refused.json()["detail"]
    assert store.by_thread(chat.thread_id) is None

    kept = chats.create_thread(title="New Session", source="web")
    _choose(client, kept.thread_id, "scout")
    chats.record_user_message(kept.thread_id, "Hello")
    assert _choose(client, kept.thread_id, "echo").status_code == 409
    assert store.by_thread(kept.thread_id).agent_ids == ["scout"]


def test_refusals(env):
    chats, store, client = env
    chat = chats.create_thread(title="New Session", source="web")
    assert _choose(client, chat.thread_id, "nobody").status_code == 400
    assert _choose(client, "missing", "scout").status_code == 404
    # The model's own name for a chat is not an agent to choose.
    assert _choose(client, chat.thread_id, "chat").status_code == 400
    group = store.create(name="Team", agent_ids=["scout", "forge"], kind="group")
    assert _choose(client, group.thread_id, "scout").status_code == 409
    assert store.by_thread(group.thread_id).agent_ids == ["scout", "forge"]
    for made in (chats.create_thread(title="Discord", source="discord"),
                 chats.create_thread(title="Code", source="web", surface="code")):
        assert _choose(client, made.thread_id, "scout").status_code == 409
        assert store.by_thread(made.thread_id) is None


def test_a_chat_made_as_a_room_keeps_a_room_for_echo(env):
    _, store, client = env
    contact = store.create(name="Jarvis", agent_ids=["scout"], kind="direct")
    assert _choose(client, contact.thread_id, "echo").status_code == 200
    assert store.by_thread(contact.thread_id).agent_ids == ["echo"]


def test_the_long_chat_is_kept_and_stays_where_the_agent_writes(env):
    chats, store, client = env
    old = store.direct("scout", "Jarvis")
    chats.record_user_message(old.thread_id, "Hello Jarvis")
    store.touch(old.id, "Hello")
    before = chats.get_thread(old.thread_id).to_dict()

    new = chats.create_thread(title="New Session", source="web")
    _choose(client, new.thread_id, "scout")
    assert store.direct("scout", "Jarvis").thread_id == old.thread_id
    assert chats.get_thread(old.thread_id).to_dict() == before

    # Also after a restart, whatever order the file is in.
    store._rooms = dict(reversed(list(store._rooms.items())))
    store._save()
    again = rooms.RoomStore(store.path)
    assert again.direct("scout", "Jarvis").thread_id == old.thread_id


def test_an_agents_messages_never_land_in_a_chat_left_empty(env):
    chats, store, client = env
    empty = chats.create_thread(title="New Session", source="web")
    _choose(client, empty.thread_id, "forge")
    used = chats.create_thread(title="New Session", source="web")
    _choose(client, used.thread_id, "forge")
    store.touch(store.by_thread(used.thread_id).id, "Done")
    assert store.direct("forge", "Glados").thread_id == used.thread_id


def test_a_failed_save_changes_nothing(env, monkeypatch):
    _, store, _ = env
    chat = threads.get_thread_manager().create_thread(title="New Session", source="web")

    def broken():
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", broken)
    with pytest.raises(OSError):
        store.answer_with(chat.thread_id, "scout", "Jarvis")
    assert store.by_thread(chat.thread_id) is None


def test_a_retried_chat_stays_with_its_agent_and_keeps_its_topic(env):
    from agent.chat_branches import branch_before_prompt

    chats, store, client = env
    chat = chats.create_thread(title="New Session", source="web")
    _choose(client, chat.thread_id, "scout")
    chats.update_thread(chat.thread_id, title="Weekend in Lisbon")
    turn = state.get_state_store().create_execution(thread_id=chat.thread_id, source="web", kind="query", query="Plan it")
    state.get_state_store().update_execution(turn.id, status="completed", success=True)

    branch = branch_before_prompt(chat.thread_id, execution_id=turn.id)
    assert branch.title == "Weekend in Lisbon · branch"
    assert store.by_thread(branch.thread_id).agent_ids == ["scout"]
