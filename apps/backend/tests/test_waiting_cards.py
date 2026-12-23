"""An approval or question that outlives its turn stays where the owner looks: the chat's state in the left bar
("Needs you") and the chat's own cards. It used to show only inside Activity."""
from __future__ import annotations

import time

import pytest

from agent import session_overview, state
from agent.coordination import Coordinator
from agent.lean import approvals
from tests.test_native_agent_lifecycle import env  # noqa: F401 (fixture)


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


@pytest.fixture
def tools_known(monkeypatch):
    """The tools the app has registered, and the switches they need. It registers them when the first agent starts."""
    from types import SimpleNamespace

    from agent.tool_registry import ToolRegistry

    def know(*flags):
        monkeypatch.setattr(ToolRegistry, "get_all", classmethod(lambda cls: {f: SimpleNamespace(policy_flags=(f,)) for f in flags}))
    return know


def test_allow_works_right_after_a_restart_before_any_agent_has_started(store, tmp_path, tools_known):
    tools_known("ALLOW_EMAIL", "ALLOW_CALENDAR")
    context = wait_for_owner(store, tmp_path)
    restart(store)
    tools_known()
    assert store.coordination.decide("card", "allow")["status"] == "approved"
    assert store.coordination.get(context.work_id)["status"] == "ready"


@pytest.mark.parametrize("known_again", [True, False])
def test_allow_is_refused_when_a_safety_switch_really_changed(store, tmp_path, monkeypatch, tools_known, known_again):
    from config import config

    tools_known("ALLOW_EMAIL")
    wait_for_owner(store, tmp_path)
    restart(store)
    tools_known(*(["ALLOW_EMAIL"] if known_again else []))
    monkeypatch.setattr(config, "allow_email", not config.allow_email)
    with pytest.raises(PermissionError, match="stale"):
        store.coordination.decide("card", "allow")


def test_allow_is_refused_when_there_is_a_switch_the_card_never_saw(store, tmp_path, tools_known):
    tools_known()
    wait_for_owner(store, tmp_path)
    tools_known("ALLOW_EMAIL")
    with pytest.raises(PermissionError, match="stale"):
        store.coordination.decide("card", "allow")


def test_the_turn_that_carries_on_is_told_what_was_allowed_and_does_it_once(env, monkeypatch):
    """It used to get only the first request, so after a restart an Allow could end as "completed" with nothing done."""
    from types import SimpleNamespace

    from agent.coordination_service import resume
    from agent.lean import loop, runtime
    from agent.lean.provider import ModelTurn, ToolCall
    from agent.lean.toolbox import NativeTool
    from tests import test_native_agent_lifecycle as life

    saved, _, _ = env
    done, native = [], runtime.LeanSession._native_tools
    monkeypatch.setattr(runtime.LeanSession, "_native_tools", lambda self, *a, **k: native(self, *a, **k) + [
        NativeTool("fixture_action", "act", {"type": "object", "properties": {}}, lambda _: done.append(1) or "done", always=True)])
    monkeypatch.setattr(loop, "tool_needs_approval", lambda entry, name, args: (name == "fixture_action", "Review this"))
    act = lambda n: ModelTurn(tool_calls=[ToolCall(n, "fixture_action", "{}")])
    life.install_clients(monkeypatch, {"echo": [act("a1"), ModelTurn(content="Waiting.")]})
    out = life.run(source="routine")
    restart(saved)
    [card] = saved.coordination.view("approvals")
    saved.coordination.decide(card["id"], "allow")
    clients = life.install_clients(monkeypatch, {"echo": [act("a2"), ModelTurn(content="Done.")]})
    resume(out["work"]["id"], "native", agent_factory=lambda _: SimpleNamespace(memory=None))
    told = str(clients["echo"].calls[0])
    assert "The owner has now allowed that one action" in told and "Call fixture_action" in told
    assert done == [1] and saved.coordination.allowed_action(out["work"]["id"]) == {}


@pytest.mark.parametrize("args, shown", [({"path": "old.csv"}, True), ({"path": "a.md", "content": "delete everything " * 60}, False)])
def test_only_short_arguments_are_repeated_and_the_tool_is_listed(store, tmp_path, args, shown):
    from types import SimpleNamespace

    from agent.lean.runtime import LeanSession

    coord = store.coordination
    work = coord.create(objective="Tidy", agent_id="echo", session_id="shop", tools=["file_delete"])
    context = coord.claim(work["id"], session_id="shop")
    coord.approval(context, approval_id="card", tool="file_delete", args=args, summary="x", reason="x")
    restart(store)
    box = SimpleNamespace(names={"file_delete"}, deferred={"file_delete"}, schema_version=0, notes=[])
    LeanSession._note_allowed_action(None, box, SimpleNamespace(coordinator=store.coordination, work_id=work["id"], principal="owner"))
    assert box.notes == [] and box.deferred  # not answered yet
    store.coordination.decide("card", "allow")
    LeanSession._note_allowed_action(None, box, SimpleNamespace(coordinator=store.coordination, work_id=work["id"], principal="owner"))
    assert not box.deferred and ("old.csv" in box.notes[0]) is shown and "delete everything" not in box.notes[0]


def test_a_relative_path_on_a_saved_card_is_a_file_of_the_project(store, tmp_path):
    """The chat's own work is made in the middle of its turn; it did not know its folder, so the check looked elsewhere."""
    from types import SimpleNamespace

    from agent.lean.runtime import LeanSession

    (tmp_path / "old.csv").write_text("a")
    chat = SimpleNamespace(work_context=None, session_id="shop", _user_message="Delete old.csv", _continued=lambda: (False, None),
                           _goal=lambda m: m, principal_id="owner", request_id="r1", _taint=[], _owner_chat=lambda: True,
                           project_root=str(tmp_path))
    context = LeanSession._ensure_work(chat, SimpleNamespace(id="echo", budget=None), tools=["file_delete"])
    store.coordination.approval(context, approval_id="card", tool="file_delete", args={"path": "old.csv"}, summary="x", reason="x")
    restart(store)
    (tmp_path / "old.csv").write_text("the owner added something")
    with pytest.raises(PermissionError, match="stale"):
        store.coordination.decide("card", "allow")
