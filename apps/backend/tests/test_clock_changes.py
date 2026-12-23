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


def test_an_hourly_routine_runs_every_hour_through_both_changes(manager, zone):
    zone("America/New_York")
    _at("2026-10-31T23:30")
    routine = manager.create_routine(name="hourly", schedule="0 * * * *")
    assert len(_fired(manager, "2026-11-01", 1)) == 25  # that day has 25 hours
    _at("2027-03-13T23:30")
    manager.update_routine(routine.id, schedule="0 * * * *")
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
def _saved(manager, routine, **fields):
    """Write a routine the way an older version left it, then start EchoSpeak again."""
    for key, value in fields.items():
        setattr(routine, key, value)
    manager._save_routine(routine)
    manager._cache.clear()
    manager._load_all()
    return manager.get_routine(routine.id)


def test_a_saved_reminder_is_moved_to_the_time_that_was_confirmed(manager, zone):
    zone("America/New_York")
    _at("2026-12-22T12:00")
    routine = reminders.create(message="Dentist", at=REAL.fromisoformat("2027-04-05T16:00-04:00"))
    old = "2027-04-05T16:00:00-05:00"  # December's offset: it would ring at 5 PM
    loaded = _saved(manager, routine, run_at=old, next_run=old, created_at="2026-12-22T17:00:00+00:00")
    assert loaded.next_run == loaded.run_at == "2027-04-05T16:00:00-04:00"
    assert _saved(manager, loaded).next_run == "2027-04-05T16:00:00-04:00"  # and only once


def test_a_saved_reminder_set_in_another_time_zone_keeps_its_moment(manager, zone):
    zone("America/New_York")
    _at("2026-12-22T12:00")
    routine = reminders.create(message="Call", at=REAL.fromisoformat("2027-04-05T16:00-08:00"))
    old = "2027-04-05T16:00:00-08:00"  # set on the west coast
    assert _saved(manager, routine, created_at="2026-12-22T17:00:00+00:00").next_run == old


def test_a_saved_routine_does_not_fire_twice_on_the_day_of_the_change(manager, zone):
    zone("America/New_York")
    _at("2026-10-31T12:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    _saved(manager, routine, next_run="2026-11-01T09:00:00-04:00")  # 8:00 once the clocks go back
    assert _fired(manager, "2026-10-31T12:00", 2) == ["2026-11-01 09:00", "2026-11-02 09:00"]


def test_a_saved_run_that_was_missed_is_still_caught_up(manager, zone):
    zone("America/New_York")
    _at("2026-12-20T12:00")
    routine = manager.create_routine(name="daily", schedule="0 9 * * *")
    due = "2026-12-21T09:00:00-05:00"
    _at("2026-12-22T12:00")
    assert _saved(manager, routine, next_run=due).next_run == due
