"""An approval or question that outlives its turn stays where the owner looks: the chat's state in the left bar
("Needs you") and the chat's own cards. It used to show only inside Activity."""
from __future__ import annotations

import time

import pytest

from agent import session_overview, state
from agent.coordination import Coordinator
from agent.lean import approvals


@pytest.fixture
def store(tmp_path, monkeypatch):
    saved = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", saved)
    monkeypatch.setattr(approvals, "_BROKER", approvals.ApprovalBroker())
    return saved


def wait_for_owner(store, tmp_path, *, session="shop", question=False):
    """A turn that stops at a card, as the loop records it. Returns its context and the card's id."""
    coord, tool = store.coordination, "ask_user" if question else "file_delete"
    work = coord.create(objective="Tidy the shop", agent_id="echo", session_id=session, tools=[tool])
    context = coord.claim(work["id"], session_id=session)
    coord.bind(context, [tool], project_root=str(tmp_path))
    if question:
        coord.question(context, "card", {"question": "Which colour?", "options": ["Blue", "White"]})
    else:
        coord.approval(context, approval_id="card", tool=tool, args={"path": "old.csv"}, summary="Delete old.csv", reason="it removes a file")
    return context


def restart(store):
    """What the next start does with the saved work."""
    store.coordination = Coordinator(store)
    store.coordination.reconcile()


def test_a_running_turns_own_card_is_not_taken_for_a_saved_one(store, tmp_path):
    wait_for_owner(store, tmp_path)
    card = approvals.waiting_cards("shop")[0]
    assert card["recovered"] and not card["open"]
    assert session_overview._waiting() == {}


@pytest.mark.parametrize("question, kind", [(False, "approval"), (True, "question")])
def test_after_a_restart_the_chat_still_says_it_waits_for_you(store, tmp_path, question, kind):
    wait_for_owner(store, tmp_path, question=question)
    restart(store)
    [card] = approvals.waiting_cards("shop")
    assert card["open"] and not card["expired"] and card["recovered"]
    assert session_overview._waiting() == {"shop": [kind]}
    assert approvals.waiting_cards("another chat") == []


def test_once_answered_or_left_the_chat_no_longer_waits(store, tmp_path):
    context = wait_for_owner(store, tmp_path)
    restart(store)
    store.coordination.decide("card", "deny")
    assert approvals.waiting_cards("shop") == [] and session_overview._waiting() == {}
    assert store.coordination.get(context.work_id)["status"] == "blocked"


def test_a_question_can_be_left_without_an_answer(store, tmp_path):
    context = wait_for_owner(store, tmp_path, question=True)
    restart(store)
    row = store.coordination.get(context.work_id)
    store.coordination.transition(row["id"], "cancelled", revision=row["revision"])
    assert approvals.waiting_cards("shop") == [] and session_overview._waiting() == {}


def test_a_card_older_than_a_day_stops_calling_for_you(store, tmp_path, monkeypatch):
    """Allow is refused by then, so only the chat still shows it, to be dismissed."""
    wait_for_owner(store, tmp_path)
    restart(store)
    later = time.time() + 86_500
    monkeypatch.setattr(approvals.time, "time", lambda: later)
    [card] = approvals.waiting_cards("shop")
    assert card["open"] and card["expired"]
    assert session_overview._waiting() == {}
