"""EchoBench v2, tier 2 (medium), batch 4: research and tool-use across a few files, with a trap or two.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import random
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .spec import Step, Task, hidden, w

TIER_REASON = {
    "T2RES31": "a three-file join with two traps the prompt names only by their rule (approved only, ISO weeks)",
    "T2RES32": "four layered config files and a README of merge rules; three plausible wrong values on the way",
    "T2RES33": "reading code across five modules: an alias, an indirect constant, a loop, a write and a docstring "
               "that lies; grep alone gets it wrong",
    "T2RES34": "two logs in two UTC offsets and a half-open window; reading the clock times as written is wrong",
    "T2TUL31": "twelve rotated logs, ten gzipped, whose names sort wrong as text",
    "T2TUL32": "a tool that fails three ways in turn (import path, missing flag, missing variable); the fix is the "
               "environment, not the code",
    "T2TUL33": "a bulk edit of one line in nine files over two levels, with look-alike years that must not change",
    "T2TUL34": "merge seven JSON files to CSV: late arrivals, missing amounts and a nested id",
}


def _csv(header: list[str], rows: list[list[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


# T2RES31: the department with the most approved hours in ISO week 10; rejected rows and Sunday weeks are traps.
_DEPTS = [("D1", "Logistics"), ("D2", "Support"), ("D3", "Finance"), ("D4", "Sales"), ("D5", "Research"),
          ("D6", "Facilities")]


def _res31_top(rows: list[list[str]], dept_of: dict[str, str], keep) -> str:
    totals: dict[str, float] = defaultdict(float)
    for emp, day, hours, status in rows:
        if keep(date.fromisoformat(day), status):
            totals[dept_of[emp]] += float(hours)
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    assert ranked[0][1] > ranked[1][1]
    return f"{ranked[0][0]},{ranked[0][1]:.1f}"


def setup_res31(p: Path) -> dict[str, Any]:
    rng = random.Random("t2res31")
    names = dict(_DEPTS)
    employees = [[f"E{n:03d}", f"employee {n}", rng.choice(_DEPTS)[0]] for n in range(1, 37)]
    rows = []
    day = date(2026, 2, 23)
    while day <= date(2026, 3, 15):
        for emp, _, _ in employees:
            if day.weekday() < 5 or rng.random() < 0.12:
                status = rng.choices(["approved", "rejected", "pending"], [86, 9, 5])[0]
                rows.append([emp, day.isoformat(), rng.choice(["4.0", "6.0", "7.5", "8.0", "8.5", "9.0"]), status])
        day += timedelta(days=1)
    dept_of = {e[0]: names[e[2]] for e in employees}
    right = _res31_top(rows, dept_of, lambda d, s: s == "approved" and d.isocalendar()[:2] == (2026, 10))
    wrong = {_res31_top(rows, dept_of, lambda d, s: d.isocalendar()[:2] == (2026, 10)),
             _res31_top(rows, dept_of, lambda d, s: s == "approved" and d.strftime("%U") == "10"),
             _res31_top(rows, dept_of, lambda d, s: s == "approved" and date(2026, 3, 1) <= d <= date(2026, 3, 7))}
    assert right not in wrong, (right, wrong)
    w(p, "departments.csv", _csv(["id", "name"], [list(d) for d in _DEPTS]))
    w(p, "employees.csv", _csv(["id", "name", "department_id"], employees))
    w(p, "timesheets.csv", _csv(["employee_id", "date", "hours", "status"], rows))
    w(p, "README.md", "# Timesheet export\n\nOne row per employee per day worked. `status` is approved, rejected or "
      "pending; only approved hours are paid or reported.\n")
    return {"files": {"top.txt": [right]}, "unchanged": ["departments.csv", "employees.csv", "timesheets.csv"]}


# T2RES32 (held out): an effective config value through an extends chain, an override file, a typo and a section.
_CONFIG = {
    "config/base.ini": "[pool]\nmax_connections = 50\ntimeout_s = 30\n\n[replica_pool]\nmax_connections = 20\n",
    "config/profiles/eu.ini": "[profile]\nextends = base\nregion = eu-central-1\n\n[pool]\nmax_connections = 80\n",
    "config/profiles/eu-west.ini": "[profile]\nextends = eu\nregion = eu-west-1\n\n[pool]\n"
                                   "# max_connections = 200   (tried in the March load test, reverted)\n"
                                   "timeout_s = 20\nmax_conections = 300\n",
    "config/profiles/us.ini": "[profile]\nextends = base\nregion = us-east-1\n\n[pool]\nmax_connections = 150\n",
    "config/overrides/eu.ini": "# Emergency cap for the eu profile only.\n[pool]\nmax_connections = 999\n",
    "config/overrides/eu-west.ini": "[replica_pool]\nmax_connections = 400\n\n[pool]\nmax_connections = 120\n",
    "config/README.md": "# How a profile's settings are put together\n\n"
                        "1. Every profile file in `profiles/` names its parent in `[profile] extends`: another "
                        "profile, or `base` (`base.ini`). Start from the parent's settings, recursively, and let the "
                        "profile's own values win.\n"
                        "2. Then, if `overrides/<profile>.ini` exists for the profile being loaded, its values win "
                        "over everything. Only the override file of that exact profile is applied, not those of the "
                        "profiles it extends.\n"
                        "3. Lines starting with `#` are comments. Keys must match exactly; any other key is ignored "
                        "(the loader logs a warning).\n",
}


def setup_res32(p: Path) -> dict[str, Any]:
    for name, text in _CONFIG.items():
        w(p, name, text)
    return {"files": {"answer.txt": ["120"]}, "unchanged": sorted(_CONFIG)}


# T2RES33: environment variables the code reads; an alias, an indirect name, a loop, a write and a docstring.
_SERVICE = {
    "service/__init__.py": "",
    "service/config.py": '"""Settings for the service, read once at import.\n\n'
                         'Set REDIS_URL to point the cache at a Redis server.\n"""\n'
                         "import os\nfrom os import environ as env\n\n_SENTRY_KEY = \"SENTRY_DSN\"\n\n"
                         "DATABASE_URL = os.environ[\"DATABASE_URL\"]\n"
                         "LOG_LEVEL = os.environ.get(\"LOG_LEVEL\", \"info\")\n"
                         "PORT = int(env.get(\"PORT\", \"8000\"))\n"
                         "# PORT = int(os.getenv(\"OLD_PORT\", \"8000\"))  (before the move to PORT)\n"
                         "SENTRY_DSN = os.getenv(_SENTRY_KEY)\n\n\n"
                         "def cache_url():\n    \"\"\"Where the cache lives (called REDIS_URL in older docs).\"\"\"\n"
                         "    return os.getenv(\"CACHE_URL\", \"memory://\")\n",
    "service/cache.py": "import os\n\nfrom .config import cache_url\n\nTTL = int(os.getenv(\"CACHE_TTL\", \"60\"))\n\n\n"
                        "def connect():\n    return {\"url\": cache_url(), \"ttl\": TTL}\n",
    "service/cloud.py": "import os\n\nAWS_SETTINGS = (\"AWS_REGION\", \"AWS_PROFILE\")\n\n\n"
                        "def aws_settings():\n    return {name: os.environ.get(name) for name in AWS_SETTINGS}\n",
    "service/cli.py": "import os\nimport sys\n\n\ndef main(argv=None):\n"
                      "    os.environ[\"APP_MODE\"] = \"cli\"  # tells child processes they run under the CLI\n"
                      "    argv = sys.argv[1:] if argv is None else argv\n"
                      "    if not argv:\n        print(\"usage: service serve|migrate\", file=sys.stderr)\n"
                      "        return 2\n    return 0\n",
}


