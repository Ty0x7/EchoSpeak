"""Scheduled routines keep their schedule: each occurrence runs once, and one that waits for the owner doesn't stop the rest."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from agent import notifications, reminders, routines, state
from agent.lean import automations, personas, stop
from agent.state import get_state_store
from agent.threads import get_thread_manager

REAL = datetime


class Clock(REAL):
    t: REAL = REAL(2026, 12, 20, 12).astimezone()

    @classmethod
    def now(cls, tz=None):
        return cls.t.astimezone(tz) if tz else cls.t.replace(tzinfo=None)


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The real scheduler, runner and work ledger; only the clock and the model turn are stand-ins."""
    monkeypatch.setattr(state, "_state_store", state.StateStore(tmp_path / "state"))
    monkeypatch.setattr(personas, "_STORE", personas.PersonaStore(tmp_path / "agents.json"))
    manager = routines.RoutineManager(tmp_path / "routines")
    monkeypatch.setattr(routines, "_routine_manager", manager)
    monkeypatch.setattr(routines, "datetime", Clock)
    notifications.reset()
    app = SimpleNamespace(manager=manager, ends="completed", ran=[])

    def turn(agent, *, session_id, work_id, **kwargs):
        """One model turn; ``app.ends`` says how it goes."""
        ledger = get_state_store().coordination
        context = ledger.claim(work_id, session_id=session_id)
        app.ran.append(Clock.t.strftime("%d %H:%M"))
        if app.ends == "killed":
            raise KeyboardInterrupt  # the process dies: nothing after this point runs
        work = ledger.finish(context, status=app.ends, result=f"report {len(app.ran)}")
        return {"success": app.ends == "completed", "response": f"report {len(app.ran)}", "work": work}

    monkeypatch.setattr(automations, "run_lean_query", turn)
    manager.set_run_callback(automations.routine_runner(lambda session_id: None))

    def check(when: str) -> list[str]:
        """The scheduler's check at a local time; returns the runs it started."""
        Clock.t = REAL.fromisoformat(f"2026-12-{when}").astimezone()
        before = len(app.ran)
        manager._check_scheduled_routines()
        return app.ran[before:]

    def killed_at(when: str) -> None:
        app.ends = "killed"
        with pytest.raises(KeyboardInterrupt):
            check(when)
        app.ends = "completed"
        # EchoSpeak starts again: routines are read from disk and the ledger marks what was running.
        manager._cache.clear()
        manager._load_all()
        get_state_store().coordination.reconcile()

    def daily(**kwargs):
        Clock.t = REAL(2026, 12, 20, 12).astimezone()
        return manager.create_routine(name="Morning news", schedule="0 9 * * *", action_config={"query": "news"}, **kwargs).id

    app.check, app.killed_at, app.daily = check, killed_at, daily
    app.routine = lambda identity: manager.get_routine(identity)
    app.works = lambda: sorted(w["status"] for w in get_state_store().coordination.view("works"))
    return app


def _local(value: str) -> str:
    return REAL.fromisoformat(value).astimezone().strftime("%d %H:%M")


# ── a new routine ───────────────────────────────────────────────────────────
def test_a_new_routine_runs_on_its_second_day_too(app):
    identity = app.daily()  # as the Routines page makes it: no chat yet
    assert [app.check(f"{day}T09:00:30") for day in (21, 22, 23)] == [["21 09:00"], ["22 09:00"], ["23 09:00"]]
    assert app.routine(identity).run_count == 3
    assert app.works() == ["completed"] * 3


def test_a_first_run_cut_short_is_not_lost(app):
    identity = app.daily()
    app.killed_at("21T09:00:30")
    assert app.check("21T09:05") == [] and "interrupted" in app.works()  # found, and not repeated by itself
    assert app.check("22T09:00:30") == ["22 09:00"]
    assert app.routine(identity).run_count == 1


def test_a_repeating_reminder_whose_chat_is_gone_keeps_its_occurrence(app):
    Clock.t = REAL(2026, 12, 20, 12).astimezone()
    routine = reminders.create(message="Water the plants", at=REAL(2026, 12, 21, 9).astimezone(), repeat="daily",
                               session_id="no-such-chat")
    due = routine.next_run
    Clock.t = REAL(2026, 12, 21, 9, 0, 30).astimezone()
    reminders.fire(routine)
    assert routine.next_run == due  # finding a chat for it doesn't move the schedule
    assert get_thread_manager().get_thread(routine.session_id).title == "Reminders"


