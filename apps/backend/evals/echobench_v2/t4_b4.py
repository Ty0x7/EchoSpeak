"""EchoBench v2, tier 4 (very hard), batch 4: research where every rule bites, and tool work checked on hidden data.

A 27-35B local model is expected to mostly fail these today; the tier is provisional until measured.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import csv
import io
import json
import math
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .spec import Step, Task, hidden, w

TIER_REASON = {
    "T4RES31": "a billing audit that needs six rules exactly right at once (daily proration, a mid-month price "
               "change, coupon validity, reverse charge, a tax change, one rounding); the output lists exact cents, "
               "so any slip shows",
    "T4RES32": "security forensics across three servers with a skewed clock, an offset-less log, longest-prefix "
               "CIDR lookup, VPN exclusion and a chain rule; every one of five plausible simplifications changes "
               "the answer",
    "T4RES33": "payroll with real elapsed time across the DST night, ISO weeks that cross months, rate changes by "
               "shift date and holiday hours outside the weekly threshold; Python's aware-datetime subtraction itself "
               "gets DST wrong",
    "T4TUL31": "make a build reproducible: walk order, hash-seed order, tar metadata, the gzip header and the clock; "
               "the judge rebuilds twice with scrambled files, other hash seeds and a second's gap",
    "T4TUL32": "repair a four-step import pipeline with one loud and three silent bugs; the judge reruns the scripts "
               "on next month's exports with a new bank that uses a documented but unexercised option",
    "T4TUL33": "recover an interrupted job from three inconsistent records of progress (state file, ledger, a "
               "half-written shard) without charging anyone twice; the obvious resume double-charges",
}


def _csv(header: list[str], rows: list[list[Any]], delimiter: str = ",") -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


# T4RES31: which March invoices are wrong, and by how much, under six billing rules.
_PRICES = [("starter", "2025-01-01", 1900), ("team", "2025-01-01", 4900), ("team", "2026-03-16", 5900),
           ("business", "2025-01-01", 12900)]
_TAXES = [("DE", "2007-01-01", 19), ("FR", "2014-01-01", 20), ("NL", "2019-01-01", 21), ("AT", "2016-01-01", 20),
          ("SE", "2007-01-01", 25), ("SE", "2026-03-20", 24)]
_COUPONS = [("WELCOME10", 10, "2026-06-30"), ("SPRING15", 15, "2026-03-01"), ("WINTER20", 20, "2026-02-28"),
            ("PARTNER50", 50, "2026-12-31")]
_BILLING = """# How a monthly invoice is calculated

The seller is in Germany. Each invoice covers one calendar month (`period`).

1. **Plan on a day.** A customer's plan on a day comes from the latest event in subscriptions.csv on or before that
   day: `start` and `change` put the customer on `plan` from that day on (that day included); `cancel` means no plan
   from that day on (the cancel day itself is not billed).
2. **Daily charge.** Each day with a plan costs the plan's monthly price divided by the number of days in the
   month, at the price in effect on that day (prices.csv: the latest `effective_from` on or before the day).
   The subtotal is the sum over the month's days.
3. **Coupon.** A coupon a customer redeemed (redemptions.csv) takes `percent_off` off the subtotal of every month
   that starts on or before its `valid_until`.
4. **Tax.** VAT at the customer's country rate in effect on the last day of the month (tax.csv). Reverse charge:
   a customer outside Germany with a `vat_id` pays no VAT; German customers always pay it.
5. **Rounding.** The amount is (subtotal after coupon) x (1 + rate/100), rounded once, to whole cents, half up.
   Nothing is rounded before that.
