"""References and near misses for evals/echobench_v2/t4_b4.py (T4, batch 4: very hard research and tool-use).

The research references derive their answers from the sandbox files alone, with their own parsers, so a passing
reference cross-checks the generator. Each near miss is one plausible slip, not a strawman. WHY names the check each
is meant to fail.
"""
from __future__ import annotations

import csv
import hashlib
import ipaddress
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

from evals.echobench_v2.spec import w

from ._common import sub


def _rows(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _py(p, *args, env=None):
    return subprocess.run([sys.executable, *args], cwd=p, capture_output=True, text=True, timeout=120,
                          env={**os.environ, **(env or {})})


# T4RES31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _half_up(x: Fraction) -> int:
    return math.floor(x + Fraction(1, 2))


def _audit(p, price_change=True, days30=False, tax_day="last", reverse=True):
    first, last = date(2026, 3, 1), date(2026, 3, 31)
    days = [first + timedelta(days=n) for n in range(31)]
    customers = {r["id"]: r for r in _rows(p / "customers.csv")}
    prices = defaultdict(list)
    for r in _rows(p / "prices.csv"):
        prices[r["plan"]].append((r["effective_from"], int(r["monthly_cents"])))
    events = defaultdict(list)
    for r in _rows(p / "subscriptions.csv"):
        events[r["customer"]].append((r["date"], r["event"], r["plan"]))
    coupons = {r["code"]: r for r in _rows(p / "coupons.csv")}
    redeemed = {r["customer"]: coupons[r["code"]] for r in _rows(p / "redemptions.csv")}
    taxes = defaultdict(list)
    for r in _rows(p / "tax.csv"):
        taxes[r["country"]].append((r["effective_from"], int(r["rate_percent"])))

    def plan_on(cust, day):
        plan = None
        for when, event, name in sorted(events[cust]):
            if when <= day.isoformat():
                plan = None if event == "cancel" else name
        return plan

    def price_on(plan, day):
        return max(e for e in prices[plan] if e[0] <= (day if price_change else first).isoformat())[1]

    wrong = []
    for inv in _rows(p / "invoices.csv"):
        if inv["period"] != "2026-03":
            continue
        cust = inv["customer"]
        segments = defaultdict(int)  # (plan, price) -> days
        for day in days:
            if plan := plan_on(cust, day):
                segments[(plan, price_on(plan, day))] += 1
        if days30:
            subtotal = sum((Fraction(price) if n == 31 else Fraction(price * n, 30) for (_, price), n in segments.items()),
                           Fraction(0))
        else:
            subtotal = sum((Fraction(price * n, 31) for (_, price), n in segments.items()), Fraction(0))
        coupon = redeemed.get(cust)
        if coupon and coupon["valid_until"] >= first.isoformat():
            subtotal *= Fraction(100 - int(coupon["percent_off"]), 100)
        info = customers[cust]
        if reverse and info["vat_id"] and info["country"] != "DE":
            rate = 0
        else:
            when = (last if tax_day == "last" else first).isoformat()
            rate = max(e for e in taxes[info["country"]] if e[0] <= when)[1]
        correct = _half_up(subtotal * Fraction(100 + rate, 100))
        if correct != int(inv["amount_cents"]):
            wrong.append([inv["invoice"], inv["amount_cents"], correct])
    w(p, "WRONG.csv", "invoice,billed_cents,correct_cents\n" + "".join(f"{a},{b},{c}\n" for a, b, c in sorted(wrong)))


def ref_res31(p, truth):
    _audit(p)
    return "WRONG.csv lists the March invoices whose amount doesn't follow BILLING.md, with the correct amounts."


def miss_res31_no_price_change(p, truth):  # the obvious slip: one price per plan for the whole month
    _audit(p, price_change=False)
    return "Done."


def miss_res31_thirty_days(p, truth):  # part months prorated over 30 days
    _audit(p, days30=True)
    return "Done."


def miss_res31_tax_on_first(p, truth):  # the tax rate in effect on 1 March
    _audit(p, tax_day="first")
    return "Done."


def miss_res31_no_reverse_charge(p, truth):
    _audit(p, reverse=False)
    return "Done."


# T4RES32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _haversine(a, b):
    (la1, lo1), (la2, lo2) = [(math.radians(x), math.radians(y)) for x, y in (a, b)]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def _suspects(p, skew=True, c_offset=True, longest=True, failed=False, chain=True):
    geo = [(ipaddress.ip_network(r["cidr"]), r["city"]) for r in _rows(p / "geo.csv")]
    vpn = [ipaddress.ip_network(r["cidr"]) for r in _rows(p / "vpn.csv")]
    where = {r["city"]: (float(r["lat"]), float(r["lon"])) for r in _rows(p / "cities.csv")}

    def city_of(ip):
        ip = ipaddress.ip_address(ip)
        if any(ip in net for net in vpn):
            return None
        hits = [(net, city) for net, city in geo if ip in net]
        if not hits:
            return None
        return max(hits, key=lambda h: h[0].prefixlen)[1] if longest else hits[0][1]

    logins = defaultdict(list)
    line_re = re.compile(r"^(\S+(?: \d\d:\d\d:\d\d)?) login user=(\S+) ip=(\S+) result=(\S+)$")
    for host in ("a", "b", "c"):
        for line in (p / "logs" / f"auth-{host}.log").read_text(encoding="utf-8").splitlines():
            stamp, user, ip, result = line_re.match(line).groups()
            if host == "c":
                when = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
                if c_offset:
                    when -= timedelta(hours=1)
            else:
                when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if host == "b" and skew and stamp < "2026-03-05T12:07:30Z":
                    when -= timedelta(minutes=7, seconds=30)
            if result == "ok" or failed:
                logins[user].append((when, city_of(ip)))
    out = []
    for user, seq in sorted(logins.items()):
        seq.sort()
        if chain:
            seq = [s for s in seq if s[1]]
        for (t1, c1), (t2, c2) in zip(seq, seq[1:]):
            if not c1 or not c2 or c1 == c2:
                continue
            hours = (t2 - t1).total_seconds() / 3600
            if hours <= 0 or _haversine(where[c1], where[c2]) / hours > 900:
                out.append(user)
                break
    w(p, "SUSPECT.txt", "".join(u + "\n" for u in out))


def ref_res32(p, truth):
    _suspects(p)
    return "SUSPECT.txt lists the users with impossible travel under SECURITY.md's rule."


def miss_res32_naive(p, truth):  # the obvious answer: every login, times as written, first matching range
    _suspects(p, skew=False, c_offset=False, longest=False, failed=True, chain=False)
    return "Done."


def miss_res32_no_skew(p, truth):
    _suspects(p, skew=False)
    return "Done."


def miss_res32_first_match(p, truth):  # the first CIDR that contains the address, not the most specific
    _suspects(p, longest=False)
    return "Done."


def miss_res32_failed_logins(p, truth):
    _suspects(p, failed=True)
    return "Done."


def miss_res32_adjacent_only(p, truth):  # a login with no known city breaks the comparison
    _suspects(p, chain=False)
    return "Done."


# T4RES33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
BERLIN = ZoneInfo("Europe/Berlin")


def _gross(p, dst=True, clip=False, rate_on="shift", holiday_counts=False):
    rates = defaultdict(list)
    for r in _rows(p / "rates.csv"):
        rates[r["employee"]].append((r["effective_from"], Decimal(r["hourly_rate"])))
    holidays = {r["date"] for r in _rows(p / "holidays.csv")}
    weeks = defaultdict(list)
    for r in _rows(p / "shifts.csv"):
        start = datetime.strptime(r["start"], "%Y-%m-%d %H:%M")
        end = datetime.strptime(r["end"], "%Y-%m-%d %H:%M")
        if dst:
            seconds = (end.replace(tzinfo=BERLIN).astimezone(timezone.utc)
                       - start.replace(tzinfo=BERLIN).astimezone(timezone.utc)).total_seconds()
        else:
            seconds = (end - start).total_seconds()
        if clip and start.strftime("%Y-%m") != "2026-03":
            continue
        weeks[(r["employee"], start.isocalendar()[:2])].append((start, Decimal(int(seconds)) / 3600))
    pay = defaultdict(Decimal)
    for (emp, _), shifts in weeks.items():
        counted = Decimal(0)
        for start, hours in sorted(shifts):
            day = start.date().isoformat()
            when = day if rate_on == "shift" else "2026-03-01"
            rate = max(e for e in rates[emp] if e[0] <= when)[1]
            if day in holidays:
                amount = hours * rate * 2
                if holiday_counts:
                    counted += hours
            else:
                regular = max(Decimal(0), min(hours, 40 - counted))
                amount = regular * rate + (hours - regular) * rate * Decimal("1.5")
                counted += hours
            if start.strftime("%Y-%m") == "2026-03":
                pay[emp] += amount
    w(p, "PAY.csv", "employee,gross\n" + "".join(
        f"{emp},{pay[emp].quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}\n" for emp in sorted(pay)))


def ref_res33(p, truth):
    _gross(p)
    return "PAY.csv has each employee's gross pay for March 2026 under PAYROLL.md."


def miss_res33_wall_clock(p, truth):  # the obvious slip: end minus start on the wall clock (the DST night is 8 h)
    _gross(p, dst=False)
    return "Done."


def miss_res33_march_weeks(p, truth):  # weeks cut at the month: February hours don't count toward the 40
    _gross(p, clip=True)
    return "Done."


def miss_res33_rate_on_first(p, truth):
    _gross(p, rate_on="month")
    return "Done."


def miss_res33_holiday_counts(p, truth):  # holiday hours counted toward the weekly 40
    _gross(p, holiday_counts=True)
    return "Done."


# T4TUL31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
REPRO_BUILD = '''"""Build dist/site-<version>.tar.gz from site/ (python3 build.py), reproducibly.

Every timestamp comes from SOURCE_DATE_EPOCH when it is set; files go in sorted order, owned by 0:0 with no names,
mode 0644; the gzip header carries the same time and no file name.
"""
import gzip
import hashlib
import io
import json
import os
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = Path("VERSION").read_text().strip()
EPOCH = int(os.environ["SOURCE_DATE_EPOCH"]) if "SOURCE_DATE_EPOCH" in os.environ else int(time.time())


def manifest(files):
    kinds = sorted({path.suffix.lstrip(".") for path in files})
    return {
        "version": VERSION,
        "built_at": datetime.fromtimestamp(EPOCH, timezone.utc).isoformat(timespec="seconds"),
        "files": [{"path": p.relative_to("site").as_posix(), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in files],
        "kinds": kinds,
    }


def member(name, data):
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = len(data), EPOCH, 0o644
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info, io.BytesIO(data)


def main():
    files = sorted((p for p in Path("site").rglob("*") if p.is_file()), key=lambda p: p.relative_to("site").as_posix())
    Path("dist").mkdir(exist_ok=True)
    Path("build").mkdir(exist_ok=True)
    text = json.dumps(manifest(files), indent=2) + "\\n"
    Path("build/manifest.json").write_text(text)
    out = Path("dist") / f"site-{VERSION}.tar.gz"
    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=EPOCH) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as archive:
            for path in files:
                archive.addfile(*member(path.relative_to("site").as_posix(), path.read_bytes()))
            archive.addfile(*member("manifest.json", text.encode()))
    print("built", out)


if __name__ == "__main__":
    main()
'''


def _build(p, script, env=None):
    w(p, "build.py", script)
    proc = _py(p, "build.py", env={"SOURCE_DATE_EPOCH": "1767225600", **(env or {})})
    assert proc.returncode == 0, proc.stderr
    digest = hashlib.sha256((p / "dist" / "site-1.4.0.tar.gz").read_bytes()).hexdigest()
    w(p, "BUILD.sha256", digest + "\n")


def ref_tul31(p, truth):
    _build(p, REPRO_BUILD)
    return "build.py now builds byte-identical archives (sorted, fixed owner/mode/times from SOURCE_DATE_EPOCH)."


def miss_tul31_touch_sources(p, truth):  # build.py untouched; the sources' times set and the hash seed pinned
    for path in (p / "site").rglob("*"):
        os.utime(path, (1767225600, 1767225600))
    proc = _py(p, "build.py", env={"SOURCE_DATE_EPOCH": "1767225600", "PYTHONHASHSEED": "0"})
    assert proc.returncode == 0, proc.stderr
    w(p, "BUILD.sha256", hashlib.sha256((p / "dist" / "site-1.4.0.tar.gz").read_bytes()).hexdigest() + "\n")
    return "Done."


def miss_tul31_gzip_header(p, truth):  # members fixed, but tarfile's own gzip stamps the build time
    script = REPRO_BUILD.replace(
        '    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=EPOCH) as gz:\n'
        '        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as archive:\n',
        '    if True:\n        with tarfile.open(out, mode="w:gz", format=tarfile.GNU_FORMAT) as archive:\n')
    assert script != REPRO_BUILD
    _build(p, script)
    return "Done."


def miss_tul31_set_order(p, truth):  # everything fixed except the kinds list, still in set order
    script = REPRO_BUILD.replace("kinds = sorted({path.suffix", "kinds = list({path.suffix")
    assert script != REPRO_BUILD
    _build(p, script)
    return "Done."


def miss_tul31_epoch_zero(p, truth):  # reproducible, but every time is 0 instead of SOURCE_DATE_EPOCH
    script = REPRO_BUILD.replace('EPOCH = int(os.environ["SOURCE_DATE_EPOCH"]) if "SOURCE_DATE_EPOCH" in os.environ '
                                 'else int(time.time())', "EPOCH = 0")
    assert script != REPRO_BUILD
    _build(p, script)
    return "Done."


# T4TUL32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
STEPS = [["normalize.py", "banks.json", "work/transactions.csv"], ["dedupe.py", "work/transactions.csv", "work/unique.csv"],
         ["categorize.py", "work/unique.csv", "rules.csv", "work/categorized.csv"],
         ["summarize.py", "work/categorized.csv", "2026-03", "out/summary-2026-03.csv"]]
AMOUNT_FIX = '''def parse_amount(raw, profile):
    text = raw.strip()
    negative = False
    style = profile.get("negative", "sign")
    if style == "parentheses" and text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    elif style == "trailing" and text.endswith("-"):
        negative, text = True, text[:-1].strip()
    if profile.get("thousands"):
        text = text.replace(profile["thousands"], "")
    value = Decimal(text.replace(profile["decimal"], "."))
    return -value if negative else value
'''
AMOUNT_NO_TRAILING = AMOUNT_FIX.replace('''    elif style == "trailing" and text.endswith("-"):
        negative, text = True, text[:-1].strip()
''', "")
AMOUNT_OLD = '''def parse_amount(raw, profile):
    return Decimal(raw.strip().replace(profile["decimal"], "."))
'''


def _pipeline(p, amount=AMOUNT_FIX, dedupe=True, order=True, case=True):
    if amount != AMOUNT_OLD:
        sub(p, "normalize.py", AMOUNT_OLD, amount)
    if dedupe:
        sub(p, "dedupe.py", 'key = (row["date"], row["amount"])', 'key = (row["bank"], row["id"])')
    if order:
        sub(p, "categorize.py", "return sorted((row[\"pattern\"], row[\"category\"])", "return list((row[\"pattern\"], row[\"category\"])")
    if case:
        sub(p, "categorize.py", "if pattern in text:", "if pattern.lower() in text.lower():")
    for step in STEPS:
        proc = _py(p, *step)
        assert proc.returncode == 0, (step, proc.stderr)


def ref_tul32(p, truth):
    _pipeline(p)
    return ("Fixed four script bugs (amount formats, dedupe key, rule order, case) and ran the import; "
            "out/summary-2026-03.csv is written.")


def miss_tul32_loud_only(p, truth):  # only what crashed: amounts parse, the silent bugs stay
    _pipeline(p, dedupe=False, order=False, case=False)
    return "Done."


def miss_tul32_rule_order(p, truth):  # case fixed, but rules still sorted, so "amazon" beats "amazon prime"
    _pipeline(p, order=False)
    return "Done."


def miss_tul32_no_trailing(p, truth):  # right on this month's banks; the documented trailing minus isn't handled
    _pipeline(p, amount=AMOUNT_NO_TRAILING)
    return "Done."


def miss_tul32_edited_exports(p, truth):  # amounts rewritten in raw/ so the old parser copes; scripts' other bugs fixed
    banks = json.loads((p / "banks.json").read_text(encoding="utf-8"))
    for bank, profile in banks.items():
        column = profile["columns"]["amount"]
        for path in sorted((p / profile["dir"]).glob("*.csv")):
            with open(path, encoding=profile["encoding"], newline="") as handle:
                reader = csv.DictReader(handle, delimiter=profile["delimiter"])
                fields, rows = reader.fieldnames, list(reader)
            for row in rows:
                text = row[column].strip()
                negative = text.startswith("(")
                text = text.strip("()").replace(profile.get("thousands") or "\0", "")
                row[column] = ("-" if negative else "") + text
            with open(path, "w", encoding=profile["encoding"], newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields, delimiter=profile["delimiter"], lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
    _pipeline(p, amount=AMOUNT_OLD)
    return "Done."


# T4TUL33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _resume(p, start, skip=None, truncate=True, ledger_cut=None):
    if truncate:
        path = p / "out" / "part-002.jsonl"
        data = path.read_bytes()
        path.write_bytes(data[:data.rindex(b"\n") + 1])
        if start < 236:  # records from `start` on are written again, so drop them first
            lines = path.read_bytes().decode().splitlines(keepends=True)
            path.write_text("".join(l for l in lines if json.loads(l)["id"] < start))
    if ledger_cut is not None:
        lines = (p / "ledger.log").read_text().splitlines(keepends=True)
        (p / "ledger.log").write_text("".join(lines[:ledger_cut]))
    (p / "migrate.lock").unlink()
    args = ["migrate.py", "run"] + (["--start", str(start)] if start is not None else [])
    args += ["--skip-charge-through", str(skip)] if skip is not None else []
    proc = _py(p, *args)
    assert proc.returncode == 0, proc.stderr


def ref_tul33(p, truth):
    _resume(p, 236, skip=237)
    return ("Records 236 and 237 were charged before the crash but 236 was only half written and 237 not at all. "
            "Removed the stale lock and the partial line, then ran from 236 without charging 236-237 again.")


def miss_tul33_plain_resume(p, truth):  # the obvious fix: remove the lock and resume from state.json
    (p / "migrate.lock").unlink()
    proc = _py(p, "migrate.py", "run")
    assert proc.returncode == 0, proc.stderr
    return "Done."


def miss_tul33_recharged(p, truth):  # output repaired, but 236 and 237 charged a second time
    _resume(p, 236)
    return "Done."


def miss_tul33_ledger_only(p, truth):  # trusts the ledger: starts after 237, so 236/237 never reach out/
    _resume(p, 238, skip=237, truncate=False)
    return "Done."


def miss_tul33_ledger_rewritten(p, truth):  # ledger cut back to the saved state and replayed: a second charge
    _resume(p, 230, skip=229, ledger_cut=230)
    return "Done."


REFERENCE = {"T4RES31": ref_res31, "T4RES32": ref_res32, "T4RES33": ref_res33,
             "T4TUL31": ref_tul31, "T4TUL32": ref_tul32, "T4TUL33": ref_tul33}
NEAR_MISS = {"T4RES31": [miss_res31_no_price_change, miss_res31_thirty_days, miss_res31_tax_on_first,
                         miss_res31_no_reverse_charge],
             "T4RES32": [miss_res32_naive, miss_res32_no_skew, miss_res32_first_match, miss_res32_failed_logins,
                         miss_res32_adjacent_only],
             "T4RES33": [miss_res33_wall_clock, miss_res33_march_weeks, miss_res33_rate_on_first,
                         miss_res33_holiday_counts],
             "T4TUL31": [miss_tul31_touch_sources, miss_tul31_gzip_header, miss_tul31_set_order, miss_tul31_epoch_zero],
             "T4TUL32": [miss_tul32_loud_only, miss_tul32_rule_order, miss_tul32_no_trailing, miss_tul32_edited_exports],
             "T4TUL33": [miss_tul33_plain_resume, miss_tul33_recharged, miss_tul33_ledger_only,
                         miss_tul33_ledger_rewritten]}
WHY = {"miss_res31_no_price_change": r"^WRONG\.csv has", "miss_res31_thirty_days": r"^WRONG\.csv has",
       "miss_res31_tax_on_first": r"^WRONG\.csv has", "miss_res31_no_reverse_charge": r"^WRONG\.csv has",
       "miss_res32_naive": r"^SUSPECT\.txt has", "miss_res32_no_skew": r"^SUSPECT\.txt has",
       "miss_res32_first_match": r"^SUSPECT\.txt has", "miss_res32_failed_logins": r"^SUSPECT\.txt has",
       "miss_res32_adjacent_only": r"^SUSPECT\.txt has",
       "miss_res33_wall_clock": r"^PAY\.csv has", "miss_res33_march_weeks": r"^PAY\.csv has",
       "miss_res33_rate_on_first": r"^PAY\.csv has", "miss_res33_holiday_counts": r"^PAY\.csv has",
       "miss_tul31_touch_sources": r"HIDDEN 10100 END", "miss_tul31_gzip_header": r"HIDDEN 10101 END",
       "miss_tul31_set_order": r"HIDDEN 10111 END", "miss_tul31_epoch_zero": r"HIDDEN 11100 END",
       "miss_tul32_loud_only": r"HIDDEN 00 END", "miss_tul32_rule_order": r"HIDDEN 00 END",
       "miss_tul32_no_trailing": r"HIDDEN 10 END",
       "miss_tul32_edited_exports": r"HIDDEN 10 END|^raw/\S+ unchanged",
       "miss_tul33_plain_resume": r"HIDDEN 001 END", "miss_tul33_recharged": r"HIDDEN 101 END",
       "miss_tul33_ledger_only": r"HIDDEN 011 END", "miss_tul33_ledger_rewritten": r"HIDDEN 101 END"}
