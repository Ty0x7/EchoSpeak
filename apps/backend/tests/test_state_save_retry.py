"""A save that fails once (a full disk) is written by the next save that works, so a restart loses nothing."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agent.state import StateStore


@pytest.fixture(autouse=True)
def _multi_writer(monkeypatch):
    monkeypatch.setenv("ECHOSPEAK_ALLOW_MULTI_WRITER", "1")


class _FullDisk:
    """The store's connection while the disk is full: statements run, then the commit fails and rolls back."""

    def __init__(self, real: sqlite3.Connection, *, big_only: bool = False) -> None:
        self.real, self.big_only, self.big, self.commits = real, big_only, False, 0

    def __getattr__(self, name):
        return getattr(self.real, name)

    def executemany(self, sql, rows):
        rows = list(rows)
        self.big = self.big or any(len(str(row[-1])) > 10_000 for row in rows)
        return self.real.executemany(sql, rows)

    def __enter__(self):
        self.big = False
        return self.real.__enter__()

    def __exit__(self, exc_type, exc, tb):
        self.commits += 1
        if exc_type is None and (self.big or not self.big_only):
            self.real.rollback()
            raise sqlite3.OperationalError("database or disk is full")
        return self.real.__exit__(exc_type, exc, tb)


def _fails(store: StateStore, action, **kwargs) -> _FullDisk:
    real, store._db = store._db, _FullDisk(store._db, **kwargs)
    full = store._db
    try:
        with pytest.raises(sqlite3.OperationalError):
            action()
    finally:
        store._db = real
    return full


def _say(store: StateStore, turn_id: str, text: str, kind: str = "assistant_message"):
    return store.add_item(turn_id=turn_id, item_type=kind, status="complete", session_id="chat-a", payload={"text": text})


def _texts(store: StateStore, turn_id: str) -> list[str]:
    return [item.payload.get("text") for item in store.list_items(turn_id)]


def _rows(store: StateStore, kind: str) -> set[str]:
    return {row[0] for row in store._db.execute("SELECT id FROM records WHERE kind = ?", (kind,))}