def test_only_a_change_to_the_schedule_moves_the_next_run(app):
    routine = app.routine(app.daily())
    due = routine.next_run
    Clock.t = REAL(2026, 12, 21, 9, 5).astimezone()  # it is due now
    app.manager.update_routine(routine.id, name="News", action_config={"query": "x"}, session_id="chat")
    assert routine.next_run == due
    # The Routines page sends the whole form, also when only the name changed.
    app.manager.update_routine(routine.id, name="Papers", schedule="0 9 * * *", trigger_type="schedule", enabled=True)
    assert routine.next_run == due
    app.manager.update_routine(routine.id, enabled=False)
    app.manager.update_routine(routine.id, enabled=True)
    assert _local(routine.next_run) == "22 09:00"  # switched on again: from the next time, not the one it missed
    app.manager.update_routine(routine.id, schedule="30 10 * * *")
    assert _local(routine.next_run) == "21 10:30"


# ── an occurrence that waits for the owner ──────────────────────────────────
def test_an_interrupted_run_does_not_stop_the_next_ones(app):
    identity = app.daily()
    app.check("21T09:00:30")
    app.killed_at("22T09:00:30")
    assert app.check("22T09:05") == [] and app.check("22T09:06") == []
    assert app.routine(identity).run_count == 1 and _local(app.routine(identity).next_run) == "23 09:00"
    assert app.check("23T09:00:30") == ["23 09:00"] and app.check("24T09:00:30") == ["24 09:00"]
    assert app.routine(identity).run_count == 3
    assert app.works() == ["completed"] * 3 + ["interrupted"]  # still there for the owner, never repeated


def test_an_interrupted_run_stays_on_the_owners_list(app):
    from agent import attention

    app.daily()
    app.killed_at("21T09:00:30")
    app.check("21T09:05")
    app.check("22T09:00:30")
    assert [i.title for i in attention._work()] == ["A task was interrupted"]


@pytest.mark.parametrize("ends", ["waiting_approval", "waiting_input", "blocked", "unknown", "paused", "interrupted"])
def test_every_kind_of_waiting_run_lets_the_next_one_run(app, ends):
    identity = app.daily()
    app.ends = ends
    assert app.check("21T09:00:30") == ["21 09:00"]
    app.ends = "completed"
    assert app.check("21T09:01:30") == [] and app.routine(identity).run_count == 0
    assert app.check("22T09:00:30") == ["22 09:00"]
    assert app.routine(identity).run_count == 1 and app.works() == sorted(["completed", ends])


def test_days_missed_after_an_interruption_run_once_not_in_a_burst(app):
    identity = app.daily()
    app.killed_at("21T09:00:30")
    # EchoSpeak stays closed until the 26th at noon.
    runs = [run for minute in range(6) for run in app.check(f"26T12:0{minute}")]
    assert len(runs) == 1  # the missed days are caught up once, as for a routine that wasn't interrupted
    assert app.routine(identity).run_count == 1 and _local(app.routine(identity).next_run) == "27 09:00"


def test_a_late_run_that_ends_up_waiting_is_not_followed_by_another(app):
    identity = app.daily()
    app.ends = "waiting_approval"
    runs = [run for minute in range(6) for run in app.check(f"26T12:0{minute}")]  # closed since the 20th
    assert len(runs) == 1 and _local(app.routine(identity).next_run) == "27 09:00"


def test_an_approved_run_still_finishes_and_delivers_after_the_schedule_moved_on(app):
    identity = app.daily(delivery_channels=["web", "desktop"])
    app.ends = "waiting_approval"
    app.check("21T09:00:30")
    app.ends = "completed"
    app.check("22T09:00:30")
    assert [n["body"] for n in notifications.claim()] == ["report 2"]
    ledger = get_state_store().coordination

    def approve(data):  # what Coordinator.decide leaves once the attempt is over
        next(w for w in data["works"].values() if w["status"] == "waiting_approval").update(status="ready")

    ledger._tx(approve)
    assert app.check("22T10:00") == ["22 10:00"]  # the waiting run goes on
    assert [n["body"] for n in notifications.claim()] == ["report 3"]
    routine = app.routine(identity)
    assert routine.run_count == 2 and _local(routine.next_run) == "23 09:00"  # the schedule didn't move
    assert app.check("22T10:01") == [] and app.routine(identity).run_count == 2