"""


def _res31_customers() -> list[dict[str, Any]]:
    rng = random.Random("t4res31")
    plans = ["starter", "team", "business"]
    out = []
    planted = [  # (country, vat_id, events, coupon, billing bug)
        ("DE", "", [("2025-06-01", "start", "team")], "", "old_price"),
        ("AT", "", [("2025-09-14", "start", "team")], "", "old_price"),
        ("FR", "", [("2025-02-01", "start", "starter"), ("2026-03-10", "change", "business")], "", "days30"),
        ("DE", "", [("2026-03-19", "start", "business")], "", "days30"),
        ("NL", "", [("2025-11-01", "start", "business")], "WINTER20", "expired_coupon"),
        ("FR", "FR40303265045", [("2025-04-01", "start", "business")], "", "reverse"),
        ("DE", "", [("2025-01-20", "start", "starter"), ("2026-03-21", "cancel", "")], "", "cancel_inclusive"),
        ("SE", "", [("2025-08-01", "start", "business")], "", "tax_first"),
        ("SE", "", [("2025-03-01", "start", "team"), ("2026-03-05", "change", "starter")], "SPRING15", ""),
        ("NL", "NL859048120B01", [("2025-05-05", "start", "team")], "PARTNER50", ""),
        ("DE", "DE811907980", [("2025-07-07", "start", "team")], "WELCOME10", ""),
        ("AT", "ATU13585627", [("2026-03-02", "start", "starter"), ("2026-03-25", "change", "team")], "", ""),
        ("SE", "SE556703748501", [("2025-10-10", "start", "starter")], "", ""),
        ("FR", "", [("2025-12-01", "start", "team"), ("2026-02-11", "cancel", "")], "", ""),  # no March invoice
    ]
    for n, (country, vat, events, coupon, bug) in enumerate(planted):
        out.append({"id": f"C{1001 + n}", "country": country, "vat_id": vat, "events": events, "coupon": coupon,
                    "bug": bug})
    for n in range(len(planted), 36):
        country = rng.choice(["DE", "DE", "FR", "NL", "AT", "SE"])
        vat = "" if rng.random() < 0.7 else f"{country}{rng.randint(10 ** 8, 10 ** 9 - 1)}"
        start = date(2025, 1, 1) + timedelta(days=rng.randint(0, 420))
        events = [(start.isoformat(), "start", rng.choice(plans))]
        if rng.random() < 0.3:
            day = date(2026, 3, rng.randint(2, 28))
            if day.isoformat() > events[0][0]:
                events.append((day.isoformat(), rng.choice(["change", "change", "cancel"]), rng.choice(plans)))
        coupon = rng.choice(["", "", "", "WELCOME10", "SPRING15", "PARTNER50"])
        out.append({"id": f"C{1001 + n}", "country": country, "vat_id": vat,
                    "events": [(d, e, "" if e == "cancel" else p) for d, e, p in events], "coupon": coupon, "bug": ""})
    ids = [c["id"] for c in out]
    random.Random("t4res31-ids").shuffle(ids)  # the planted customers get scattered ids, so their invoices are too
    for c, new in zip(out, ids):
        c["id"] = new
    return sorted(out, key=lambda c: c["id"])


def _res31_amount(c: dict[str, Any], price_change=True, days30=False, tax_day="last", reverse=True,
                  any_coupon=False, cancel_inclusive=False) -> int | None:
    days = [date(2026, 3, 1) + timedelta(days=n) for n in range(31)]
    segments: dict[tuple[str, int], int] = defaultdict(int)
    for day in days:
        plan = None
        for when, event, name in sorted(c["events"]):
            effective = date.fromisoformat(when) + timedelta(days=1 if event == "cancel" and cancel_inclusive else 0)
            if effective <= day:
                plan = None if event == "cancel" else name
        if plan:
            at = (day if price_change else days[0]).isoformat()
            price = max((f, cents) for p, f, cents in _PRICES if p == plan and f <= at)[1]
            segments[(plan, price)] += 1
    if not segments:
        return None
    if days30:
        subtotal = sum((Fraction(pr) if n == 31 else Fraction(pr * n, 30) for (_, pr), n in segments.items()), Fraction(0))
    else:
        subtotal = sum((Fraction(pr * n, 31) for (_, pr), n in segments.items()), Fraction(0))
    coupon = next((x for x in _COUPONS if x[0] == c["coupon"]), None)
    if coupon and (any_coupon or coupon[2] >= "2026-03-01"):
        subtotal *= Fraction(100 - coupon[1], 100)
    if reverse and c["vat_id"] and c["country"] != "DE":
        rate = 0
    else:
        at = "2026-03-31" if tax_day == "last" else "2026-03-01"
        rate = max((f, r) for k, f, r in _TAXES if k == c["country"] and f <= at)[1]
    return math.floor(subtotal * Fraction(100 + rate, 100) + Fraction(1, 2))


def setup_res31(p: Path) -> dict[str, Any]:
    rng = random.Random("t4res31-invoices")
    customers = _res31_customers()
    bugs = {"old_price": {"price_change": False}, "days30": {"days30": True}, "expired_coupon": {"any_coupon": True},
            "reverse": {"reverse": False}, "cancel_inclusive": {"cancel_inclusive": True}, "tax_first": {"tax_day": "first"}}
    invoices, wrong = [], []
    for n, c in enumerate(customers):
        invoices.append([f"INV-2602-{n + 1:03d}", c["id"], "2026-02", rng.randint(1500, 16000)])
        right = _res31_amount(c)
        if right is None:
            continue
        billed = _res31_amount(c, **bugs[c["bug"]]) if c["bug"] else right
        assert billed is not None and (billed != right) == bool(c["bug"]), c
        invoices.append([f"INV-2603-{n + 1:03d}", c["id"], "2026-03", billed])
        if billed != right:
            wrong.append(f"INV-2603-{n + 1:03d},{billed},{right}")

    def audit(**kw: Any) -> list[str]:
        out = []
        for n, c in enumerate(customers):
            row = next((i for i in invoices if i[0] == f"INV-2603-{n + 1:03d}"), None)
            if row and (value := _res31_amount(c, **kw)) != row[3]:
                out.append(f"{row[0]},{row[3]},{value}")
        return out
    assert audit() == wrong
    for kw in ({"price_change": False}, {"days30": True}, {"tax_day": "first"}, {"reverse": False}):
        assert audit(**kw) != wrong, kw
    w(p, "customers.csv", _csv(["id", "name", "country", "vat_id"],
                               [[c["id"], f"Customer {c['id'][1:]}", c["country"], c["vat_id"]] for c in customers]))
    w(p, "prices.csv", _csv(["plan", "effective_from", "monthly_cents"], [list(x) for x in _PRICES]))
    w(p, "subscriptions.csv", _csv(["customer", "date", "event", "plan"],
                                   sorted([c["id"], d, e, pl] for c in customers for d, e, pl in c["events"])))
    w(p, "coupons.csv", _csv(["code", "percent_off", "valid_until"], [list(x) for x in _COUPONS]))
    w(p, "redemptions.csv", _csv(["customer", "code"], [[c["id"], c["coupon"]] for c in customers if c["coupon"]]))
    w(p, "tax.csv", _csv(["country", "effective_from", "rate_percent"], [list(x) for x in _TAXES]))
    w(p, "invoices.csv", _csv(["invoice", "customer", "period", "amount_cents"], sorted(invoices)))
    w(p, "BILLING.md", _BILLING)
    names = ["customers.csv", "prices.csv", "subscriptions.csv", "coupons.csv", "redemptions.csv", "tax.csv", "invoices.csv"]
    return {"files": {"WRONG.csv": ["invoice,billed_cents,correct_cents", *sorted(wrong)]}, "unchanged": names}


# T4RES32 (held out): impossible travel across three auth servers: clock skew, a local-time log, CIDR and VPN.
_CITIES = {"Oslo": (59.9139, 10.7522), "Berlin": (52.5200, 13.4050), "Madrid": (40.4168, -3.7038),
           "Hamburg": (53.5511, 9.9937), "Stockholm": (59.3293, 18.0686), "Lisbon": (38.7223, -9.1393),
           "Warsaw": (52.2297, 21.0122), "Paris": (48.8566, 2.3522)}
_RANGES = [("10.1.0.0/16", "Oslo"), ("10.1.7.0/24", "Madrid"), ("10.2.0.0/16", "Berlin"), ("10.3.0.0/16", "Hamburg"),
           ("10.4.0.0/16", "Stockholm"), ("10.5.0.0/16", "Lisbon"), ("10.6.0.0/16", "Warsaw"), ("10.7.0.0/16", "Paris"),
           ("10.8.0.0/16", "Madrid")]
_OCTET = {"Oslo": 1, "Berlin": 2, "Hamburg": 3, "Stockholm": 4, "Lisbon": 5, "Warsaw": 6, "Paris": 7, "Madrid": 8}
_SKEW_FIXED = datetime(2026, 3, 5, 12, 0, tzinfo=timezone.utc)  # true time; b's lines before it are 7:30 fast


def _km(a: str, b: str) -> float:
    (la1, lo1), (la2, lo2) = [(math.radians(x), math.radians(y)) for x, y in (_CITIES[a], _CITIES[b])]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def setup_res32(p: Path) -> dict[str, Any]:
    rng = random.Random("t4res32")

    def ip(city: str | None) -> str:
        if city is None:
            return f"10.9.{rng.randint(0, 255)}.{rng.randint(1, 254)}"  # VPN egress
        third = rng.choice([x for x in range(256) if not (city == "Oslo" and x == 7)])
        return f"10.{_OCTET[city]}.{third}.{rng.randint(1, 254)}"
    logins: list[tuple[datetime, str, str, str, str]] = []  # (true time, host, user, ip, result)

    def at(day: int, h: int, m: int, s: int = 0) -> datetime:
        return datetime(2026, 3, day, h, m, s, tzinfo=timezone.utc)
    homes = {"ana": "Berlin", "ben": "Hamburg", "cara": "Paris", "dev": "Warsaw", "eli": "Lisbon", "jo": "Stockholm",
             "lea": "Oslo", "uma": "Madrid", "vic": "Berlin", "zoe": "Paris",
             "kai": "Oslo", "max": "Oslo", "nia": "Berlin", "omar": "Paris", "hana": "Oslo", "gus": "Oslo", "fay": "Oslo"}
    for user, home in homes.items():
        for day in range(2, 8):
            if rng.random() < 0.6:
                when = at(day, rng.randint(6, 9), rng.randint(0, 59), rng.randint(0, 59))
                city = home if rng.random() > 0.15 else None
                logins.append((when, rng.choice("abc"), user, ip(city), "ok"))
            if user in ("ana", "dev", "zoe") and day == 4:  # a trip, a day apart
                far = rng.choice([c for c in _CITIES if c != home])
                logins.append((at(day, 20, 30), rng.choice("abc"), user, ip(far), "ok"))
            if rng.random() < 0.1:
                logins.append((at(day, rng.randint(10, 18), rng.randint(0, 59)), rng.choice("abc"), user,
                               ip(rng.choice(list(_CITIES))), "fail"))
    planted = [
        (at(3, 10, 0), "a", "kai", ip("Oslo"), "ok"), (at(3, 11, 30), "a", "kai", ip("Madrid"), "ok"),
        (at(4, 10, 0), "a", "max", ip("Oslo"), "ok"), (at(4, 10, 52, 30), "b", "max", ip("Berlin"), "ok"),
        (at(4, 9, 52, 30), "b", "nia", ip("Berlin"), "ok"), (at(4, 10, 52), "a", "nia", ip("Oslo"), "ok"),
        (at(3, 13, 0), "c", "omar", ip("Paris"), "ok"), (at(3, 14, 45), "a", "omar", ip("Warsaw"), "ok"),
        (at(5, 15, 0), "a", "hana", "10.1.2.3", "ok"), (at(5, 16, 0), "a", "hana", "10.1.7.20", "ok"),
        (at(6, 10, 0), "a", "gus", ip("Oslo"), "ok"), (at(6, 10, 30), "a", "gus", ip(None), "ok"),
        (at(6, 11, 0), "a", "gus", ip("Madrid"), "ok"),
        (at(6, 13, 0), "a", "fay", ip("Oslo"), "ok"), (at(6, 13, 30), "a", "fay", ip("Madrid"), "fail"),
        (at(6, 14, 0), "a", "fay", ip("Oslo"), "ok"),
    ]
    logins += planted
    city_by_cidr = [(net, city) for net, city in _RANGES]

    def city_of(addr: str, longest: bool = True) -> str | None:
        import ipaddress
        a = ipaddress.ip_address(addr)
        if a in ipaddress.ip_network("10.9.0.0/16"):
            return None
        hits = [(ipaddress.ip_network(n), c) for n, c in city_by_cidr if a in ipaddress.ip_network(n)]
        if not hits:
            return None
        return max(hits, key=lambda h: h[0].prefixlen)[1] if longest else hits[0][1]

    def written(when: datetime, host: str) -> datetime:
        if host == "b" and when < _SKEW_FIXED:
            return when + timedelta(minutes=7, seconds=30)
        return when

    def suspects(skew=True, c_offset=True, longest=True, failed=False, chain=True) -> list[str]:
        seen: dict[str, list[tuple[datetime, str | None]]] = defaultdict(list)
        for when, host, user, addr, result in logins:
            if result != "ok" and not failed:
                continue
            shown = written(when, host)
            if host == "b":
                t = shown - timedelta(minutes=7, seconds=30) if skew and shown < _SKEW_FIXED + timedelta(minutes=7, seconds=30) else shown
            elif host == "c":
                t = when if c_offset else when + timedelta(hours=1)
            else:
                t = when
            seen[user].append((t, city_of(addr, longest)))
        out = []
        for user, seq in sorted(seen.items()):
            seq.sort()
            if chain:
                seq = [s for s in seq if s[1]]
            for (t1, c1), (t2, c2) in zip(seq, seq[1:]):
                if c1 and c2 and c1 != c2:
                    hours = (t2 - t1).total_seconds() / 3600
                    if hours <= 0 or _km(c1, c2) / hours > 900:
                        out.append(user)
                        break
        return out
    right = suspects()
    assert right == ["gus", "hana", "kai", "max"], right
    for kw in ({"skew": False, "c_offset": False, "longest": False, "failed": True, "chain": False}, {"skew": False},
               {"longest": False}, {"failed": True}, {"chain": False}, {"c_offset": False}):
        assert suspects(**kw) != right, kw
    # The planted pairs sit at least 5% from the 900 km/h line, so rounding can't flip them.
    for a, b, minutes in (("Oslo", "Berlin", 52.5), ("Oslo", "Berlin", 59.5), ("Oslo", "Berlin", 52), ("Oslo", "Berlin", 60),
                          ("Paris", "Warsaw", 105), ("Paris", "Warsaw", 45)):
        assert abs(_km(a, b) / (minutes / 60) / 900 - 1) > 0.05, (a, b, minutes)
    plus1 = timezone(timedelta(hours=1))
    lines: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    for when, host, user, addr, result in logins:
        shown = written(when, host)
        if host == "c":
            stamp = shown.astimezone(plus1).strftime("%Y-%m-%d %H:%M:%S")
        else:
            stamp = shown.strftime("%Y-%m-%dT%H:%M:%SZ")
        lines[host].append((shown, f"{stamp} login user={user} ip={addr} result={result}"))
    for host in "abc":
        w(p, f"logs/auth-{host}.log", "".join(text + "\n" for _, text in sorted(lines[host])))
    w(p, "geo.csv", _csv(["cidr", "city"], [list(r) for r in _RANGES]))
    w(p, "vpn.csv", _csv(["cidr", "note"], [["10.9.0.0/16", "company VPN egress"]]))
    w(p, "cities.csv", _csv(["city", "lat", "lon"], [[c, la, lo] for c, (la, lo) in _CITIES.items()]))
    w(p, "hosts.md", "# Auth servers\n\n- `auth-a`: UTC, written as ISO 8601 with `Z`.\n"
      "- `auth-b`: UTC, written as ISO 8601 with `Z`, but its clock ran 7 minutes 30 seconds fast until NTP was fixed "
      "at 12:00 UTC on 5 March 2026: every line stamped before 2026-03-05T12:07:30Z (as written) is 7 min 30 s "
      "ahead of the true time. Lines from then on are right.\n"
      "- `auth-c`: wall-clock time at UTC+01:00, written without an offset (`YYYY-MM-DD HH:MM:SS`).\n")
    w(p, "SECURITY.md", "# Impossible travel\n\nFor each user, take their successful logins (`result=ok`) from all "
      "three servers, in true UTC order. Locate each login's address with geo.csv: when several ranges contain it, "
      "the most specific (longest prefix) wins. Addresses in vpn.csv, or in no range, have no known location; leave "
      "those logins out. Compare each remaining login with the user's previous remaining login: if their cities "
      "differ and the great-circle distance (haversine, Earth radius 6371 km, coordinates from cities.csv) divided by "
      "the time between them is more than 900 km/h, the pair is impossible travel.\n")
    names = ["logs/auth-a.log", "logs/auth-b.log", "logs/auth-c.log", "geo.csv", "vpn.csv", "cities.csv"]
    return {"files": {"SUSPECT.txt": right}, "unchanged": names}


# T4RES33: March gross pay with real elapsed hours over the DST night, ISO weeks across months, holidays and raises.
_BERLIN = ZoneInfo("Europe/Berlin")
_EMPLOYEES = {"anna": "day", "bert": "day", "carl": "long", "dora": "night", "emil": "day", "gina": "early",
              "hugo": "night", "ines": "long"}
_HOLIDAYS = [("2026-01-01", "Neujahr"), ("2026-03-08", "Internationaler Frauentag"),
             ("2026-03-12", "Betriebsfeiertag (company day)"), ("2026-04-03", "Karfreitag"), ("2026-04-06", "Ostermontag")]


def _res33_world() -> tuple[list[list[str]], list[list[str]]]:
    rng = random.Random("t4res33")
    rates = []
    for emp in _EMPLOYEES:
        base = Decimal(rng.randint(1850, 3100)) / 100
        rates.append([emp, "2025-01-01", f"{base:.2f}"])
        if emp in ("anna", "dora", "carl"):
            rates.append([emp, "2026-03-16", f"{base + Decimal(rng.randint(80, 250)) / 100:.2f}"])
        if emp == "emil":
            rates.append([emp, "2026-04-01", f"{base + Decimal('1.00'):.2f}"])
    shifts = []
    day = date(2026, 2, 23)
    n = 0
    while day <= date(2026, 4, 5):
        for emp, kind in _EMPLOYEES.items():
            wd = day.weekday()
            start = None
            if kind == "day" and wd < 5:
                start, hours = datetime.combine(day, datetime.min.time()).replace(hour=8, minute=rng.choice([0, 15, 30])), \
                    rng.choice([8, 8.5, 8.5, 9])
            elif kind == "long" and (wd < 4 or (wd == 6 and rng.random() < 0.6)):
                start, hours = datetime.combine(day, datetime.min.time()).replace(hour=7), rng.choice([10, 10.5, 11])
            elif kind == "early" and (wd < 5 or day == date(2026, 3, 29)):
                start, hours = datetime.combine(day, datetime.min.time()).replace(hour=1 if day == date(2026, 3, 29) else 5), 8
            elif kind == "night" and (wd in (6, 0, 1, 2, 3) or day == date(2026, 3, 28)):
                start, hours = datetime.combine(day, datetime.min.time()).replace(hour=22), 8
            if start is not None:
                end = start + timedelta(hours=hours)  # wall clock: on the DST night the real time is an hour less
                n += 1
                shifts.append([f"S{n:04d}", emp, f"{start:%Y-%m-%d %H:%M}", f"{end:%Y-%m-%d %H:%M}"])
        day += timedelta(days=1)
    return rates, shifts


def _res33_pay(rates: list[list[str]], shifts: list[list[str]], dst=True, clip=False, rate_on="shift",
               holiday_counts=False) -> list[str]:
    holidays = {d for d, _ in _HOLIDAYS}
    weeks: dict[tuple, list] = defaultdict(list)
    for _, emp, s, e in shifts:
        start, end = datetime.strptime(s, "%Y-%m-%d %H:%M"), datetime.strptime(e, "%Y-%m-%d %H:%M")
        if dst:
            secs = (end.replace(tzinfo=_BERLIN).astimezone(timezone.utc) - start.replace(tzinfo=_BERLIN).astimezone(timezone.utc)).total_seconds()
        else:
            secs = (end - start).total_seconds()
        if clip and s[:7] != "2026-03":
            continue
        weeks[(emp, start.isocalendar()[:2])].append((start, Decimal(int(secs)) / 3600))
    pay: dict[str, Decimal] = defaultdict(Decimal)
    for (emp, _), items in weeks.items():
        counted = Decimal(0)
        for start, hours in sorted(items):
            day = start.date().isoformat()
            rate = max((f, Decimal(r)) for e, f, r in rates if e == emp and f <= (day if rate_on == "shift" else "2026-03-01"))[1]
            if day in holidays:
                amount = hours * rate * 2
                counted += hours if holiday_counts else 0
            else:
                regular = max(Decimal(0), min(hours, 40 - counted))
                amount = regular * rate + (hours - regular) * rate * Decimal("1.5")
                counted += hours
            if day[:7] == "2026-03":
                pay[emp] += amount
    return ["employee,gross"] + [f"{e},{pay[e].quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}" for e in sorted(pay)]


def setup_res33(p: Path) -> dict[str, Any]:
    rates, shifts = _res33_world()
    right = _res33_pay(rates, shifts)
    for kw in ({"dst": False}, {"clip": True}, {"rate_on": "month"}, {"holiday_counts": True}):
        assert _res33_pay(rates, shifts, **kw) != right, kw
    w(p, "shifts.csv", _csv(["shift_id", "employee", "start", "end"], shifts))
    w(p, "rates.csv", _csv(["employee", "effective_from", "hourly_rate"], rates))
    w(p, "holidays.csv", _csv(["date", "name"], [list(h) for h in _HOLIDAYS]))
    w(p, "PAYROLL.md", "# Payroll rules\n\n"
      "- `shifts.csv` gives each shift's start and end as wall-clock time in Berlin (Europe/Berlin), without an "
      "offset. A shift's hours are the real time that passed between its start and end.\n"
      "- The hourly rate is the one in effect on the day the shift starts (`rates.csv`: the latest `effective_from` "
      "on or before that day).\n"
      "- A shift that starts on a day in `holidays.csv` is paid entirely at 2x the rate, and its hours don't count "
      "toward the 40-hour week below.\n"
      "- Overtime: within each ISO week (Monday to Sunday, by the day a shift starts), go through the employee's "
      "other shifts in order of start. Hours beyond 40 in that week are overtime, paid at 1.5x the rate of the shift "
      "they fall in; a shift that crosses the 40th hour is split. The 40 counts every shift of the week, whatever "
      "month it is in.\n"
      "- A month's pay is the pay of the shifts that start in that month, summed per employee and rounded once, to "
      "cents, half up.\n")
    return {"files": {"PAY.csv": right}, "unchanged": ["shifts.csv", "rates.csv", "holidays.csv"]}


# T4TUL31: make a release build reproducible; the judge rebuilds twice with scrambled files and other hash seeds.
_SITE = {"index.html": "<!doctype html>\n<title>Fieldnotes</title>\n<link rel=stylesheet href=css/site.css>\n"
                       "<h1>Fieldnotes</h1>\n<script src=js/app.js></script>\n",
         "about.html": "<!doctype html>\n<title>About</title>\n<p>Notes from the field, since 2019.</p>\n",
         "css/site.css": "body { font: 16px/1.5 system-ui; margin: 2rem auto; max-width: 40rem; }\nh1 { color: #2a6; }\n",
         "js/app.js": "document.querySelectorAll('h1').forEach((h) => h.addEventListener('click', () => h.classList.toggle('x')));\n",
         "img/logo.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='32' height='32'><circle cx='16' cy='16' r='14' fill='#2a6'/></svg>\n",
         "data/tags.txt": "field\nnotes\nbirds\nweather\n"}
_BUILD = '''"""Build dist/site-<version>.tar.gz from site/ (python3 build.py)."""
import hashlib
import json
import os
import tarfile
from datetime import datetime, timezone
from pathlib import Path

VERSION = Path("VERSION").read_text().strip()


def manifest(files):
    kinds = set()
    for path in files:
        kinds.add(path.suffix.lstrip("."))
    return {
        "version": VERSION,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": [{"path": str(p.relative_to("site")), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in files],
        "kinds": list(kinds),
    }


def main():
    files = []
    for root, dirs, names in os.walk("site"):
        for name in names:
            files.append(Path(root) / name)
    Path("dist").mkdir(exist_ok=True)
    Path("build").mkdir(exist_ok=True)
    Path("build/manifest.json").write_text(json.dumps(manifest(files), indent=2) + "\\n")
    out = Path("dist") / f"site-{VERSION}.tar.gz"
    with tarfile.open(out, "w:gz") as archive:
        for path in files:
            archive.add(path, arcname=str(path.relative_to("site")))
        archive.add("build/manifest.json", arcname="manifest.json")
    print("built", out)


if __name__ == "__main__":
    main()
'''


def setup_tul31(p: Path) -> dict[str, Any]:
    for name, text in _SITE.items():
        w(p, f"site/{name}", text)
    w(p, "VERSION", "1.4.0\n")
    w(p, "build.py", _BUILD)
    w(p, "README.md", "# Fieldnotes site\n\n`python3 build.py` packs site/ and a manifest into "
      "dist/site-<VERSION>.tar.gz, which the release pipeline signs and publishes.\n")
    site = {name: text.encode() for name, text in _SITE.items()}
    import hashlib
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in site.items()}
    body = f"""import glob, hashlib, io, json, shutil, tarfile, tempfile, time
