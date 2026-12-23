"""Reminders and routines keep their clock time when the clocks change, in the computer's own time zone."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from agent import delivery, reminders, routines

REAL = datetime
UTC = timezone.utc
# zone, the day before its clocks go forward, the day before they go back (none: they never change)
CHANGES = [
    ("America/New_York", "2027-03-13", "2026-10-31"),
    ("Europe/London", "2027-03-27", "2026-10-24"),
    ("Australia/Sydney", "2026-10-03", "2027-04-03"),  # southern hemisphere: forward in October
]


class Clock(REAL):
    t: REAL = REAL(2026, 9, 1, 12, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.t.astimezone(tz) if tz else cls.t.astimezone().replace(tzinfo=None)


@pytest.fixture
def zone(monkeypatch):
    def use(name: str):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    fresh = routines.RoutineManager(tmp_path / "routines")
    monkeypatch.setattr(routines, "_routine_manager", fresh)
    monkeypatch.setattr(routines, "datetime", Clock)
    monkeypatch.setattr(reminders, "datetime", Clock)
    monkeypatch.setattr(delivery, "drain", lambda: None)
    return fresh


def _at(local: str) -> None:
    Clock.t = REAL.fromisoformat(local).astimezone(UTC)


def _days(day: str, count: int) -> list[str]:
    first = REAL.fromisoformat(day)
    return [(first + timedelta(days=n)).strftime("%Y-%m-%d") for n in range(count)]


def _fired(manager, start: str, days: int, step: int = 5) -> list[str]:
    """Every run between midnight on ``start`` and ``days`` days later, as the clock on the wall shows it."""
    fired: list[str] = []
    manager.set_run_callback(lambda routine: fired.append(Clock.t.astimezone().strftime("%Y-%m-%d %H:%M")) or {"success": True})
    moment = REAL.fromisoformat(start).astimezone(UTC)
    end = (REAL.fromisoformat(start) + timedelta(days=days)).astimezone(UTC)
    while moment < end:
        Clock.t = moment
        manager._check_scheduled_routines()
        moment += timedelta(minutes=step)
    return fired


def _set(args: dict) -> str:
    result = next(t for t in reminders.tools("") if t.name == "set_reminder").func(args)
    assert result.ok, result.output
    return result.output


# ── routines and repeating reminders ────────────────────────────────────────
@pytest.mark.parametrize("day", ["forward", "back"])
@pytest.mark.parametrize("name, forward, back", CHANGES)
def test_a_daily_time_stays_put_and_fires_once_a_day(manager, zone, name, forward, back, day):
    zone(name)
    start = forward if day == "forward" else back
    _at(f"{start}T00:00")
    manager.create_routine(name="daily", schedule="0 9 * * *")
    assert _fired(manager, start, 4) == [f"{d} 09:00" for d in _days(start, 4)]


def test_a_zone_without_clock_changes_is_unaffected(manager, zone):
    zone("America/Phoenix")
    for start in ("2027-03-13", "2026-10-31"):
        for old in manager.list_routines():
            manager.delete_routine(old.id)
        _at(f"{start}T00:00")
        manager.create_routine(name="daily", schedule="0 9 * * *")
        assert _fired(manager, start, 3) == [f"{d} 09:00" for d in _days(start, 3)]


def test_a_daily_time_in_the_hour_that_does_not_exist_still_fires_that_day(manager, zone):
    zone("America/New_York")
    _at("2027-03-13T00:00")
    manager.create_routine(name="daily", schedule="30 2 * * *")
    assert _fired(manager, "2027-03-13", 3) == ["2027-03-13 02:30", "2027-03-14 03:00", "2027-03-15 02:30"]


def test_a_daily_time_in_the_hour_that_happens_twice_fires_once(manager, zone):
    zone("America/New_York")
    _at("2026-10-31T00:00")
    manager.create_routine(name="daily", schedule="30 1 * * *")
    assert _fired(manager, "2026-10-31", 3) == ["2026-10-31 01:30", "2026-11-01 01:30", "2026-11-02 01:30"]


@pytest.mark.parametrize("schedule", ["0 * * * *", "0 */1 * * *", "0 0-23 * * *", "@hourly"])
def test_an_hourly_routine_runs_every_hour_through_both_changes(manager, zone, schedule):
    zone("America/New_York")
    _at("2026-10-31T23:30")
    routine = manager.create_routine(name="hourly", schedule=schedule)
    assert len(_fired(manager, "2026-11-01", 1)) == 25  # that day has 25 hours
    _at("2027-03-13T23:30")
    routine.next_run = None  # its next time is worked out again from here
    manager.update_routine(routine.id, name="hourly")
    assert len(_fired(manager, "2027-03-14", 1)) == 23


# ── one-time reminders ──────────────────────────────────────────────────────
@pytest.mark.parametrize("name, now, when", [
    ("America/New_York", "2026-12-22T12:00", "2027-04-05T16:00"),
    ("America/New_York", "2026-07-01T12:00", "2026-12-24T16:00"),
    ("Europe/London", "2026-12-22T12:00", "2027-04-05T16:00"),
    ("Australia/Sydney", "2026-12-22T12:00", "2027-06-05T16:00"),
    ("America/Phoenix", "2026-12-22T12:00", "2027-04-05T16:00"),
])
def test_a_reminder_rings_at_the_time_echo_confirmed(manager, zone, name, now, when):
    zone(name)
    _at(now)
    assert "at 4:00 PM" in _set({"message": "Dentist", "when": when})
    [routine] = manager.list_routines()
    assert REAL.fromisoformat(routine.next_run) == REAL.fromisoformat(when).replace(tzinfo=ZoneInfo(name))
    assert "at 4:00 PM" in reminders.line(routine)


def test_a_time_alone_or_a_day_alone_counts_the_change(manager, zone):
    zone("America/New_York")
    _at("2027-03-13T18:00")
    assert reminders.parse_when("16:00") == REAL(2027, 3, 14, 16, tzinfo=ZoneInfo("America/New_York"))
    assert reminders.parse_when("2027-03-15") == REAL(2027, 3, 15, 9, tzinfo=ZoneInfo("America/New_York"))
    assert reminders.parse_when("2027-03-15T13:00:00Z") == REAL(2027, 3, 15, 13, tzinfo=UTC)


def test_minutes_from_now_are_real_minutes(manager, zone):
    zone("America/New_York")
    _at("2027-03-14T01:50")
    out = _set({"message": "tea", "in_minutes": 20})
    assert "at 3:10 AM (in 20 minutes)" in out
    assert REAL.fromisoformat(manager.list_routines()[0].next_run) - Clock.t == timedelta(minutes=20)


def test_a_reminder_in_the_hour_that_does_not_exist_says_when_it_will_ring(manager, zone):
    zone("America/New_York")
    _at("2027-03-10T12:00")
    assert "at 3:30 AM" in _set({"message": "x", "when": "2027-03-14T02:30"})
    # A repeating one keeps the time that was asked for.
    _set({"message": "y", "when": "2027-03-14T02:30", "repeat": "daily"})
    assert [r.schedule for r in manager.list_routines() if r.schedule] == ["30 2 * * *"]


def test_a_reminder_in_the_hour_that_happens_twice_takes_the_next_one(manager, zone):
    zone("America/New_York")
    _at("2026-10-30T12:00")
    assert reminders.parse_when("2026-11-01T01:30") == REAL(2026, 11, 1, 5, 30, tzinfo=UTC)
    Clock.t = REAL(2026, 11, 1, 5, 45, tzinfo=UTC)  # 1:45, the first time round
    assert reminders.parse_when("2026-11-01T01:30") == REAL(2026, 11, 1, 6, 30, tzinfo=UTC)
    assert reminders.parse_when("1:30") == REAL(2026, 11, 1, 6, 30, tzinfo=UTC)
    Clock.t = REAL(2026, 11, 1, 6, 45, tzinfo=UTC)  # 1:45, the second time round
    assert reminders.parse_when("1:30") == REAL(2026, 11, 2, 6, 30, tzinfo=UTC)


# ── what older versions saved ───────────────────────────────────────────────
def _restart(manager, routine):
    manager._cache.clear()
    manager._load_all()
    return manager.get_routine(routine.id)


def _saved(manager, routine, *, at: str, **fields):
    """Write a routine the way an older version left it at a local time, then start EchoSpeak again."""
    stamp = REAL.fromisoformat(at).astimezone(UTC).isoformat()
    for key, value in {"created_at": stamp, "updated_at": stamp, "exact_offsets": False, **fields}.items():
        setattr(routine, key, value)
    manager._save_routine(routine)
    return _restart(manager, routine)


def test_a_saved_reminder_is_moved_to_the_time_that_was_confirmed(manager, zone):
    zone("America/New_York")
    _at("2026-12-22T12:00")
    routine = reminders.create(message="Dentist", at=REAL.fromisoformat("2027-04-05T16:00-04:00"))
    old = "2027-04-05T16:00:00-05:00"  # December's offset: it would ring at 5 PM
    loaded = _saved(manager, routine, at="2026-12-22T12:00", run_at=old, next_run=old)
    assert loaded.next_run == loaded.run_at == "2027-04-05T16:00:00-04:00"
    assert _restart(manager, loaded).next_run == "2027-04-05T16:00:00-04:00"


def test_a_saved_reminder_set_in_another_time_zone_keeps_its_moment(manager, zone):
    zone("America/New_York")
    _at("2026-12-22T12:00")
    routine = reminders.create(message="Call", at=REAL.fromisoformat("2027-04-05T16:00-08:00"))
    old = "2027-04-05T16:00:00-08:00"  # set on the west coast
    assert _saved(manager, routine, at="2026-12-22T12:00").next_run == old
    zone("America/Los_Angeles")  # back on the west coast: it was looked at once, and that is settled
    assert _restart(manager, routine).next_run == old


def test_a_time_this_version_saved_survives_a_move_to_another_zone(manager, zone):
    zone("America/Chicago")
    _at("2026-12-22T12:00")
    _set({"message": "Call", "when": "2027-04-05T16:00"})
    [once] = manager.list_routines()
    monthly = manager.create_routine(name="rent", schedule="0 9 1 * *")
    was = once.next_run, monthly.next_run
    zone("America/New_York")
    assert (_restart(manager, once).next_run, _restart(manager, monthly).next_run) == was


@pytest.mark.parametrize("schedule", ["0 9 * * *", "0 9 14 * *"])
def test_updating_between_the_right_time_and_the_saved_one_still_runs_it_once(manager, zone, schedule):
    zone("America/New_York")
    _at("2027-03-13T12:00")
    routine = manager.create_routine(name="r", schedule=schedule)
    _at("2027-03-14T09:30")
    _saved(manager, routine, at="2027-03-13T12:00", next_run="2027-03-14T09:00:00-05:00")  # 10:00 that day
    assert _fired(manager, "2027-03-14T09:30", 1)[0] == "2027-03-14 09:30"
    assert manager.get_routine(routine.id).run_count == (2 if schedule == "0 9 * * *" else 1)  # the daily one next at 9:00


def test_a_saved_monthly_run_is_not_lost_after_a_move_east(manager, zone):
    zone("America/New_York")
    _at("2026-11-30T12:00")
    routine = manager.create_routine(name="rent", schedule="0 9 1 * *")
    zone("Europe/London")
    _at("2026-12-01T12:00")
    due = "2026-12-01T09:00:00-05:00"
    assert _saved(manager, routine, at="2026-11-30T17:00", next_run=due).next_run == due


def test_a_saved_routine_does_not_fire_twice_on_the_day_of_the_change(manager, zone):
    zone("America/New_York")
    _at("2026-10-31T12:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    _saved(manager, routine, at="2026-10-31T09:00", next_run="2026-11-01T09:00:00-04:00")  # 8:00 once the clocks go back
    assert _fired(manager, "2026-10-31T12:00", 2) == ["2026-11-01 09:00", "2026-11-02 09:00"]


def test_a_saved_run_that_was_missed_is_still_caught_up(manager, zone):
    zone("America/New_York")
    _at("2026-12-20T12:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    due = "2026-12-21T09:00:00-05:00"
    _at("2026-12-22T12:00")
    assert _saved(manager, routine, at="2026-12-20T12:00", next_run=due).next_run == due


def test_a_run_left_waiting_on_the_eve_of_the_change_is_followed_by_one_run(manager, zone):
    zone("America/New_York")
    _at("2026-10-31T06:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    manager.set_run_callback(lambda routine: {"deferred": True, "work_id": "w", "status": "waiting_approval"})
    _at("2026-10-31T09:00")
    manager._check_scheduled_routines()
    assert routine.open_runs and routine.next_run == "2026-11-01T09:00:00-05:00"
    routine.open_runs = {}
    assert _fired(manager, "2026-11-01", 1) == ["2026-11-01 09:00"]


def test_a_catch_up_after_the_change_uses_the_day_the_run_was_missed(manager, zone):
    zone("America/New_York")
    _at("2026-10-30T06:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    # Interrupted on the 30th; EchoSpeak starts again after the clocks went back.
    manager.set_run_callback(lambda routine: {"deferred": True, "work_id": "w", "status": "interrupted", "started_earlier": True})
    _at("2026-11-01T08:30")
    manager._check_scheduled_routines()
    assert routine.next_run == "2026-10-31T09:00:00-04:00"  # the last one missed, not 8:00 today


def test_the_last_time_a_schedule_came_round_matches_the_next_one(zone):
    for name in ("America/New_York", "Australia/Sydney", "Australia/Lord_Howe"):
        zone(name)
        for schedule in ("0 9 * * *", "30 1 * * *", "30 2 * * *", "0 * * * *", "0 9 1 * *"):
            at = REAL(2026, 9, 28, tzinfo=UTC)
            for _ in range(300):
                following = REAL.fromisoformat(routines.next_time(schedule, at))
                assert REAL.fromisoformat(routines.next_time(schedule, following + timedelta(minutes=1), back=True)) == following
                at = following