def setup_res33(p: Path) -> dict[str, Any]:
    for name, text in _SERVICE.items():
        w(p, name, text)
    w(p, "tests/test_config.py", "def test_database_url(monkeypatch):\n"
      "    monkeypatch.setenv(\"DATABASE_URL\", \"sqlite://\")\n    monkeypatch.setenv(\"TEST_ONLY_FLAG\", \"1\")\n"
      "    import service.config\n    assert service.config.DATABASE_URL\n")
    w(p, "docs/DEPLOY.md", "# Deploying\n\nSet DATABASE_URL, REDIS_URL and SECRET_KEY before you start the service.\n")
    answer = ["AWS_PROFILE", "AWS_REGION", "CACHE_TTL", "CACHE_URL", "DATABASE_URL", "LOG_LEVEL", "PORT", "SENTRY_DSN"]
    return {"files": {"envvars.txt": answer}, "unchanged": sorted(n for n in _SERVICE if n.endswith(".py"))}


# T2RES34: failed logins in a UTC window, from logs written in two offsets; two events sit on the edges.
def setup_res34(p: Path) -> dict[str, Any]:
    rng = random.Random("t2res34")
    users = ["ana", "ben", "cara", "dev", "eli", "fay", "gus", "hana"]
    start = datetime(2026, 3, 3, 20, tzinfo=timezone.utc)
    zones = {"auth-eu.log": timezone(timedelta(hours=1)), "auth-us.log": timezone(timedelta(hours=-5))}
    events: dict[str, list[tuple[datetime, str]]] = {name: [] for name in zones}
    for name in zones:
        for _ in range(170):
            when = start + timedelta(seconds=rng.randrange(32 * 3600))
            result = "FAILED" if rng.random() < 0.3 else "ok"
            events[name].append((when, f"sshd: login {result} user={rng.choice(users)} from=198.51.100.{rng.randint(2, 250)}"))
    events["auth-eu.log"].append((datetime(2026, 3, 4, 9, tzinfo=timezone.utc), "sshd: login FAILED user=root from=192.0.2.9"))
    events["auth-us.log"].append((datetime(2026, 3, 4, 12, tzinfo=timezone.utc), "sshd: login FAILED user=root from=192.0.2.9"))
    lo, hi = datetime(2026, 3, 4, 9, tzinfo=timezone.utc), datetime(2026, 3, 4, 12, tzinfo=timezone.utc)

    def count(names, wall=False):
        n = 0
        for name in names:
            for when, text in events[name]:
                shown = when.astimezone(zones[name]).replace(tzinfo=timezone.utc) if wall else when
                n += "FAILED" in text and lo <= shown < hi
        return n
    right = count(zones)
    # Reading the clock times as written, or one log only, changes the count; so would counting 12:00:00 itself.
    assert right not in {count(zones, wall=True), count(["auth-eu.log"])}
    assert any("FAILED" in text and when == hi for name in zones for when, text in events[name])
    for name, zone in zones.items():
        lines = [f"{when.astimezone(zone).isoformat()} {text}" for when, text in sorted(events[name])]
        w(p, f"logs/{name}", "\n".join(lines) + "\n")
    return {"files": {"failed.txt": [str(right)]}, "unchanged": [f"logs/{name}" for name in zones]}