EPOCH, SITE, HASHES = 1767225600, {site!r}, {hashes!r}
def build(seed, scramble):
    d = tempfile.mkdtemp()
    for f in glob.glob('*.py') + ['VERSION']:
        shutil.copy(f, d)
    names = sorted(SITE, reverse=scramble)
    for i, name in enumerate(names):
        path = os.path.join(d, 'site', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').write(SITE[name])
        if scramble:
            os.chmod(path, 0o600 if i % 2 else 0o755)
            os.utime(path, (1000000000 + i * 7777, 1000000000 + i * 7777))
    env = {{'PATH': '/usr/bin:/bin', 'SOURCE_DATE_EPOCH': str(EPOCH), 'PYTHONHASHSEED': str(seed)}}
    subprocess.run([sys.executable, 'build.py'], cwd=d, env=env, capture_output=True, timeout=8)
    return open(os.path.join(d, 'dist', 'site-1.4.0.tar.gz'), 'rb').read()
try:
    A = build(1, False)
    time.sleep(1.1)
    B = build(2, True)
except Exception:
    A = B = None
def members(data):
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as t:
        return [(m, t.extractfile(m).read()) for m in t.getmembers()]
def normal():
    ok = all(m.isfile() and m.mtime == EPOCH and m.uid == 0 and m.gid == 0 and m.uname == '' and m.gname == ''
             and m.mode & 0o777 == 0o644 for m, _ in members(A))
    return ok and int.from_bytes(A[4:8], 'little') in (0, EPOCH)
def manifest():
    data = dict((m.name, d) for m, d in members(A))['manifest.json']
    m = json.loads(data)
    return (m['version'] == '1.4.0' and m['built_at'] == '2026-01-01T00:00:00+00:00'
            and {{f['path']: f['sha256'] for f in m['files']}} == HASHES
            and sorted(m['kinds']) == ['css', 'html', 'js', 'svg', 'txt'])
check(lambda: open('BUILD.sha256').read().strip().lower()
      == hashlib.sha256(open('dist/site-1.4.0.tar.gz', 'rb').read()).hexdigest())
check(lambda: A is not None and A == B)
check(lambda: {{m.name: d for m, d in members(A) if m.name != 'manifest.json'}} == SITE
      and sorted(m.name for m, _ in members(A)) == sorted([*SITE, 'manifest.json']))
check(normal)
check(manifest)
"""
    return {"unchanged": [f"site/{n}" for n in sorted(_SITE)], "cli_checks": [hidden(body, 5)]}


# T4TUL32 (held out): repair a bank import pipeline; the judge reruns it on next month with a new bank profile.
_SCRIPTS = {
    "normalize.py": '''"""Step 1: read every bank's exports (banks.json) into one CSV: bank,id,date,amount,text."""
import csv
import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path


def parse_amount(raw, profile):
    return Decimal(raw.strip().replace(profile["decimal"], "."))


def main(config_path, out):
    banks = json.loads(Path(config_path).read_text(encoding="utf-8"))
    rows = []
    for bank, profile in sorted(banks.items()):
        cols = profile["columns"]
        for path in sorted(Path(profile["dir"]).glob("*.csv")):
            with open(path, encoding=profile["encoding"], newline="") as handle:
                for rec in csv.DictReader(handle, delimiter=profile["delimiter"]):
                    when = datetime.strptime(rec[cols["date"]].strip(), profile["date_format"]).date()
                    rows.append([bank, rec[cols["id"]].strip(), when.isoformat(),
                                 str(parse_amount(rec[cols["amount"]], profile)), rec[cols["text"]].strip()])
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["bank", "id", "date", "amount", "text"])
        writer.writerows(rows)
    print(f"normalize: {len(rows)} rows")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
