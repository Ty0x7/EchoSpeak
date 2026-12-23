"""Chats with an agent from before each had an entry in the list of conversations (threads.json) stay in reach.

The left bar and the Agents page are built from that list, so without an entry such a chat is saved but can't be opened."""
from __future__ import annotations

import pytest

from agent import session_overview, state, threads
from agent.lean import personas, rooms


@pytest.fixture
def home(tmp_path, monkeypatch):
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", store)
    monkeypatch.setattr(personas, "_STORE", personas.PersonaStore(tmp_path / "agents.json"))
    monkeypatch.setattr(rooms, "_STORE", rooms.RoomStore(tmp_path / "rooms.json"))
    monkeypatch.setattr(threads, "_thread_manager", threads.ThreadManager(tmp_path / "threads.json"))
    return store


def older_chat(store, *, agents=("scout",), name="Jarvis", messages=2, kind="direct"):
    """A chat that is saved, with its messages, but has no entry in the list."""
    room = rooms.get_room_store().create(name=name, agent_ids=list(agents), kind=kind)
    for n in range(messages):
        done = store.create_execution(request_id=f"{room.id}-{n}", kind="query", thread_id=room.thread_id, source="web",
                                      status="completed", query=f"question {n}")
        store.update_execution(done.id, response_preview=f"answer {n}")
    del threads.get_thread_manager()._threads[room.thread_id]
    threads.get_thread_manager()._save()
    return room


def listed():
    return {row["thread_id"]: row for row in session_overview.overview(limit=50)}


def test_an_older_agent_chat_is_listed_with_its_agent_and_messages(home):
    room = older_chat(home)
    row = listed()[room.thread_id]
    assert row["kind"] == "agent" and [a["id"] for a in row["agents"]] == ["scout"]
    assert row["message_count"] == 2  # the left bar leaves out chats with none
    assert row["last_request"] == "question 1"


def test_two_chats_with_the_same_agent_and_a_group_all_come_back_once(home):
    first, second = older_chat(home), older_chat(home, messages=3)
    group = older_chat(home, agents=("scout", "forge"), name="Shop team", kind="group")
    for _ in range(3):  # the list is asked for again and again
        rows = session_overview.overview(limit=50)
        assert sorted(row["thread_id"] for row in rows) == sorted(r.thread_id for r in (first, second, group))
    by = {row["thread_id"]: row for row in rows}
    assert [by[r.thread_id]["message_count"] for r in (first, second)] == [2, 3]
    assert by[group.thread_id]["kind"] == "group" and by[group.thread_id]["room_name"] == "Shop team"


def test_the_saved_chats_and_rooms_themselves_are_not_touched(home, tmp_path):
    room = older_chat(home)
    turns = [t.model_dump() for t in home.list_executions(room.thread_id)]
    saved_rooms = (tmp_path / "rooms.json").read_bytes()
    listed()
    assert [t.model_dump() for t in home.list_executions(room.thread_id)] == turns
    assert (tmp_path / "rooms.json").read_bytes() == saved_rooms
    # With nothing missing, asking for the list writes nothing at all.
    entries = (tmp_path / "threads.json")
    before = (entries.read_bytes(), entries.stat().st_mtime_ns)
    listed()
    assert (entries.read_bytes(), entries.stat().st_mtime_ns) == before


def test_it_can_be_renamed_and_stays_listed_after_a_restart(home, tmp_path, monkeypatch):
    room = older_chat(home)
    listed()
    assert threads.get_thread_manager().update_thread(room.thread_id, title="Trip")
    monkeypatch.setattr(threads, "_thread_manager", threads.ThreadManager(tmp_path / "threads.json"))
    assert listed()[room.thread_id]["title"] == "Trip"


def test_other_chats_keep_their_entry_and_order(home):
    chat = threads.get_thread_manager().create_thread(title="Shop", source="web")
    before = threads.get_thread_manager().get_thread(chat.thread_id).to_dict()
    room = older_chat(home)
    rows = listed()
    assert set(rows) == {chat.thread_id, room.thread_id}
    assert threads.get_thread_manager().get_thread(chat.thread_id).to_dict() == before


def test_an_archived_chat_and_a_deleted_one_do_not_come_back(home):
    kept = rooms.get_room_store().create(name="Glados", agent_ids=["forge"], kind="direct")
    threads.get_thread_manager().update_thread(kept.thread_id, archived=True)
    gone = older_chat(home)
    home.delete_session(gone.thread_id)
    assert listed() == {}
    assert threads.get_thread_manager().get_thread(gone.thread_id) is None


def test_a_chat_where_only_the_agent_wrote_is_not_taken_for_an_empty_one(home):
    room = rooms.get_room_store().direct("scout", "Jarvis")
    assert listed()[room.thread_id]["message_count"] == 0
    home.create_execution(request_id="check-in", kind="query", thread_id=room.thread_id, source="heartbeat",
                          status="completed", query="", record_user_message=False)
    assert listed()[room.thread_id]["message_count"] == 1


def test_a_room_nobody_wrote_in_is_not_added(home):
    room = older_chat(home, messages=0)
    assert room.thread_id not in listed()