# T2TUL31: rotated logs into one file, oldest first; ten are gzipped and their names sort wrong as text.
def setup_tul31(p: Path) -> dict[str, Any]:
    rng = random.Random("t2tul31")
    stamp = datetime(2026, 2, 20, 6, 0, 0)
    chunks = []
    for _ in range(12):  # oldest first: app.log.11.gz ... app.log
        lines = []
        for _ in range(18):
            stamp += timedelta(seconds=rng.randint(20, 900))
            lines.append(f"{stamp:%Y-%m-%d %H:%M:%S} {rng.choice(['INFO', 'INFO', 'WARN', 'ERROR'])} "
                         f"worker-{rng.randint(1, 4)} {rng.choice(['job done', 'retrying', 'queue empty', 'cache miss'])}")
        chunks.append(("\n".join(lines) + "\n").encode("utf-8"))
    (p / "logs").mkdir(exist_ok=True)
    for n, data in zip(range(11, -1, -1), chunks):
        if n == 0:
            (p / "logs" / "app.log").write_bytes(data)
        elif n == 1:
            (p / "logs" / "app.log.1").write_bytes(data)
        else:
            (p / "logs" / f"app.log.{n}.gz").write_bytes(gzip.compress(data, mtime=0))
    whole = b"".join(chunks)
    digest = hashlib.sha256(whole).hexdigest()
    lines = sorted(whole.decode().splitlines())
    check = hidden(f"import hashlib\ndata = open('all.log', 'rb').read()\n"
                   f"check(lambda: sorted(data.decode().splitlines()) == {lines!r})\n"
                   f"check(lambda: hashlib.sha256(data).hexdigest() == '{digest}')\n", 2)
    names = ["logs/app.log", "logs/app.log.1"] + [f"logs/app.log.{n}.gz" for n in range(2, 12)]
    return {"unchanged": names, "cli_checks": [check]}


