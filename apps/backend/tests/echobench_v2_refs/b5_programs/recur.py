"""Expand a subset of iCalendar RRULE recurrence rules."""
import calendar
import re
import sys
from datetime import date, datetime, timedelta

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
FORMAT = "%Y-%m-%dT%H:%M"
ALLOWED = {"DAILY": set(), "WEEKLY": {"BYDAY"}, "MONTHLY": {"BYDAY", "BYMONTHDAY"}, "YEARLY": {"BYMONTH"}}


def _ints(text, lo, hi, allow_negative=False):
    out = []
    for part in text.split(","):
        if not re.fullmatch(r"-?[0-9]+", part):
            raise ValueError(f"bad number {part!r}")
        n = int(part)
        if not (lo <= abs(n) <= hi) or (n < 0 and not allow_negative):
            raise ValueError(f"{n} is out of range")
        out.append(n)
    return out


def parse(rule):
    parts = {}
    for item in rule.split(";"):
        name, sep, value = item.partition("=")
        if not sep or not value or name in parts:
            raise ValueError(f"bad part {item!r}")
        parts[name] = value
    freq = parts.pop("FREQ", None)
    if freq not in ALLOWED:
        raise ValueError(f"bad FREQ {freq!r}")
    spec = {"freq": freq, "interval": 1, "count": None, "until": None, "byday": None, "bymonthday": None,
            "bymonth": None}
    for name, value in parts.items():
        if name == "INTERVAL":
            spec["interval"] = _ints(value, 1, 10 ** 6)[0]
        elif name == "COUNT":
            spec["count"] = _ints(value, 1, 10 ** 6)[0]
        elif name == "UNTIL":
            spec["until"] = datetime.strptime(value, FORMAT)
        elif name in ALLOWED[freq]:
            if name == "BYDAY":
                days = []
                for code in value.split(","):
                    m = re.fullmatch(r"(-?[1-5])?(MO|TU|WE|TH|FR|SA|SU)", code)
                    if not m or (m.group(1) and freq == "WEEKLY"):
                        raise ValueError(f"bad BYDAY {code!r}")
                    days.append((int(m.group(1)) if m.group(1) else None, DAYS.index(m.group(2))))
                spec["byday"] = days
            elif name == "BYMONTHDAY":
                spec["bymonthday"] = _ints(value, 1, 31, allow_negative=True)
            else:
                spec["bymonth"] = _ints(value, 1, 12)
        else:
            raise ValueError(f"unknown or misplaced part {name!r}")
    if spec["count"] is not None and spec["until"] is not None:
        raise ValueError("COUNT and UNTIL can't both be given")
    return spec


def _month_days(year, month, spec, start):
    last = calendar.monthrange(year, month)[1]
    days = set(range(1, last + 1))
    if spec["bymonthday"]:
        days &= {d if d > 0 else last + 1 + d for d in spec["bymonthday"]}
    if spec["byday"]:
        chosen = set()
        for nth, weekday in spec["byday"]:
            matches = [d for d in range(1, last + 1) if date(year, month, d).weekday() == weekday]
            if nth is None:
                chosen.update(matches)
            elif 1 <= abs(nth) <= len(matches):
                chosen.add(matches[nth - 1] if nth > 0 else matches[nth])
        days &= chosen
    if not spec["bymonthday"] and not spec["byday"]:
        days &= {start.day}
    return [date(year, month, d) for d in sorted(days)]


def _period(spec, start, k):
    step = k * spec["interval"]
    freq = spec["freq"]
    if freq == "DAILY":
        return [start.date() + timedelta(days=step)]
    if freq == "WEEKLY":
        monday = start.date() - timedelta(days=start.weekday()) + timedelta(weeks=step)
        weekdays = sorted({wd for _, wd in spec["byday"]}) if spec["byday"] else [start.weekday()]
        return [monday + timedelta(days=wd) for wd in weekdays]
    if freq == "MONTHLY":
        index = start.month - 1 + step
        return _month_days(start.year + index // 12, index % 12 + 1, spec, start)
    year = start.year + step
    out = []
    for month in sorted(spec["bymonth"] or [start.month]):
        if start.day <= calendar.monthrange(year, month)[1]:
            out.append(date(year, month, start.day))
    return out


def expand(rule, start):
    spec = parse(rule)
    limit = spec["count"] or (None if spec["until"] else 10)
    out, k = [], 0
    while k < 20000:
        for day in _period(spec, start, k):
            when = datetime.combine(day, start.time())
            if when < start:
                continue
            if spec["until"] is not None and when > spec["until"]:
                return out
            out.append(when)
            if limit is not None and len(out) == limit:
                return out
        k += 1
    return out


def main(argv):
    try:
        if len(argv) != 2:
            raise ValueError("usage: recur.py RULE START")
        runs = expand(argv[0], datetime.strptime(argv[1], FORMAT))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for when in runs:
        print(when.strftime(FORMAT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