def test_a_reply_lost_to_a_full_disk_is_written_by_the_next_item(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _fails(store, lambda: _say(store, turn.id, "the pelican answer"))
    _say(store, turn.id, "second")

    reloaded = StateStore(tmp_path)
    assert sorted(_texts(reloaded, turn.id)) == ["hello", "second", "the pelican answer"]
    assert [hit["session_id"] for hit in reloaded.search_messages("pelican")] == ["chat-a"]
    assert [event.payload.get("text") for event in reloaded._events if event.event_type == "item.assistant_message"] == [
        "the pelican answer", "second"]


def test_the_last_reply_of_a_turn_is_written_when_the_turn_is_closed(tmp_path: Path):
    """Nothing else is said after the lost reply: saving any other kind of record brings it along."""
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _fails(store, lambda: _say(store, turn.id, "the answer"))
    store.update_execution(turn.id, status="completed", success=True)
    assert _texts(StateStore(tmp_path), turn.id) == ["hello", "the answer"]


def test_a_canceled_approval_stays_canceled_after_a_restart(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    approval = store.create_approval(thread_id="chat-a", execution_id=turn.id, tool="file_delete")
    _fails(store, lambda: store.update_approval(approval.id, status="canceled"))
    store.create_approval(thread_id="chat-b", execution_id="", tool="file_write")
    assert StateStore(tmp_path).get_approval(approval.id).status == "canceled"


def test_a_lost_tool_result_is_written_later(tmp_path: Path):
    store = StateStore(tmp_path)
    run = store.create_tool_run(turn_id="t1", tool_name="terminal", session_id="chat-a")
    _fails(store, lambda: store.finish_tool_run(run.id, {"success": True, "status": "complete"}))
    store.get_thread_state("chat-b")
    assert StateStore(tmp_path).get_tool_run(run.id).status == "complete"


def test_a_discarded_turn_does_not_come_back(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="heron check-in")
    store.create_tool_run(turn_id=turn.id, tool_name="terminal", session_id="chat-a")
    store.update_execution(turn.id, status="completed", success=True)
    _fails(store, lambda: store.discard_turn(turn.id))
    store.get_thread_state("chat-b")

    reloaded = StateStore(tmp_path)
    assert reloaded.get_execution(turn.id) is None
    assert reloaded.list_items(turn.id) == [] and reloaded.list_tool_runs(turn.id) == []
    assert reloaded.search_messages("heron") == []


def test_a_rolled_back_removal_is_still_known(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    store._executions.pop(turn.id)
    _fails(store, store._persist_executions)
    assert _rows(store, "executions") == {turn.id}
    store._persist_executions()
    assert _rows(store, "executions") == set()


def test_changes_waiting_behind_a_failed_save_are_written_too(tmp_path: Path):
    store = StateStore(tmp_path)
    store.update_thread_state("chat-a", active_project_id="p1")
    approval = store.create_approval(thread_id="chat-a", execution_id="", tool="file_write")
    _fails(store, lambda: store.claim_pending_approval(approval.id))
    store.get_thread_state("chat-b")
    assert StateStore(tmp_path).get_thread_state("chat-a").execution_status == "in_progress"

    _fails(store, lambda: store.update_approval(approval.id, status="pending"))
    _fails(store, lambda: store.detach_project("p1"))
    store.get_thread_state("chat-c")
    reloaded = StateStore(tmp_path)
    assert reloaded.get_thread_state("chat-a").active_project_id == ""
    assert reloaded.get_approval(approval.id).status == "canceled"


def test_a_record_that_still_does_not_fit_holds_nothing_back(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _fails(store, lambda: _say(store, turn.id, "x" * 20_000), big_only=True)
    _fails(store, lambda: _say(store, turn.id, "small one"))
    _fails(store, lambda: store.create_tool_run(turn_id=turn.id, tool_name="terminal", session_id="chat-a", run_id="r1"))
    real, store._db = store._db, _FullDisk(store._db, big_only=True)
    store.get_thread_state("chat-b")  # the big one fails again, quietly, and moves behind the others
    store.get_thread_state("chat-c")
    store._db = real
    reloaded = StateStore(tmp_path)
    assert _texts(reloaded, turn.id) == ["hello", "small one"] and reloaded.get_tool_run("r1")
    store.get_thread_state("chat-d")
    assert len(_texts(StateStore(tmp_path), turn.id)) == 3


def test_a_record_the_database_can_never_take_does_not_block_later_saves(tmp_path: Path):
    """Half of a surrogate pair can't be stored as UTF-8, on any disk. It fails once, as before, and is left at that."""
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    with pytest.raises(UnicodeEncodeError):
        store.update_execution(turn.id, response_preview="ok", tool_latencies_ms=[], error="\ud83d")
    for number in range(3):
        store.create_execution(thread_id=f"other-{number}", query="fine")
    assert len(StateStore(tmp_path).list_executions()) == 4
    assert not store._unsaved


def test_a_deleted_chat_is_not_written_back(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _fails(store, lambda: _say(store, turn.id, "the answer"))
    store.delete_session("chat-a")
    store.get_thread_state("chat-b")
    assert _rows(store, "items") == set() and _rows(store, "thread_state") == {"chat-b"}


def test_an_ordinary_save_writes_only_what_changed(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    statements: list[str] = []
    store._db.set_trace_callback(statements.append)
    _say(store, turn.id, "one")
    writes = [sql for sql in statements if sql.startswith("INSERT INTO records")]
    commits = [sql for sql in statements if sql == "COMMIT"]
    store._persist_runtime_activity()
    assert len(writes) == 1 and len(commits) == 2  # the item, then its event
    assert len([sql for sql in statements if sql == "COMMIT"]) == 2  # nothing changed, nothing written