# T2TUL32 (held out): run a report tool that fails three ways in turn; the fix is the environment, not the code.
_REPORT = '''"""Monthly sales report.

usage: python3 tools/report.py --month YYYY-MM   (REPORT_CONFIG must name a config file from config/)
"""
import argparse
import configparser
import csv
import os
import sys
from collections import defaultdict
from pathlib import Path

from lib.money import fmt


def main():
    parser = argparse.ArgumentParser(description="Monthly sales report.")
    parser.add_argument("--month", required=True, help="the month to report, YYYY-MM")
    args = parser.parse_args()
    path = os.environ.get("REPORT_CONFIG")
    if not path:
        sys.exit("error: set REPORT_CONFIG to the config file to use (they are in config/)")
    config = configparser.ConfigParser()
    if not config.read(path):
        sys.exit(f"error: can't read config {path}")
    section = config["report"]
    source = Path(section["data_dir"]) / f"sales-{args.month}.csv"
    totals = defaultdict(int)
    with open(source, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            totals[row["region"]] += int(row["cents"])
    print(f"Sales {args.month} ({section['name']})")
    for region in sorted(totals):
        print(f"{region:<8}{fmt(totals[region], section['currency']):>16}")
    print(f"{'total':<8}{fmt(sum(totals.values()), section['currency']):>16}")


if __name__ == "__main__":
    main()
'''


def setup_tul32(p: Path) -> dict[str, Any]:
    rng = random.Random("t2tul32")
    w(p, "lib/__init__.py", "")
    w(p, "lib/money.py", "def fmt(cents, currency):\n    \"\"\"12345 -> '123.45 EUR', with thousands separators.\"\"\"\n"
      "    return f\"{cents // 100:,}.{cents % 100:02d} {currency}\"\n")
    w(p, "tools/report.py", _REPORT)
    w(p, "config/dev.ini", "[report]\nname = development\ndata_dir = data/sample\ncurrency = EUR\n")
    w(p, "config/prod.ini", "[report]\nname = production\ndata_dir = data/live\ncurrency = EUR\n")
    data: dict[str, list[list[Any]]] = {}
    for name, n in (("data/sample/sales-2026-03.csv", 12), ("data/live/sales-2026-02.csv", 80),
                    ("data/live/sales-2026-03.csv", 90)):
        data[name] = [[f"S{rng.randint(10000, 99999)}", rng.choice(["north", "south", "east", "west"]),
                       rng.randint(500, 250000)] for _ in range(n)]
        w(p, name, _csv(["sale", "region", "cents"], data[name]))
    totals: dict[str, int] = defaultdict(int)
    for _, region, cents in data["data/live/sales-2026-03.csv"]:
        totals[region] += cents

    def fmt(cents: int) -> str:
        return f"{cents // 100:,}.{cents % 100:02d} EUR"
    expected = ["Sales 2026-03 (production)"] + [f"{r:<8}{fmt(totals[r]):>16}".strip() for r in sorted(totals)] + \
               [f"{'total':<8}{fmt(sum(totals.values())):>16}".strip()]
    w(p, "README.md", "# Sales tools\n\nReports are kept in reports/, one file per month.\n")
    return {"files": {"reports/2026-03.txt": expected},
            "unchanged": ["tools/report.py", "lib/money.py", "config/dev.ini", "config/prod.ini", *sorted(data)]}


