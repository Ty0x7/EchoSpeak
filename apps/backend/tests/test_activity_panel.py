"""What the side panel's Activity reads: a chat's background commands, and whether a chat went on after a cut-off run."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agent.lean import background, terminal
from api.routes import chat, lean


@pytest.fixture
def running(monkeypatch, tmp_path):
    """One command in "mine" and one in "other", both alive until stopped."""
    alive, printed = {"a", "b"}, {"a": "Local: \x1b[36mhttp://0.0.0.0:5173/\x1b[39m\nhttps://example.com", "b": ""}
    make = lambda key, chat_id, **more: terminal.BackgroundProcess(key, f"run {key}", str(tmp_path), more.pop("mode", "host"),
                                                                   tmp_path / key, session_id=chat_id, server=True, **more)
    monkeypatch.setattr(terminal, "_PROCESSES", {"a": make("a", "mine"), "b": make("b", "other")})
    monkeypatch.setattr(terminal, "_process_alive", lambda proc: proc.id in alive)
    monkeypatch.setattr(terminal, "_tail", lambda proc, *a, **k: printed[proc.id])

    def stop(processes):
        for proc in processes:
            alive.discard(proc.id)
        return [proc.command for proc in processes]
    monkeypatch.setattr(terminal, "_stop_each", stop)
    return alive


def test_a_chat_sees_only_its_own_commands_with_an_address_this_pc_can_open(running):
    items = lean.background_commands("mine")["items"]
    assert [(row["id"], row["command"], row["address"]) for row in items] == [("a", "run a", "http://127.0.0.1:5173/")]
    assert lean.background_commands("nobody") == {"items": []}


@pytest.mark.parametrize("change", [{"mode": "docker"}, {"chat_network": True}])
def test_no_address_for_a_command_in_a_network_of_its_own(running, change):
    for name, value in change.items():
        setattr(terminal._PROCESSES["a"], name, value)
    assert background.running_in("mine")[0]["address"] == ""


def test_stop_ends_one_command_and_never_another_chats(running):
    with pytest.raises(HTTPException) as other:
        lean.stop_background_command("b", "mine")
    assert other.value.status_code == 404 and running == {"a", "b"}
    assert lean.stop_background_command("a", "mine") == {"ok": True}
    assert running == {"b"} and lean.background_commands("mine") == {"items": []}
    with pytest.raises(HTTPException) as gone:
        lean.stop_background_command("a", "mine")
    assert gone.value.status_code == 404


def test_a_command_that_does_not_stop_is_said_so(running, monkeypatch):
    monkeypatch.setattr(terminal, "_stop_each", lambda processes: [])
    with pytest.raises(HTTPException) as stuck:
        lean.stop_background_command("a", "mine")
    assert stuck.value.status_code == 409


@pytest.mark.parametrize("status, last, expected", [
    ("interrupted", 20.0, True),      # an answer that went on after the restart
    ("interrupted", 5.0, False),      # nothing came after it: the cut-off text is still worth showing
    ("interrupted", None, False),
    ("completed", 20.0, None),
])
def test_a_cut_off_run_says_whether_the_chat_went_on(monkeypatch, status, last, expected):
    from agent import query_journal
    monkeypatch.setattr(query_journal, "get_query_journal", lambda: SimpleNamespace(
        list=lambda session: [{"id": "run", "status": status, "updated": 10.0}]))
    monkeypatch.setattr(chat, "get_state_store", lambda: SimpleNamespace(
        list_executions=lambda session, limit: [] if last is None else [SimpleNamespace(created_at=last)]))
    assert chat.query_runs("some-chat")["items"][0].get("continued") is expected