@pytest.mark.parametrize("kind", ["daily routine", "one-time task"])
def test_resuming_at_the_moment_the_scheduler_picks_it_up_is_not_a_failure(app, monkeypatch, kind):
    if kind == "daily routine":
        identity = app.daily(delivery_channels=["web", "desktop"])
    else:
        Clock.t = REAL(2026, 12, 20, 12).astimezone()
        identity = reminders.create(message="Game night", at=REAL(2026, 12, 21, 9).astimezone(), task="check the score").id
    app.ends = "waiting_approval"
    app.check("21T09:00:30")
    app.ends = "completed"
    ledger = get_state_store().coordination
    [work] = ledger.view("works")
    ledger._tx(lambda data: data["works"][work["id"]].update(status="ready"))
    turn, owners = automations.run_lean_query, []

    def beaten(agent, *, work_id, session_id, **kwargs):
        owners.append(ledger.claim(work_id, session_id=session_id))  # the owner's Resume got there first
        return turn(agent, work_id=work_id, session_id=session_id, **kwargs)

    monkeypatch.setattr(automations, "run_lean_query", beaten)
    assert app.check("21T10:00") == []
    assert app.routine(identity).last_result_status == "" and app.routine(identity).run_count == 0
    ledger.finish(owners[0], status="completed", result="the resumed report")
    assert app.check("21T10:01") == []
    routine = app.routine(identity)
    assert routine.last_result_status == "complete" and routine.run_count == 1
    assert [n["body"] for n in notifications.claim()] == ["the resumed report"]


def test_an_old_run_the_owner_cancels_does_not_mark_the_routine_failed(app):
    identity = app.daily()
    app.killed_at("21T09:00:30")
    app.check("21T09:05")
    app.check("22T09:00:30")
    ledger = get_state_store().coordination
    work = next(w for w in ledger.view("works") if w["status"] == "interrupted")
    ledger.transition(work["id"], "cancelled", revision=work["revision"])
    last_run = app.routine(identity).last_run
    assert app.check("22T10:00") == []
    assert app.routine(identity).last_result_status == "complete" and app.routine(identity).last_run == last_run


# ── everything paused ───────────────────────────────────────────────────────
def test_stop_everything_still_holds_a_routine_until_it_is_resumed(app, monkeypatch):
    identity = app.daily()
    paused = True
    monkeypatch.setattr(stop, "paused", lambda: paused)
    assert app.check("21T09:00:30") == [] and app.check("23T09:00:30") == []
    assert _local(app.routine(identity).next_run) == "21 09:00" and app.routine(identity).run_count == 0
    paused = False
    assert app.check("23T12:00") == ["23 12:00"] and app.check("23T12:01") == []
    assert app.routine(identity).run_count == 1 and _local(app.routine(identity).next_run) == "24 09:00"


def test_editing_a_held_routine_does_not_lose_its_run(app, monkeypatch):
    identity = app.daily()
    paused = True
    monkeypatch.setattr(stop, "paused", lambda: paused)
    assert app.check("21T09:00:30") == []
    app.manager.update_routine(identity, name="Papers", schedule="0 9 * * *", trigger_type="schedule")
    paused = False
    assert app.check("21T10:00") == ["21 10:00"]


def test_a_one_time_task_that_waits_is_kept_and_not_repeated(app):
    Clock.t = REAL(2026, 12, 20, 12).astimezone()
    routine = reminders.create(message="Game night", at=REAL(2026, 12, 21, 9).astimezone(), task="check the score")
    app.ends = "waiting_approval"
    assert app.check("21T09:00:30") == ["21 09:00"] and app.check("22T09:00:30") == []
    assert app.routine(routine.id).enabled and app.routine(routine.id).run_count == 0