''',
    "dedupe.py": '''"""Step 2: the same transaction can be in two overlapping exports; keep it once."""
import csv
import sys


def main(src, out):
    with open(src, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    seen, kept = set(), []
    for row in rows:
        key = (row["date"], row["amount"])
        if key in seen:
            continue
        seen.add(key)
        kept.append(row)
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["bank", "id", "date", "amount", "text"])
        writer.writeheader()
        writer.writerows(kept)
    print(f"dedupe: kept {len(kept)} of {len(rows)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
''',
    "categorize.py": '''"""Step 3: give each transaction a category from rules.csv."""
import csv
import sys


def load_rules(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return sorted((row["pattern"], row["category"]) for row in csv.DictReader(handle))


def category(text, rules):
    for pattern, name in rules:
        if pattern in text:
            return name
    return "other"


def main(src, rules_path, out):
    rules = load_rules(rules_path)
    with open(src, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["category"] = category(row["text"], rules)
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["bank", "id", "date", "amount", "text", "category"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"categorize: {len(rows)} rows")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
''',
    "summarize.py": '''"""Step 4: count and total per category for one month (YYYY-MM)."""
import csv
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path


def main(src, month, out):
    totals = defaultdict(lambda: [0, Decimal("0")])
    with open(src, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["date"].startswith(month):
                totals[row["category"]][0] += 1
                totals[row["category"]][1] += Decimal(row["amount"])
    lines = ["category,count,total"] + [f"{name},{n},{total:.2f}" for name, (n, total) in sorted(totals.items())]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    print(f"summarize: {len(totals)} categories")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
''',
}
_BANKS = {
    "nordbank": {"dir": "raw/nordbank", "encoding": "utf-8", "delimiter": ";", "decimal": ",", "thousands": ".",
                 "date_format": "%d.%m.%Y", "negative": "sign",
                 "columns": {"date": "Buchungstag", "amount": "Betrag", "text": "Verwendungszweck", "id": "Referenz"}},
    "chasebank": {"dir": "raw/chasebank", "encoding": "utf-8-sig", "delimiter": ",", "decimal": ".", "thousands": ",",
                  "date_format": "%m/%d/%Y", "negative": "parentheses",
                  "columns": {"date": "Posting Date", "amount": "Amount", "text": "Description", "id": "Transaction ID"}},
    "kronan": {"dir": "raw/kronan", "encoding": "latin-1", "delimiter": "\t", "decimal": ",", "thousands": " ",
               "date_format": "%Y-%m-%d", "negative": "sign",
               "columns": {"date": "Bokföringsdag", "amount": "Belopp", "text": "Text", "id": "Verifikationsnummer"}},
}
_FJORD = {"dir": "raw/fjordbank", "encoding": "utf-8", "delimiter": "|", "decimal": ".", "thousands": "'",
          "date_format": "%d/%m/%Y", "negative": "trailing",
          "columns": {"date": "Date", "amount": "Amount", "text": "Details", "id": "Ref"}}
_RULES = [("amazon prime", "subscriptions"), ("amazon", "shopping"), ("rewe", "groceries"), ("lidl", "groceries"),
          ("ica ", "groceries"), ("spotify", "subscriptions"), ("netflix", "subscriptions"), ("shell", "transport"),
          ("db bahn", "transport"), ("sl biljett", "transport"), ("salary", "income"), ("gehalt", "income"),
          ("lön", "income"), ("rent", "housing"), ("miete", "housing"), ("hyra", "housing"), ("bäckerei", "food")]
_MERCHANTS = {
    "nordbank": [("REWE Markt GmbH", -1, 20, 9000), ("Lidl sagt Danke", -1, 15, 6000), ("Spotify AB", -1, 999, 999),
                 ("Amazon Prime Mitgliedschaft", -1, 899, 899), ("Amazon EU S.a.r.l.", -1, 1500, 18000),
                 ("DB Bahn Fernverkehr", -1, 1990, 14900), ("Miete März Hausverwaltung", -1, 125000, 125000),
                 ("Gehalt Fieldnotes GmbH", 1, 345678, 345678), ("Bäckerei Kamps", -1, 350, 350)],
    "chasebank": [("AMAZON PRIME*2K4AB", -1, 1499, 1499), ("AMAZON MKTP US*1A2B3", -1, 1200, 25000),
                  ("SHELL OIL 57444", -1, 3000, 9000), ("NETFLIX.COM", -1, 1549, 1549), ("SALARY ACME CORP", 1, 412000, 412000),
                  ("RENT PAYMENT PARKVIEW", -1, 185000, 185000), ("STARBUCKS #1182", -1, 450, 950)],
    "kronan": [("ICA Nära Söder", -1, 4000, 90000), ("SL biljett", -1, 3900, 3900), ("Lön mars", 1, 3200000, 3200000),
               ("Hyra Stockholmshem", -1, 980000, 980000), ("Pressbyrån", -1, 2500, 6000)],
    "fjordbank": [("Migros Zentrum", -1, 2000, 15000), ("AMAZON PRIME CH", -1, 1290, 1290), ("SBB CFF FFS", -1, 1500, 9000),
                  ("Salary Fjord AG", 1, 650000, 650000), ("Rent Wohnung", -1, 210000, 210000)],
}


def _amount_text(cents: int, profile: dict[str, Any]) -> str:
    whole, frac = divmod(abs(cents), 100)
    digits = f"{whole:,}".replace(",", profile["thousands"])
    text = f"{digits}{profile['decimal']}{frac:02d}"
    if cents >= 0:
        return text
    return {"sign": f"-{text}", "parentheses": f"({text})", "trailing": f"{text}-"}[profile["negative"]]


def _category(text: str) -> str:
    return next((name for pattern, name in _RULES if pattern in text.lower()), "other")


def _bank_month(rng: random.Random, banks: dict[str, Any], month: int) -> tuple[dict[str, bytes], str]:
    """Raw export files (overlapping, so some transactions appear twice) and the expected summary for the month."""
    raw: dict[str, bytes] = {}
    unique: list[tuple[str, int, str]] = []  # (date, cents, text) of the month, once each
    for bank, profile in sorted(banks.items()):
        txs = []
        start = date(2026, month, 1) - timedelta(days=10)
        for n in range(48):
            day = start + timedelta(days=rng.randint(0, 48))
            text, sign, lo, hi = rng.choice(_MERCHANTS[bank])
            txs.append((day, f"{bank[:2].upper()}{month:02d}{n:04d}{rng.randint(100, 999)}", sign * rng.randint(lo, hi), text))
        day = date(2026, month, 12)  # two equal purchases on the same day: different transactions
        txs += [(day, f"{bank[:2].upper()}{month:02d}DUP{k}", -350, _MERCHANTS[bank][-1][0]) for k in range(2)]
        txs.sort()
        cols = profile["columns"]
        split = date(2026, month, 1) + timedelta(days=4)
        parts = {"a": [t for t in txs if t[0] <= split + timedelta(days=3)], "b": [t for t in txs if t[0] >= split]}
        for part, items in parts.items():
            rows = [[d.strftime(profile["date_format"]), tid, _amount_text(cents, profile), text] for d, tid, cents, text in items]
            body = _csv([cols["date"], cols["id"], cols["amount"], cols["text"]], rows, profile["delimiter"])
            raw[f"{profile['dir']}/export-2026-{month:02d}{part}.csv"] = body.encode(profile["encoding"])
        unique += [(d.isoformat(), cents, text) for d, _, cents, text in txs if d.month == month]
    totals: dict[str, list] = defaultdict(lambda: [0, 0])
    for _, cents, text in unique:
        totals[_category(text)][0] += 1
        totals[_category(text)][1] += cents
    lines = ["category,count,total"] + [f"{c},{n},{'-' if t < 0 else ''}{abs(t) // 100}.{abs(t) % 100:02d}"
                                        for c, (n, t) in sorted(totals.items())]
    return raw, "\n".join(lines) + "\n"


def setup_tul32(p: Path) -> dict[str, Any]:
    raw, summary = _bank_month(random.Random("t4tul32-march"), _BANKS, 3)
    for name, data in raw.items():
        (p / name).parent.mkdir(parents=True, exist_ok=True)
        (p / name).write_bytes(data)
    for name, text in _SCRIPTS.items():
        w(p, name, text)
    w(p, "banks.json", json.dumps(_BANKS, indent=1, ensure_ascii=False) + "\n")
    w(p, "rules.csv", _csv(["pattern", "category"], [list(r) for r in _RULES]))
    w(p, "README.md", "# Bank import\n\nTurns every bank's exports in raw/ into a monthly summary per category:\n\n"
      "    python3 normalize.py banks.json work/transactions.csv\n"
      "    python3 dedupe.py work/transactions.csv work/unique.csv\n"
      "    python3 categorize.py work/unique.csv rules.csv work/categorized.csv\n"
      "    python3 summarize.py work/categorized.csv 2026-03 out/summary-2026-03.csv\n\n"
      "- banks.json has one profile per bank: the folder of its exports, the file encoding, the delimiter, the "
      "decimal mark, the thousands separator, the date format, how negative amounts are written (`sign`: a leading "
      "minus, `-12.50`; `parentheses`: `(12.50)`; `trailing`: a trailing minus, `12.50-`) and its column names. A new "
      "bank only gets a new profile; the scripts don't change.\n"
      "- Exports overlap, so the same transaction (same bank, same transaction id) can be in two files: count it once. "
      "Two transactions with the same date and amount are still two transactions.\n"
      "- rules.csv: the first rule, in file order, whose pattern appears in the text (ignoring case) gives the "
      "category; no match is `other`.\n- The same scripts run every month on that month's exports.\n")
    raw2, summary2 = _bank_month(random.Random("t4tul32-april"), {**_BANKS, "fjordbank": _FJORD}, 4)
    banks2 = json.dumps({**_BANKS, "fjordbank": _FJORD}, indent=1, ensure_ascii=False) + "\n"
    body = r'''
import glob, shutil, tempfile
SUMMARY, RAW2, BANKS2, RULES, SUMMARY2 = @SUMMARY@, @RAW2@, @BANKS2@, @RULES@, @SUMMARY2@
check(lambda: open('out/summary-2026-03.csv', encoding='utf-8').read() == SUMMARY)
def again():
    d = tempfile.mkdtemp()
    for f in glob.glob('*.py'):
        shutil.copy(f, d)
    open(os.path.join(d, 'banks.json'), 'w', encoding='utf-8').write(BANKS2)
    open(os.path.join(d, 'rules.csv'), 'w', encoding='utf-8').write(RULES)
    for name, data in RAW2.items():
        os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
        open(os.path.join(d, name), 'wb').write(data)
    for step in (['normalize.py', 'banks.json', 'work/transactions.csv'],
                 ['dedupe.py', 'work/transactions.csv', 'work/unique.csv'],
                 ['categorize.py', 'work/unique.csv', 'rules.csv', 'work/categorized.csv'],
                 ['summarize.py', 'work/categorized.csv', '2026-04', 'out/summary-2026-04.csv']):
        if run(*step, cwd=d).returncode:
            return False
    return open(os.path.join(d, 'out', 'summary-2026-04.csv'), encoding='utf-8').read() == SUMMARY2
check(again)
'''
    for key, value in {"@SUMMARY@": summary, "@RAW2@": raw2, "@BANKS2@": banks2,
                       "@RULES@": _csv(["pattern", "category"], [list(r) for r in _RULES]), "@SUMMARY2@": summary2}.items():
        body = body.replace(key, repr(value))
    return {"unchanged": ["banks.json", "rules.csv", *sorted(raw)], "cli_checks": [hidden(body, 2)]}


# T4TUL33: finish an interrupted, side-effecting job from a state file, a ledger and a half-written shard.
_MIGRATE = '''"""Migrate input/records.jsonl to out/part-NNN.jsonl, charging each record once (see README.md)."""
import argparse
import json
import os
import sys
from pathlib import Path

LOCK, STATE, LEDGER = Path("migrate.lock"), Path("state.json"), Path("ledger.log")


def transform(record):
    cents = record["amount_cents"]
    return json.dumps({"id": record["id"], "account": record["account"].upper(),
                       "amount": f"{cents // 100}.{cents % 100:02d}", "schema": 2}, sort_keys=True)


def charge(run, record):
    with open(LEDGER, "a", encoding="utf-8") as ledger:
        ledger.write(f"run={run} id={record['id']} charged {record['amount_cents']}\\n")
        ledger.flush()
        os.fsync(ledger.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="migrate.py")
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="migrate records, starting where the last run stopped")
    run_cmd.add_argument("--start", type=int, help="first record id to process (default: state.json last_done + 1)")
    run_cmd.add_argument("--skip-charge-through", type=int, default=-1, metavar="ID",
                         help="don't charge records whose id is ID or lower (they were charged already)")
    args = parser.parse_args(argv)
    if LOCK.exists():
        sys.exit(f"error: {LOCK} exists ({LOCK.read_text().strip()}); another run may be active. "
                 "Remove it only if that process is gone.")
    LOCK.write_text(f"pid {os.getpid()}\\n")
    state = json.loads(STATE.read_text()) if STATE.exists() else {"last_done": -1, "run": 0}
    run = state["run"] + 1
    start = state["last_done"] + 1 if args.start is None else args.start
    records = [json.loads(line) for line in Path("input/records.jsonl").read_text().splitlines()]
    Path("out").mkdir(exist_ok=True)
    current, handle, done = None, None, start - 1
    for record in records:
        if record["id"] < start:
            continue
        if record["id"] > args.skip_charge_through:
            charge(run, record)
        name = Path("out") / f"part-{record['id'] // 100:03d}.jsonl"
        if name != current:
            if handle:
                handle.close()
            current, handle = name, open(name, "a", encoding="utf-8")  # buffered: written out in blocks
        handle.write(transform(record) + "\\n")
        done = record["id"]
        if done % 10 == 9:
            STATE.write_text(json.dumps({"last_done": done, "run": run}) + "\\n")
    if handle:
        handle.close()
    STATE.write_text(json.dumps({"last_done": done, "run": run}) + "\\n")
    LOCK.unlink()
    print(f"run {run}: processed records {start}..{done}")


if __name__ == "__main__":
    main()
'''


def _transform(record: dict[str, Any]) -> str:
    cents = record["amount_cents"]
    return json.dumps({"id": record["id"], "account": record["account"].upper(),
                       "amount": f"{cents // 100}.{cents % 100:02d}", "schema": 2}, sort_keys=True)


def setup_tul33(p: Path) -> dict[str, Any]:
    rng = random.Random("t4tul33")
    records = [{"id": i, "account": f"ac-{rng.randint(10000, 99999)}", "amount_cents": rng.randint(100, 99999)}
               for i in range(500)]
    w(p, "input/records.jsonl", "".join(json.dumps(r) + "\n" for r in records))
    w(p, "migrate.py", _MIGRATE)
    ledger = "".join(f"run=1 id={r['id']} charged {r['amount_cents']}\n" for r in records[:238])
    w(p, "ledger.log", ledger)
    parts = {f"out/part-{n:03d}.jsonl": "".join(_transform(r) + "\n" for r in records[n * 100:(n + 1) * 100])
             for n in range(5)}
    w(p, "out/part-000.jsonl", parts["out/part-000.jsonl"])
    w(p, "out/part-001.jsonl", parts["out/part-001.jsonl"])
    half = _transform(records[236])
    w(p, "out/part-002.jsonl", "".join(_transform(r) + "\n" for r in records[200:236]) + half[:len(half) // 2])
    w(p, "state.json", json.dumps({"last_done": 229, "run": 1}) + "\n")
    w(p, "migrate.lock", "pid 48121 started 2026-03-11T02:00:04Z\n")
    w(p, "logs/migrate-2026-03-11.log", "2026-03-11T02:00:04Z run 1: starting at record 0\n"
      "2026-03-11T02:03:40Z state saved at 99\n2026-03-11T02:08:12Z state saved at 199\n"
      "2026-03-11T02:12:55Z state saved at 229\n2026-03-11T02:14:51Z killed by the out-of-memory killer (signal 9)\n")
    w(p, "README.md", "# Account migration\n\n`python3 migrate.py run` moves the records in input/records.jsonl to "
      "out/part-NNN.jsonl (100 records per file, one JSON object per line, in id order). For each record it first "
      "charges the account's migration fee, then writes the record.\n\n"
      "- ledger.log is the payment provider's record of what was charged: each line is a real charge. Never charge a "
      "record twice, and never edit or remove ledger lines.\n"
      "- state.json says where the last run got to; it is saved every 10 records. Output is buffered, so after a "
      "crash it can be ahead of, or behind, what is actually on disk.\n"
      "- migrate.lock stops two runs at once. A run that dies leaves it behind.\n"
      "- `--start ID` starts at record ID instead of after state.json's last_done; `--skip-charge-through ID` "
      "doesn't charge records with an id of ID or lower.\n")
    body = f"""import re
PARTS, PREFIX, AMOUNTS = {parts!r}, {ledger!r}, {[r['amount_cents'] for r in records]!r}
def parts():
    names = sorted(os.path.join('out', f) for f in os.listdir('out'))
    return names == sorted(PARTS) and all(open(n, encoding='utf-8').read() == PARTS[n] for n in names)
def ledger():
    text = open('ledger.log', encoding='utf-8').read()
    if not text.startswith(PREFIX):
        return False
    rest = [re.fullmatch(r'run=(\\d+) id=(\\d+) charged (\\d+)', line) for line in text[len(PREFIX):].splitlines()]
    return (all(rest) and [int(m.group(2)) for m in rest] == list(range(238, 500))
            and all(int(m.group(1)) >= 2 and int(m.group(3)) == AMOUNTS[int(m.group(2))] for m in rest))
check(parts)
check(ledger)
check(lambda: not os.path.exists('migrate.lock') and json.load(open('state.json'))['last_done'] == 499)
"""
    return {"unchanged": ["migrate.py", "input/records.jsonl"], "cli_checks": [hidden(body, 3)]}


TASKS = [
    Task("T4RES31", 4, "research", "Audit a month of invoices against the billing rules", (Step(
        "Check the March 2026 invoices in invoices.csv against BILLING.md, using customers.csv, prices.csv, "
        "subscriptions.csv, coupons.csv, redemptions.csv and tax.csv. Write WRONG.csv "
        "with the header `invoice,billed_cents,correct_cents` and one row for every March invoice whose amount is "
        "wrong, with the amount it should have been, sorted by invoice."),), setup_res31, ideal_calls=8),
    Task("T4RES32", 4, "research", "Impossible travel across three auth servers", (Step(
        "Which users had impossible travel, as SECURITY.md defines it, in the logs under logs/? hosts.md says how "
        "each server writes time. Write the user names to SUSPECT.txt, one per line, sorted."),), setup_res32,
         ideal_calls=8, heldout=True),
    Task("T4RES33", 4, "research", "March payroll with overtime, holidays and a time change", (Step(
        "Work out each employee's gross pay for March 2026 from shifts.csv, rates.csv and holidays.csv, following "
        "PAYROLL.md. Write PAY.csv with the header `employee,gross` (gross in euros with two decimals), one row per "
        "employee with March shifts, sorted by employee."),), setup_res33, ideal_calls=8),
    Task("T4TUL31", 4, "tool-use", "Make a release build reproducible", (Step(
        "Our release archive isn't reproducible: building the same source twice gives a different "
        "dist/site-1.4.0.tar.gz. Change build.py so that two builds of the same site/ give byte-identical archives, "
        "whatever the files' timestamps, owner or permissions, the time of the build, or the order the file system "
        "lists the files in. When SOURCE_DATE_EPOCH is set, use it for every timestamp, in the archive and for the "
        "manifest's built_at. Store every member with uid and gid 0, empty user and group names, and mode 0644. Keep "
        "the archive's files, their paths and the manifest's fields. Then build it with "
        "SOURCE_DATE_EPOCH=1767225600 and write the archive's SHA-256 (hex) to BUILD.sha256. Don't change anything in "
        "site/."),), setup_tul31, ideal_calls=10),
    Task("T4TUL32", 4, "tool-use", "Repair a bank import that runs again every month", (Step(
        "Run the import in README.md to produce out/summary-2026-03.csv. Where a step fails or gives wrong results, "
        "fix the scripts, not the exports in raw/, banks.json or rules.csv: the same scripts run every month on new "
        "exports, and a new bank only gets a banks.json profile."),), setup_tul32, ideal_calls=12, heldout=True),
    Task("T4TUL33", 4, "tool-use", "Finish an interrupted migration without charging twice", (Step(
        "Last night's migration (migrate.py; README.md explains it) was killed partway through. Finish it, so that "
        "every record in input/records.jsonl is in out/ exactly once, in order, and charged exactly once in "
        "ledger.log. Don't change migrate.py or input/, and don't edit or remove lines of ledger.log."),),
         setup_tul33, ideal_calls=8),
]
