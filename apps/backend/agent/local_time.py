"""This computer's time zone with its clock changes, for times that are not today.

``datetime.now().astimezone()`` carries only today's UTC offset. A time on the other side of a clock change
needs that day's offset, or it is an hour off.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional


class LocalZone(tzinfo):
    """The system's zone. Its rules come from the operating system, because the standard library can't name it."""

    def utcoffset(self, at: Optional[datetime]) -> Optional[timedelta]:
        if at is None:
            return None
        wall = at.replace(tzinfo=None)
        return wall - wall.astimezone(timezone.utc).replace(tzinfo=None)

    def dst(self, at: Optional[datetime]) -> Optional[timedelta]:
        return None

    def tzname(self, at: Optional[datetime]) -> Optional[str]:
        return at.replace(tzinfo=None).astimezone().tzname() if at else None

    def fromutc(self, at: datetime) -> datetime:
        local = at.replace(tzinfo=timezone.utc).astimezone()
        wall = local.replace(tzinfo=self, fold=0)
        # An hour that happens twice: fold=1 is the second time round.
        return wall if wall.utcoffset() == local.utcoffset() else wall.replace(fold=1)


LOCAL = LocalZone()


def exact(at: datetime, zone: Optional[tzinfo]) -> datetime:
    """``at`` as a clock in ``zone`` shows it, fixed to that moment's UTC offset."""
    local = at.astimezone(timezone.utc).astimezone(zone)
    return local.replace(tzinfo=timezone(local.utcoffset()), fold=0)


def moment(wall: datetime, now: datetime) -> datetime:
    """The moment a clock in ``now``'s zone shows ``wall``, with that day's UTC offset.

    Where the clocks go back, a time that comes twice means the first one still ahead. Where they go forward,
    a time that is skipped moves on by the skipped hour (2:30 rings at 3:30)."""
    first, second = (at.replace(tzinfo=timezone(at.utcoffset()), fold=0)
                     for at in (wall.replace(tzinfo=now.tzinfo, fold=fold) for fold in (0, 1)))
    return second if first <= now < second else first