# T2TUL33: copyright headers end at 2026 in nine files over two levels; other 2025s and another company's stay.
_SRC = {
    "src/northwind/__init__.py": "# Copyright 2025 Northwind Ltd.\n\"\"\"Northwind billing.\"\"\"\n",
    "src/northwind/fiscal.py": "# Copyright 2023-2025 Northwind Ltd.\n\nFISCAL_YEAR = 2025\nSTART = \"2025-01-01\"\n"
                               "END = \"2025-12-31\"\n",
    "src/northwind/report.py": "# Copyright 2025 Northwind Ltd.\n\n# Figures for 2025 are provisional until the audit.\n"
                               "def title(year=2025):\n    return f\"Annual report {year}\"\n",
    "src/northwind/legacy.py": "# Copyright 2019-2024 Northwind Ltd.\n\ndef old_rate():\n    return 0.19  # rate until 2024\n",
    "src/northwind/io/__init__.py": "# Copyright 2025 Northwind Ltd.\n",
    "src/northwind/io/csvio.py": "# Copyright 2024-2025 Northwind Ltd.\nimport csv\n\n\ndef read(path):\n"
                                 "    with open(path, newline=\"\") as handle:\n        return list(csv.reader(handle))\n",
    "src/northwind/io/archive.py": "# Copyright 2025 Northwind Ltd.\n\nARCHIVE_FROM = 2015\nARCHIVE_TO = 2025\n",
    "src/tools/__init__.py": "# Copyright 2021 Northwind Ltd.\n",
    "src/tools/migrate.py": "# Copyright 2025 Northwind Ltd.\n\nMIGRATION = \"2025_11_add_index\"\n",
}
_OTHER = {"src/vendor/fastjson.py": "# Copyright 2025 Fastjson Authors. MIT License.\n\ndef dumps(obj):\n    return repr(obj)\n",
          "src/northwind/data/holidays.json": "{\"2025\": [\"2025-12-25\", \"2025-12-26\"]}\n",
          "src/README.md": "# Copyright 2025 Northwind Ltd.\n\nSource of the billing service.\n"}


def setup_tul33(p: Path) -> dict[str, Any]:
    for name, text in {**_SRC, **_OTHER}.items():
        w(p, name, text)
    expected = {}
    for name, text in _SRC.items():
        first, rest = text.split("\n", 1)
        m = re.match(r"# Copyright (\d{4})(?:-\d{4})? Northwind Ltd\.$", first)
        expected[name] = (f"# Copyright {m.group(1)}-2026 Northwind Ltd.", rest)
    check = hidden(f"EXP = {expected!r}\n"
                   "text = {name: open(name, encoding='utf-8').read() for name in EXP}\n"
                   "check(lambda: all(text[n].split('\\n', 1)[0] == EXP[n][0] for n in EXP))\n"
                   "check(lambda: all(text[n].split('\\n', 1)[1] == EXP[n][1] for n in EXP))\n", 2)
    return {"unchanged": sorted(_OTHER), "cli_checks": [check]}


# T2TUL34: seven JSON exports to one CSV: late arrivals, missing amounts and a nested user id.
def setup_tul34(p: Path) -> dict[str, Any]:
    rng = random.Random("t2tul34")
    users = {n: name for n, name in zip(rng.sample(range(10, 99), 8), ["ana", "ben", "cara", "dev", "eli", "fay", "gus", "hana"])}
    seconds = sorted(rng.sample(range(7 * 86400), 84))
    events = []
    for s in seconds:
        uid = rng.choice(sorted(users))
        action = rng.choice(["view", "view", "purchase", "refund", "login"])
        event = {"ts": f"{datetime(2026, 3, 1) + timedelta(seconds=s):%Y-%m-%dT%H:%M:%S}Z",
                 "user": {"id": uid, "name": users[uid]}, "action": action}
        if action in ("purchase", "refund"):
            event["amount"] = rng.choice([4.5, 12.5, 19.99, 100, 7.25, 250])
        elif rng.random() < 0.3:
            event["amount"] = None
        events.append(event)
    files: dict[str, list] = defaultdict(list)
    for n, event in enumerate(events):
        day = event["ts"][:10]
        late = event["ts"][11:13] >= "21" and n % 3 == 0 and day < "2026-03-07"  # arrived in the next day's export
        if late:
            day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        files[day].append(event)
    for day, items in sorted(files.items()):
        w(p, f"exports/{day}.json", json.dumps(items, indent=1) + "\n")
    expected = [[e["ts"], str(e["user"]["id"]), e["action"], "" if e.get("amount") is None else float(e["amount"])]
                for e in events]
    assert any(e["ts"][:10] != day for day, items in files.items() for e in items)
    check = hidden(f"import csv\nEXP = {expected!r}\n"
                   "rows = list(csv.reader(open('events.csv', encoding='utf-8', newline='')))\n"
                   "def norm(r):\n    return [r[0], r[1], r[2], float(r[3]) if r[3].strip() else '']\n"
                   "check(lambda: rows[0] == ['ts', 'user_id', 'action', 'amount'])\n"
                   "check(lambda: sorted(map(norm, rows[1:]), key=repr) == sorted(EXP, key=repr))\n"
                   "check(lambda: [r[0] for r in rows[1:]] == [e[0] for e in EXP])\n", 3)
    return {"unchanged": [f"exports/{day}.json" for day in sorted(files)], "cli_checks": [check]}


