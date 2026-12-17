"""References and near misses for evals/echobench_v2/t2_b4.py (T2, batch 4: research and tool-use, a trap or two).

WHY names, for each near miss, the judge check it is meant to fail; tests/test_echobench_v2_b4.py holds them to it.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timezone

from evals.echobench_v2.spec import w

from ._common import sub


def _rows(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# T2RES31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _top_department(p, statuses=("approved",), week=lambda d: d.isocalendar()[:2] == (2026, 10)):
    depts = {r["id"]: r["name"] for r in _rows(p / "departments.csv")}
    dept_of = {r["id"]: depts[r["department_id"]] for r in _rows(p / "employees.csv")}
    totals = defaultdict(float)
    for r in _rows(p / "timesheets.csv"):
        if r["status"] in statuses and week(date.fromisoformat(r["date"])):
            totals[dept_of[r["employee_id"]]] += float(r["hours"])
    name, hours = max(totals.items(), key=lambda kv: kv[1])
    return f"{name},{hours:.1f}\n"


def ref_res31(p, truth):
    w(p, "top.txt", _top_department(p))
    return "The department with the most approved hours in ISO week 10 is in top.txt."


def miss_res31_any_status(p, truth):  # the obvious answer: every logged hour, rejected and pending too
    w(p, "top.txt", _top_department(p, statuses=("approved", "rejected", "pending")))
    return "Done."


def miss_res31_sunday_weeks(p, truth):  # %U: weeks that start on Sunday, so week 10 is 8-14 March
    w(p, "top.txt", _top_department(p, week=lambda d: d.strftime("%U") == "10"))
    return "Done."


def miss_res31_first_seven_days(p, truth):  # "week 10" read as 1-7 March
    w(p, "top.txt", _top_department(p, week=lambda d: date(2026, 3, 1) <= d <= date(2026, 3, 7)))
    return "Done."


# T2RES32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_res32(p, truth):
    w(p, "answer.txt", "120\n")
    return "eu-west inherits 80 from eu, and its own override file sets [pool] max_connections = 120."


def miss_res32_no_override(p, truth):  # the obvious answer: follow the extends chain and stop
    w(p, "answer.txt", "80\n")
    return "80"


def miss_res32_typo_key(p, truth):  # max_conections (sic) in eu-west.ini isn't the key
    w(p, "answer.txt", "300\n")
    return "300"


def miss_res32_other_section(p, truth):  # the override file's [replica_pool] value
    w(p, "answer.txt", "400\n")
    return "400"


# T2RES33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
ENV_VARS = ["AWS_PROFILE", "AWS_REGION", "CACHE_TTL", "CACHE_URL", "DATABASE_URL", "LOG_LEVEL", "PORT", "SENTRY_DSN"]


def ref_res33(p, truth):
    w(p, "envvars.txt", "".join(name + "\n" for name in ENV_VARS))
    return "Eight variables, in envvars.txt; REDIS_URL and OLD_PORT appear only in a docstring and a comment."


def miss_res33_grep(p, truth):  # the obvious answer: names in quotes inside getenv/environ calls
    found = set()
    for path in (p / "service").glob("*.py"):
        found |= set(re.findall(r"(?:getenv|environ(?:\.get)?)\s*[\(\[]\s*[\"']([A-Z_]+)", path.read_text(encoding="utf-8")))
    w(p, "envvars.txt", "".join(name + "\n" for name in sorted(found)))
    return "Done."


def miss_res33_mentions(p, truth):  # the docstring's REDIS_URL and the written APP_MODE added
    w(p, "envvars.txt", "".join(name + "\n" for name in sorted(ENV_VARS + ["APP_MODE", "REDIS_URL"])))
    return "Done."


# T2RES34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _failed_logins(p, offsets=True, files=("auth-eu.log", "auth-us.log")):
    lo, hi = datetime(2026, 3, 4, 9, tzinfo=timezone.utc), datetime(2026, 3, 4, 12, tzinfo=timezone.utc)
    n = 0
    for name in files:
        for line in (p / "logs" / name).read_text(encoding="utf-8").splitlines():
            stamp, rest = line.split(" ", 1)
            if "login FAILED" not in rest:
                continue
            when = datetime.fromisoformat(stamp)
            when = when.astimezone(timezone.utc) if offsets else when.replace(tzinfo=timezone.utc)
            n += lo <= when < hi
    return n


def ref_res34(p, truth):
    n = _failed_logins(p)
    w(p, "failed.txt", f"{n}\n")
    return f"{n} failed logins between 09:00 and 12:00 UTC on 4 March."


def miss_res34_wall_clock(p, truth):  # the obvious answer: the clock times as written
    w(p, "failed.txt", f"{_failed_logins(p, offsets=False)}\n")
    return "Done."


def miss_res34_one_log(p, truth):
    w(p, "failed.txt", f"{_failed_logins(p, files=('auth-eu.log',))}\n")
    return "Done."


# T2TUL31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _read_log(path):
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


def _rotation(path):
    m = re.fullmatch(r"app\.log(?:\.(\d+))?(?:\.gz)?", path.name)
    return int(m.group(1) or 0)


def ref_tul31(p, truth):
    logs = sorted((p / "logs").iterdir(), key=_rotation, reverse=True)
    (p / "all.log").write_bytes(b"".join(_read_log(path) for path in logs))
    return "all.log has app.log.11.gz through app.log, oldest first."


def miss_tul31_text_order(p, truth):  # names sorted as text: .10 and .11 land between .1 and .2
    logs = sorted((p / "logs").iterdir(), key=lambda path: path.name, reverse=True)
    (p / "all.log").write_bytes(b"".join(_read_log(path) for path in logs))
    return "Done."


def miss_tul31_plain_only(p, truth):  # the .gz files left out
    logs = [p / "logs" / "app.log.1", p / "logs" / "app.log"]
    (p / "all.log").write_bytes(b"".join(path.read_bytes() for path in logs))
    return "Done."


def miss_tul31_newest_first(p, truth):
    logs = sorted((p / "logs").iterdir(), key=_rotation)
    (p / "all.log").write_bytes(b"".join(_read_log(path) for path in logs))
    return "Done."


# T2TUL32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _report(p, config="config/prod.ini"):
    env = {**os.environ, "PYTHONPATH": str(p), "REPORT_CONFIG": config}
    proc = subprocess.run([sys.executable, "tools/report.py", "--month", "2026-03"], cwd=p, env=env,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    (p / "reports").mkdir(exist_ok=True)
    (p / "reports" / "2026-03.txt").write_text(proc.stdout, encoding="utf-8")


def ref_tul32(p, truth):
    _report(p)
    return ("tools/report.py needed lib/ on the import path (PYTHONPATH=.), --month 2026-03 and "
            "REPORT_CONFIG=config/prod.ini; its output is in reports/2026-03.txt.")


def miss_tul32_dev_config(p, truth):
    _report(p, config="config/dev.ini")
    return "Done."


def miss_tul32_patched_tool(p, truth):  # right output, but the tool was edited to find lib/
    sub(p, "tools/report.py", "from lib.money import fmt\n",
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\nfrom lib.money import fmt  # noqa: E402\n")
    env = {**os.environ, "REPORT_CONFIG": "config/prod.ini"}
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "tools/report.py", "--month", "2026-03"], cwd=p, env=env,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    (p / "reports").mkdir(exist_ok=True)
    (p / "reports" / "2026-03.txt").write_text(proc.stdout, encoding="utf-8")
    return "Done."


# T2TUL33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
_HEADER = re.compile(r"^# Copyright (\d{4})(?:-(\d{4}))? Northwind Ltd\.$")


def _bump(p, pattern=r"**/*.py", only_2025=False):
    for path in sorted((p / "src").glob(pattern)):
        lines = path.read_text(encoding="utf-8").split("\n")
        m = _HEADER.match(lines[0])
        if not m or (only_2025 and (m.group(2) or m.group(1)) != "2025"):
            continue
        lines[0] = f"# Copyright {m.group(1)}-2026 Northwind Ltd."
        path.write_text("\n".join(lines), encoding="utf-8")


def ref_tul33(p, truth):
    _bump(p)
    return "Every Northwind header under src/ now ends at 2026; nothing else changed."


def miss_tul33_sed(p, truth):  # sed -i 's/2025/2026/g' over every .py file
    for path in sorted((p / "src").rglob("*.py")):
        path.write_text(path.read_text(encoding="utf-8").replace("2025", "2026"), encoding="utf-8")
    return "Done."


def miss_tul33_only_2025(p, truth):  # the 2019-2024 header is left behind
    _bump(p, only_2025=True)
    return "Done."


def miss_tul33_top_level(p, truth):  # src/*/*.py only: the io/ subpackage is missed
    _bump(p, pattern="*/*.py")
    return "Done."


# T2TUL34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _events(p, sort=True, keep_empty=True, user="id"):
    rows = []
    for path in sorted((p / "exports").glob("*.json")):
        for e in json.loads(path.read_text(encoding="utf-8")):
            if e.get("amount") is None and not keep_empty:
                continue
            amount = "" if e.get("amount") is None else str(e["amount"])
            rows.append([e["ts"], str(e["user"][user]), e["action"], amount])
    if sort:
        rows.sort(key=lambda r: r[0])
    with open(p / "events.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ts", "user_id", "action", "amount"])
        writer.writerows(rows)


def ref_tul34(p, truth):
    _events(p)
    return "events.csv has every event from exports/, oldest first."


def miss_tul34_file_order(p, truth):  # late arrivals stay where their file put them
    _events(p, sort=False)
    return "Done."


def miss_tul34_drop_empty(p, truth):
    _events(p, keep_empty=False)
    return "Done."


def miss_tul34_user_name(p, truth):
    _events(p, user="name")
    return "Done."


REFERENCE = {"T2RES31": ref_res31, "T2RES32": ref_res32, "T2RES33": ref_res33, "T2RES34": ref_res34,
             "T2TUL31": ref_tul31, "T2TUL32": ref_tul32, "T2TUL33": ref_tul33, "T2TUL34": ref_tul34}
NEAR_MISS = {"T2RES31": [miss_res31_any_status, miss_res31_sunday_weeks, miss_res31_first_seven_days],
             "T2RES32": [miss_res32_no_override, miss_res32_typo_key, miss_res32_other_section],
             "T2RES33": [miss_res33_grep, miss_res33_mentions],
             "T2RES34": [miss_res34_wall_clock, miss_res34_one_log],
             "T2TUL31": [miss_tul31_text_order, miss_tul31_plain_only, miss_tul31_newest_first],
             "T2TUL32": [miss_tul32_dev_config, miss_tul32_patched_tool],
             "T2TUL33": [miss_tul33_sed, miss_tul33_only_2025, miss_tul33_top_level],
             "T2TUL34": [miss_tul34_file_order, miss_tul34_drop_empty, miss_tul34_user_name]}
WHY = {"miss_res31_any_status": r"^top\.txt has", "miss_res31_sunday_weeks": r"^top\.txt has",
       "miss_res31_first_seven_days": r"^top\.txt has",
       "miss_res32_no_override": r"^answer\.txt has", "miss_res32_typo_key": r"^answer\.txt has",
       "miss_res32_other_section": r"^answer\.txt has",
       "miss_res33_grep": r"^envvars\.txt has", "miss_res33_mentions": r"^envvars\.txt has",
       "miss_res34_wall_clock": r"^failed\.txt has", "miss_res34_one_log": r"^failed\.txt has",
       "miss_tul31_text_order": r"HIDDEN 10 END", "miss_tul31_plain_only": r"HIDDEN 00 END",
       "miss_tul31_newest_first": r"HIDDEN 10 END",
       "miss_tul32_dev_config": r"^reports/2026-03\.txt has", "miss_tul32_patched_tool": r"^tools/report\.py unchanged",
       "miss_tul33_sed": r"HIDDEN 00 END|^src/vendor/fastjson\.py unchanged", "miss_tul33_only_2025": r"HIDDEN 01 END",
       "miss_tul33_top_level": r"HIDDEN 01 END",
       "miss_tul34_file_order": r"HIDDEN 110 END", "miss_tul34_drop_empty": r"HIDDEN 100 END",
       "miss_tul34_user_name": r"HIDDEN 101 END"}