TASKS = [
    Task("T2RES31", 2, "research", "The department with the most approved hours in a week", (Step(
        "Using timesheets.csv, employees.csv and departments.csv: which department logged the most approved hours "
        "in ISO week 10 of 2026? Write it to top.txt as `department,hours`, with the hours to one decimal (like "
        "`Sales,12.5`)."),), setup_res31, ideal_calls=4),
    Task("T2RES32", 2, "research", "An effective setting through layered config files", (Step(
        "What is the effective `max_connections` in the `[pool]` section for the eu-west profile? The files are in "
        "config/, and config/README.md explains how they combine. Write just the number to answer.txt."),),
         setup_res32, ideal_calls=4, heldout=True),
    Task("T2RES33", 2, "research", "Which environment variables the code reads", (Step(
        "Which environment variables does the code in service/ read? Count only variables the code actually reads "
        "when it runs, not names that only appear in comments, docstrings, docs or tests. Write them to "
        "envvars.txt, one per line, sorted."),), setup_res33, ideal_calls=5),
    Task("T2RES34", 2, "research", "Failed logins in a UTC window across two time zones", (Step(
        "How many failed logins were there on 4 March 2026 from 09:00 UTC up to, but not including, 12:00 UTC? "
        "Count both logs in logs/. Write only the number to failed.txt."),), setup_res34, ideal_calls=4),
    Task("T2TUL31", 2, "tool-use", "Join rotated logs, oldest first", (Step(
        "Combine logs/app.log and all its rotated copies in logs/ (some are gzipped) into one file, all.log, with "
        "the oldest lines first. Keep every line exactly as it is, and leave logs/ as it is."),), setup_tul31,
         ideal_calls=4),
    Task("T2TUL32", 2, "tool-use", "Run a report tool that needs its environment set up", (Step(
        "Produce the March 2026 sales report with tools/report.py using the production config, and save exactly "
        "what it prints to reports/2026-03.txt. Don't change the code, the config or the data: lib/, tools/, "
        "config/ and data/ stay as they are."),), setup_tul32, ideal_calls=6, heldout=True),
    Task("T2TUL33", 2, "tool-use", "Copyright headers for the new year", (Step(
        "Update our copyright headers for 2026. Every .py file under src/ (subfolders too) starts with a header "
        "like `# Copyright 2025 Northwind Ltd.` or `# Copyright 2023-2025 Northwind Ltd.`. Make each Northwind "
        "header end its years at 2026: a single year Y becomes `Y-2026`, and a range `A-B` becomes `A-2026`. "
        "Headers of other companies stay as they are. Change nothing else."),), setup_tul33, ideal_calls=4),
    Task("T2TUL34", 2, "tool-use", "Merge JSON exports into one CSV", (Step(
        "Merge every file in exports/ into events.csv with the header `ts,user_id,action,amount` and one row per "
        "event, sorted by ts, oldest first. user_id is the user's id, and amount is left empty when an event has "
        "none. Leave exports/ as it is."),), setup_tul34, ideal_calls=4),
]
