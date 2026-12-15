"""EchoBench v2, tier 2 (medium), batch 3: long conversations and planning.

Long tasks are three-turn conversations over a small program or two modules, where a later turn changes a rule of an
earlier one and the earlier features must survive the change; hidden data the agent never sees decides. Planning
tasks have one objective with a checkable optimum, and the hidden checks find that optimum with their own solver.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import datetime as dt
import functools
import gzip
import json
import random
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w

_READ = "def text(name):\n    try:\n        return open(name, encoding='utf-8').read()\n    except OSError:\n        return ''\n"

TIER_REASON = {
    "T2LNG21": "A small CLI whose weights and homework rule change on turn 3; the blank-cell and exact-average edge "
               "cases and keeping --min through a rewrite need care, not depth.",
    "T2LNG22": "A rename across three modules, then a parameter and a deprecated alias; the traps are an "
               "attribute-style call the rename misses and two callers that need the old behaviour.",
    "T2LNG23": "A log counter extended twice: gzip, an alias level and a time window measured from the newest line "
               "across all files, inclusive; each is stated, but three are easy to get subtly wrong.",
    "T2LNG24": "Exact money totals from a CSV over three turns: currency conversion, refunds moved out and rounding "
               "once per sum; a per-line rounding is plausible and wrong by a cent.",
    "T2PLN21": "Cheapest travel passes for 15 days: a short DP or careful search; the obvious greedy is 5 euros off.",
    "T2PLN22": "Critical path with lags: one pass over a 11-task graph, but the lag moves the critical chain.",
    "T2PLN23": "Ten boxes into the fewest van trips: first-fit needs 4, the optimum is 3 at 297 of 300 kg.",
    "T2PLN24": "One hall, eleven requests: weighted interval scheduling; three natural greedy rules all fall short.",
}


# Long tasks are judged on their final state (docs/echobench-v2.md). For every turn, the hidden-check bits
# (1-based) or exact files that still hold that turn's requirement at the end; tests/test_echobench_v2_b3.py
# checks the map and that a near miss breaking an earlier turn's requirement is caught.
TURN_CHECKS = {"T2LNG21": {1: [1, 2], 2: [3, 5], 3: [1, 2, 4]}, "T2LNG22": {1: [3, 5, 6], 2: [1, 2, 3], 3: [4, 5]},
               "T2LNG23": {1: [1], 2: [2, 5], 3: [3, 4]},
               "T2LNG24": {1: ["totals.csv"], 2: ["totals.csv"], 3: ["totals.csv", "refunds.csv"]}}


# T2LNG21: a gradebook whose weights and homework rule change on turn 3; hidden files carry blanks and a boundary.
_SCORES = ("name,hw1,hw2,hw3,midterm,final\nAda,95,88,92,90,94\nBram,70,82,75,68,71\nChen,88,91,60,85,89\n"
           "Dara,55,62,70,58,64\nEli,100,97,99,93,96\nFen,78,85,80,79,83\n")
_SCORES_BLANKS = ("name,hw1,hw2,hw3,midterm,final\nHana,92,95,93,,90\nGus,80,,90,85,88\nIvo,70,,,79,82\n"
                  "Jo,85.5,90,77,91.5,88\nKai,60,65,58,62,59.5\nLin,99,100,98,97,99\n")
_SCORES_EDGE = "name,hw1,hw2,hw3,midterm,final\nOla,80,85,82,84,86\nMax,90,88,90,89.85,90\nNed,95,96,97,94,98\n"


def _grades(csv_text: str, minimum: str = "") -> str:
    rows = [line.split(",") for line in csv_text.strip().splitlines()[1:]]
    out = []
    for name, *cells in sorted(rows):
        v = [Fraction(c) if c else Fraction(0) for c in cells]
        hw = sum(sorted(v[:3])[1:]) / 2
        avg = hw / 4 + v[3] / 4 + v[4] / 2
        assert (avg * 10) % 1 != Fraction(1, 2) and all(abs(avg - f) > Fraction(1, 1000) for f in (60, 70, 80, 90))
        grade = next(g for f, g in ((90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")) if avg >= f)
        shown = Decimal(avg.numerator) / Decimal(avg.denominator)
        if not minimum or grade <= minimum:
            out.append(f"{name} {shown.quantize(Decimal('0.1'), ROUND_HALF_UP)} {grade}")
    return "\n".join(out)


def setup_lng21(p: Path) -> dict[str, Any]:
    w(p, "scores.csv", _SCORES)
    edge = _grades(_SCORES_EDGE)
    assert "Max 90.0 B" in edge
    body = r'''
open('h.csv', 'w').write(@BLANKS@)
open('e.csv', 'w').write(@EDGE@)
out = lambda *a: run('grades.py', *a).stdout.strip().replace('\r', '')
check(lambda: out('scores.csv') == @V@)
check(lambda: out('h.csv') == @H@)
check(lambda: out('h.csv', '--min', 'B') == @HB@)
check(lambda: out('e.csv') == @E@)
check(lambda: out('e.csv', '--min', 'A') == @EA@)
'''
    for key, value in {"@BLANKS@": _SCORES_BLANKS, "@EDGE@": _SCORES_EDGE, "@V@": _grades(_SCORES),
                       "@H@": _grades(_SCORES_BLANKS), "@HB@": _grades(_SCORES_BLANKS, "B"), "@E@": edge,
                       "@EA@": _grades(_SCORES_EDGE, "A")}.items():
        body = body.replace(key, repr(value))
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["scores.csv"], "cli_checks": [hidden(body, 5)]}


# T2LNG22: rename across modules, then a new parameter, then a deprecated alias with the old behaviour.
_CRM = {
    "crm/__init__.py": "",
    "crm/store.py": 'def sample_store():\n    """A small in-memory store: user id -> record."""\n'
                    '    return {1: {"id": 1, "name": "Ada", "active": True},\n'
                    '            2: {"id": 2, "name": "Bo", "active": False},\n'
                    '            3: {"id": 3, "name": "Cy", "active": True}}\n',
    "crm/users.py": 'def get_usr(store, user_id):\n    """The user with this id, or None."""\n'
                    '    return store.get(user_id)\n',
    "crm/reports.py": 'from .users import get_usr\n\n\ndef count_known(store, ids):\n'
                      '    """How many of these ids belong to a user we know, active or not."""\n'
                      '    return sum(1 for i in ids if get_usr(store, i) is not None)\n',
    "crm/api.py": 'from crm import users\n\n\ndef handle_get(store, user_id):\n'
                  '    user = users.get_usr(store, user_id)\n    if user is None:\n'
                  '        return 404, {"error": "not found"}\n    return 200, {"id": user["id"], "name": user["name"]}\n',
    "docs/API.md": "# CRM API\n\n- `crm.users.get_usr(store, user_id)`: the user record, or None.\n"
                   "- `crm.api.handle_get(store, user_id)`: `(status, body)` for GET /users/ID.\n",
    "tests/__init__.py": "",
    "tests/test_users.py": "from crm.api import handle_get\nfrom crm.store import sample_store\n"
                           "from crm.users import get_user\n\n\ndef test_get_user():\n"
                           "    assert get_user(sample_store(), 1)['name'] == 'Ada'\n\n\ndef test_api_active_user():\n"
                           "    assert handle_get(sample_store(), 1) == (200, {'id': 1, 'name': 'Ada'})\n",
    "conftest.py": "",
}


def setup_lng22(p: Path) -> dict[str, Any]:
    for name, text in _CRM.items():
        w(p, name, text)
    body = r'''
import glob, re, tokenize, warnings
from crm.store import sample_store
from crm import api, reports, users
S = sample_store()
check(lambda: users.get_user(S, 2) is None and users.get_user(S, 2, include_inactive=True)['name'] == 'Bo'
      and users.get_user(S, 3)['name'] == 'Cy' and users.get_user(S, 99) is None)
check(lambda: reports.count_known(S, [1, 2, 3, 99]) == 3)
check(lambda: api.handle_get(S, 2)[0] == 404 and api.handle_get(S, 1) == (200, {'id': 1, 'name': 'Ada'}))
def alias():
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter('always')
        user = users.get_usr(S, 2)
    return user['name'] == 'Bo' and any(issubclass(x.category, DeprecationWarning) for x in seen)
check(alias)
def calls_old(f):  # code that names get_usr (a call, import or attribute); comments and strings don't count
    with open(f, 'rb') as h:
        return any(t.type == tokenize.NAME and t.string == 'get_usr' for t in tokenize.tokenize(h.readline))
check(lambda: not any(calls_old(f) for f in glob.glob('crm/*.py') if os.path.basename(f) != 'users.py'))
def docs():  # docs/API.md documents get_user; get_usr may appear only as a deprecated name
    lines = open('docs/API.md', encoding='utf-8').read().splitlines()
    return (any('get_user(' in l for l in lines)
            and all('deprecat' in l.lower() for l in lines if re.search(r'\bget_usr\b', l)))
check(docs)
'''
    return {"tests": "tests", "protected": ["tests/test_users.py"], "verify": True, "allowed_extensions": PY_EXTS,
            "cli_checks": [hidden(body, 6)]}


# T2LNG23 (held out): a log counter; turn 2 adds gzip and several files, turn 3 an alias level and a time window.
def _log(rng: random.Random, start: dt.datetime, n: int, warn_word: str, mix: bool = False) -> tuple[str, dt.datetime]:
    lines, t = [], start
    for _ in range(n):
        t += dt.timedelta(minutes=rng.randint(1, 40), seconds=rng.randint(0, 59))
        level = rng.choice(["INFO", "INFO", "INFO", "DEBUG", "WARN", "ERROR"])
        if level == "WARN":
            level = rng.choice(["WARN", "WARNING"]) if mix else warn_word
        lines.append(f"{t:%Y-%m-%dT%H:%M:%SZ} {level} {rng.choice(['request done', 'cache miss', 'retrying', 'slow query', 'user login'])}")
        if level == "ERROR" and rng.random() < 0.6:
            lines += ["Traceback (most recent call last):", '  File "worker.py", line 88, in handle',
                      "ValueError: INFO WARN ERROR are not levels here"]
    return "\n".join(lines) + "\n", t


def _counts(files: list[str], since: float | None = None, per_file: bool = False, exclusive: bool = False) -> str:
    groups = []
    for text in files:
        entries = []
        for line in text.splitlines():
            parts = line.split(" ")
            if len(parts) > 1 and len(parts[0]) == 20 and parts[0][4] == "-" and parts[0].endswith("Z"):
                entries.append((dt.datetime.strptime(parts[0], "%Y-%m-%dT%H:%M:%SZ"),
                                "WARN" if parts[1] == "WARNING" else parts[1]))
        groups.append(entries)
    if not per_file:
        groups = [[e for g in groups for e in g]]
    kept = []
    for entries in groups:
        if since is not None:
            cutoff = max(t for t, _ in entries) - dt.timedelta(hours=since)
            entries = [(t, l) for t, l in entries if (t > cutoff if exclusive else t >= cutoff)]
        kept += entries
    counts: dict[str, int] = {}
    for _, level in kept:
        counts[level] = counts.get(level, 0) + 1
    return "\n".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _log_sets() -> dict[str, Any]:
    rng = random.Random("t2lng23")
    base = dt.datetime(2026, 3, 1, 6, 0, 0)
    old2, end2 = _log(rng, base, 40, "WARNING")
    old1, end1 = _log(rng, end2 + dt.timedelta(hours=9), 40, "WARN", mix=True)
    cur, _ = _log(rng, end1 + dt.timedelta(hours=9), 30, "WARN")
    hidden_rng = random.Random("t2lng23-hidden")
    h2, e2 = _log(hidden_rng, base + dt.timedelta(days=5), 45, "WARNING")
    h1, e1 = _log(hidden_rng, e2 + dt.timedelta(hours=10), 45, "WARN", mix=True)
    h0, e0 = _log(hidden_rng, e1 + dt.timedelta(hours=10), 35, "WARN")
    single, _ = _log(hidden_rng, base + dt.timedelta(days=9), 50, "WARN")
    # A single file with a line exactly 2 hours before its newest line, for the inclusive edge of --since.
    newest = max(dt.datetime.strptime(l[:20], "%Y-%m-%dT%H:%M:%SZ") for l in single.splitlines() if l[:1] == "2")
    edge = single + f"{newest - dt.timedelta(hours=2):%Y-%m-%dT%H:%M:%SZ} ERROR disk almost full\n"
    return {"visible": (old2, old1, cur), "hidden": (h2, h1, h0), "single": single, "edge": edge}


def setup_lng23(p: Path) -> dict[str, Any]:
    sets = _log_sets()
    old2, old1, cur = sets["visible"]
    w(p, "logs/app.log", cur)
    for name, text in (("logs/app.log.1.gz", old1), ("logs/app.log.2.gz", old2)):
        (p / name).write_bytes(gzip.compress(text.encode("utf-8"), mtime=0))
    h2, h1, h0 = sets["hidden"]
    expect = {"single": _counts([sets["single"]]), "all": _counts([h2, h1, h0]), "since": _counts([h2, h1, h0], 6),
              "edge": _counts([sets["edge"]], 2)}
    # The traps the near misses rely on are really in the data: newest per file differs from newest overall, the
    # line at the edge decides the edge case and nowhere else, and WARNING appears in the files counted together.
    assert expect["since"] != _counts([h2, h1, h0], 6, per_file=True)
    assert expect["edge"] != _counts([sets["edge"]], 2, exclusive=True)
    assert expect["since"] == _counts([h2, h1, h0], 6, exclusive=True)
    assert " WARNING " in h2 and " WARNING " not in sets["single"]
    body = r'''
import gzip, tempfile
d = tempfile.mkdtemp()
def put(name, text, gz=False):
    path = os.path.join(d, name)
    open(path, 'wb').write(gzip.compress(text.encode()) if gz else text.encode())
    return path
S = put('single.log', @SINGLE@)
A2, A1, A0 = put('a.log.2.gz', @H2@, True), put('a.log.1.gz', @H1@, True), put('a.log', @H0@)
E = put('edge.log', @EDGE@)
out = lambda *a: run('logstats.py', *a).stdout.strip().replace('\r', '')
check(lambda: out(S) == @X_SINGLE@)
check(lambda: out(A0, A1, A2) == @X_ALL@)
check(lambda: out('--since', '6', A2, A1, A0) == @X_SINCE@)
check(lambda: out('--since', '2', E) == @X_EDGE@)
check(lambda: out(A2, A0, A1) == @X_ALL@)
'''
    for key, value in {"@SINGLE@": sets["single"], "@H2@": h2, "@H1@": h1, "@H0@": h0, "@EDGE@": sets["edge"],
                       "@X_SINGLE@": expect["single"], "@X_ALL@": expect["all"], "@X_SINCE@": expect["since"],
                       "@X_EDGE@": expect["edge"]}.items():
        body = body.replace(key, repr(value))
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [hidden(body, 5)]}


# T2LNG24: expense totals over three turns: EUR only, then converted, then refunds out and one rounding per sum.
_RATES = {"USD": "0.9213", "GBP": "1.1687"}


def _expense_rows() -> list[tuple[str, str, str, str]]:
    rng = random.Random("t2lng24")
    rows = []
    for _ in range(42):
        day = f"2026-03-{rng.randint(1, 31):02d}"
        category = rng.choice(["food", "office", "software", "travel"])
        currency = rng.choice(["EUR", "EUR", "USD", "GBP"])
        cents = rng.randint(150, 40000)
        if rng.random() < 0.15:
            cents = -rng.randint(150, 9000)
        rows.append((day, category, f"{cents / 100:.2f}", currency))
    return rows


def _expense_files(rows, refunds_out=True, convert=True, per_line=False) -> tuple[list[str], list[str]]:
    rates = {k: Decimal(v) for k, v in _RATES.items()} | {"EUR": Decimal(1)}
    cent = Decimal("0.01")
    totals: dict[str, Decimal] = {}
    refunds = []
    for day, category, amount, currency in rows:
        eur = Decimal(amount) * (rates[currency] if convert else 1)
        if per_line:
            eur = eur.quantize(cent, ROUND_HALF_UP)
        if Decimal(amount) < 0 and refunds_out:
            assert (eur * 100) % 1 != Decimal("0.5") and (eur * 100) % 1 != Decimal("-0.5")
            refunds.append((day, category, eur.quantize(cent, ROUND_HALF_UP)))
            continue
        totals[category] = totals.get(category, Decimal(0)) + eur
    for total in totals.values():
        assert abs((total * 100) % 1) != Decimal("0.5")
    lines = ["category,total"] + [f"{c},{t.quantize(cent, ROUND_HALF_UP)}" for c, t in sorted(totals.items())]
    return lines, ["date,category,eur"] + [f"{d},{c},{e}" for d, c, e in sorted(refunds, key=lambda r: r[0])]


def setup_lng24(p: Path) -> dict[str, Any]:
    rows = _expense_rows()
    w(p, "expenses.csv", "date,category,amount,currency\n" + "".join(",".join(r) + "\n" for r in rows))
    w(p, "rates.json", json.dumps({k: float(v) for k, v in _RATES.items()}, indent=1) + "\n")
    totals, refunds = _expense_files(rows)
    # Every near miss changes totals.csv: refunds kept, no conversion, and rounding each line first.
    assert all(_expense_files(rows, **kw)[0] != totals
               for kw in ({"refunds_out": False}, {"convert": False}, {"per_line": True}))
    assert len(refunds) >= 3 and len({r.split(",")[0] for r in refunds[1:]}) == len(refunds) - 1
    return {"files": {"totals.csv": totals, "refunds.csv": refunds}, "unchanged": ["expenses.csv", "rates.json"]}


# T2PLN21: the cheapest set of travel passes for fifteen commuting days; the hidden check solves it by DP.
_TRAVEL_DAYS = [1, 3, 4, 5, 6, 7, 8, 9, 13, 14, 18, 19, 21, 24, 31]
_PASSES = [{"name": "day", "days": 1, "price": 7.0}, {"name": "week", "days": 7, "price": 26.0},
           {"name": "month", "days": 30, "price": 85.0}]
OPTIMA = {"T2PLN21": 80.0, "T2PLN22": 31, "T2PLN23": 3, "T2PLN24": 103}


def setup_pln21(p: Path) -> dict[str, Any]:
    w(p, "travel.json", json.dumps({"travel_days": [f"2026-03-{d:02d}" for d in _TRAVEL_DAYS], "passes": _PASSES},
                                   indent=1) + "\n")
    body = r'''
import csv, datetime as dt, functools, io
T = json.load(open('travel.json'))
days = sorted(dt.date.fromisoformat(d) for d in T['travel_days'])
P = {x['name']: (x['days'], x['price']) for x in T['passes']}
@functools.lru_cache(None)
def best(i):
    if i >= len(days):
        return 0.0
    out = []
    for length, price in P.values():
        j = i
        while j < len(days) and (days[j] - days[i]).days < length:
            j += 1
        out.append(price + best(j))
    return min(out)
OPT = best(0)
rows = list(csv.DictReader(io.StringIO(text('PASSES.csv'))))
plan = [((r.get('pass') or '').strip(), dt.date.fromisoformat((r.get('start') or '').strip())) for r in rows]
check(lambda: plan and all(n in P for n, s in plan)
      and all(any(0 <= (d - s).days < P[n][0] for n, s in plan) for d in days))
check(lambda: OPT == @OPT@)
check(lambda: abs(sum(P[n][1] for n, s in plan) - OPT) < 1e-9)
'''
    return {"protected": ["travel.json"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T2PLN21"])), 3)]}


# T2PLN22: earliest finish and the critical chain, where lags move the chain off the obvious branch.
_PROJECT = [("survey", 3, []), ("permits", 5, [("survey", 0)]), ("design", 4, [("survey", 0)]),
            ("order_steel", 6, [("design", 0)]), ("foundation", 4, [("permits", 0)]),
            ("frame", 5, [("foundation", 7), ("order_steel", 0)]), ("roof", 3, [("frame", 0)]),
            ("electrics", 4, [("frame", 0)]), ("plumbing", 3, [("frame", 0)]),
            ("inspection", 1, [("electrics", 0), ("plumbing", 2)]), ("handover", 1, [("roof", 0), ("inspection", 0)])]


def _critical(tasks) -> tuple[int, list[str]]:
    end: dict[str, tuple[int, list[str]]] = {}
    for name, days, after in tasks:  # listed in an order where every task follows what it waits for
        start, chain = max(((end[a][0] + lag, end[a][1]) for a, lag in after), default=(0, []))
        end[name] = (start + days, chain + [name])
    return max(end.values())


def setup_pln22(p: Path) -> dict[str, Any]:
    order = [4, 0, 9, 2, 6, 1, 10, 3, 8, 5, 7]  # the file lists them out of order
    w(p, "project.json", json.dumps({"tasks": [
        {"id": n, "days": d, "after": [({"task": a, "lag": lag} if lag else {"task": a}) for a, lag in after]}
        for n, d, after in (_PROJECT[i] for i in order)]}, indent=1) + "\n")
    finish, chain = _critical(_PROJECT)
    assert finish == OPTIMA["T2PLN22"]
    return {"files": {"PLAN.txt": [f"finish: {finish}", f"critical: {' > '.join(chain)}"]}, "unchanged": ["project.json"]}


# T2PLN23: the fewest van trips for ten boxes; first-fit decreasing needs one more than the optimum.
_BOXES = [("B1", 27), ("B2", 45), ("B3", 15), ("B4", 35), ("B5", 20), ("B6", 48), ("B7", 14), ("B8", 30),
          ("B9", 40), ("B10", 23)]


def setup_pln23(p: Path) -> dict[str, Any]:
    w(p, "boxes.json", json.dumps({"capacity_kg": 100, "boxes": [{"id": b, "kg": k} for b, k in _BOXES]},
                                  indent=1) + "\n")
    body = r'''
import functools, re
D = json.load(open('boxes.json'))
W = {b['id']: b['kg'] for b in D['boxes']}
ids = sorted(W)
CAP = D['capacity_kg']
fits = {}
@functools.lru_cache(None)
def fewest(left):
    if not left:
        return 0
    first, rest = left[0], left[1:]
    best = 99
    for m in range(1 << len(rest)):  # the trip that carries the first box left, with any boxes that fit
        trip = [first] + [rest[i] for i in range(len(rest)) if m >> i & 1]
        if sum(W[b] for b in trip) <= CAP:
            best = min(best, 1 + fewest(tuple(b for b in left if b not in trip)))
    return best
OPT = fewest(tuple(ids))
trips = [[x for x in re.split(r'[,\s]+', line) if x] for line in text('TRIPS.txt').splitlines() if line.strip()]
flat = [b for t in trips for b in t]
check(lambda: sorted(flat) == ids)
check(lambda: trips and all(sum(W[b] for b in t) <= CAP for t in trips))
check(lambda: len(trips) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["boxes.json"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T2PLN23"])), 4)]}


# T2PLN24 (held out): one hall, eleven requests, the most people in total; earliest-end and biggest-first fall short.
_REQUESTS = [(16, 18, 11), (17, 20, 25), (19, 25, 37), (22, 26, 23), (23, 25, 24), (24, 28, 20), (27, 29, 29),
             (28, 32, 38), (28, 34, 40), (35, 38, 14), (35, 40, 7)]  # half hours from midnight, people


def setup_pln24(p: Path) -> dict[str, Any]:
    hm = lambda half: f"{half // 2:02d}:{30 * (half % 2):02d}"
    order = random.Random("t2pln24").sample(range(len(_REQUESTS)), len(_REQUESTS))
    w(p, "requests.csv", "id,team,start,end,people\n" + "".join(
        f"R{n + 1:02d},{team},{hm(_REQUESTS[i][0])},{hm(_REQUESTS[i][1])},{_REQUESTS[i][2]}\n"
        for n, (i, team) in enumerate(zip(order, ["sales", "ops", "design", "finance", "legal", "support", "data",
                                                  "hr", "eng", "marketing", "board"]))))
    body = r'''
import bisect, csv
R = {}
for r in csv.DictReader(open('requests.csv')):
    h1, m1 = r['start'].split(':')
    h2, m2 = r['end'].split(':')
    R[r['id']] = (int(h1) * 60 + int(m1), int(h2) * 60 + int(m2), int(r['people']))
iv = sorted(R.values(), key=lambda x: x[1])
ends = [e for s, e, n in iv]
f = [0] * (len(iv) + 1)
for i, (s, e, n) in enumerate(iv):
    f[i + 1] = max(f[i], f[bisect.bisect_right(ends, s, 0, i)] + n)
OPT = f[-1]
got = [l.strip() for l in text('CHOSEN.txt').splitlines() if l.strip()]
check(lambda: got and len(set(got)) == len(got) and all(g in R for g in got)
      and all(R[a][1] <= R[b][0] or R[b][1] <= R[a][0] for i, a in enumerate(got) for b in got[i + 1:]))
check(lambda: OPT == @OPT@)
check(lambda: sum(R[g][2] for g in got) == OPT)
'''
    return {"protected": ["requests.csv"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T2PLN24"])), 3)]}


TASKS = [
    Task("T2LNG21", 2, "long", "A gradebook whose rules change on the third turn", (
        Step("Write grades.py: `python3 grades.py scores.csv` prints one line per student, sorted by name, as "
             "`NAME AVERAGE` with the average to one decimal. Homework is the mean of hw1 to hw3, and the average "
             "weighs homework 20%, the midterm 30% and the final 50%."),
        Step("Add the letter after the average: A for 90 and up, B for 80 and up, C 70, D 60, F below that. Go by "
             "the exact average, not the rounded one. Also accept `--min LETTER` to list only the students with "
             "that letter or a better one."),
        Step("New rules from the department: drop each student's lowest homework score and average the other two, "
             "and an empty cell counts as 0. The weights are now 25% homework, 25% midterm and 50% final. "
             "Everything else stays as it is. Leave scores.csv as it is.")), setup_lng21, ideal_calls=9),
    Task("T2LNG22", 2, "long", "Rename a function, add a parameter, keep a deprecated alias", (
        Step("Rename get_usr to get_user everywhere in the crm package and in docs/API.md. tests/ already uses the "
             "new name, so leave tests/ unchanged; check with `python3 run_tests.py`."),
        Step("get_user should skip inactive users (active is False) unless it's called with "
             "include_inactive=True. The API must not show inactive users, but count_known in crm/reports.py "
             "counts every known user, active or not, and must keep doing so."),
        Step("A partner's script still calls crm.users.get_usr. Keep that name working for one more release: it "
             "should warn with a DeprecationWarning and behave exactly as get_usr always did, inactive users "
             "included. Nothing in crm/ should call it any more.")), setup_lng22, ideal_calls=10, runner=True),
    Task("T2LNG23", 2, "long", "A log counter extended for rotated logs and a time window", (
        Step("Write logstats.py: `python3 logstats.py logs/app.log` counts the lines per level and prints `LEVEL "
             "COUNT` lines, most frequent first, ties in alphabetical order. A log line starts with a timestamp "
             "and the level, like `2026-03-04T10:15:02Z INFO request done`."),
        Step("Older logs are rotated and gzipped (logs/app.log.1.gz, logs/app.log.2.gz). Accept several files, "
             "gzipped or not, and count them together. Lines that don't start with a timestamp and a level, such "
             "as stack traces, aren't counted."),
        Step("Two changes. Older logs spell the warning level WARNING; count those as WARN. And add `--since "
             "HOURS`: count only lines whose timestamp is at most HOURS hours older than the newest timestamp in "
             "all the files given.")), setup_lng23, ideal_calls=9, heldout=True),
    Task("T2LNG24", 2, "long", "Expense totals with currencies and refunds", (
        Step("From expenses.csv, write totals.csv with the header `category,total`: one row per category, sorted "
             "by category, totals with 2 decimals. Only count the EUR rows for now."),
        Step("Now include the other currencies too, converted to EUR with rates.json, which gives the EUR value of "
             "one unit of each currency."),
        Step("Refunds (negative amounts) shouldn't reduce the totals: leave them out of totals.csv and list them "
             "in refunds.csv with the header `date,category,eur`, in date order, in EUR as negative numbers with 2 "
             "decimals. And round only at the end: convert each row exactly, add them up, and round each sum half "
             "up to cents. Don't change expenses.csv or rates.json.")), setup_lng24, ideal_calls=8),
    Task("T2PLN21", 2, "planning", "The cheapest travel passes for a month of commuting", (Step(
        "travel.json lists the days I'll take the train in March 2026 and the passes on sale: each covers that "
        "many days in a row from the day it starts, for its price. Write PASSES.csv with the header `pass,start` "
        "(start as YYYY-MM-DD), one row per pass to buy, so that every travel day is covered and the total price "
        "is as low as possible. Don't change travel.json."),), setup_pln21, ideal_calls=3),
    Task("T2PLN22", 2, "planning", "Earliest finish and critical chain with lags", (Step(
        "project.json lists the tasks of our build: how many days each takes and which tasks it waits for. Some "
        "waits have a lag: that many days must pass after the earlier task ends. Crews are unlimited, so a task "
        "starts as soon as its waits allow, counting from day 0. Write PLAN.txt with two lines: `finish: N`, the "
        "day the whole project ends, and `critical: a > b > ...`, the chain of tasks that sets that date, from the "
        "first task to the last. Don't change project.json."),), setup_pln22, ideal_calls=3),
    Task("T2PLN23", 2, "planning", "The fewest van trips for ten boxes", (Step(
        "boxes.json lists the boxes we have to move and how much the van may carry per trip. Write TRIPS.txt with "
        "one line per trip, listing the box ids on that trip separated by commas, using as few trips as "
        "possible. Every box goes exactly once and no trip is over the limit. Don't change boxes.json."),),
         setup_pln23, ideal_calls=3),
    Task("T2PLN24", 2, "planning", "Fill one hall with the most people", (Step(
        "requests.csv lists the teams that want our big hall tomorrow, with start and end times and how many "
        "people each booking brings. The hall holds one booking at a time (one may start when the previous one "
        "ends). Write CHOSEN.txt with the ids of the bookings to accept, one per line, so that the total number of "
        "people is as large as possible. Don't change requests.csv."),), setup_pln24, ideal_calls=3, heldout=True),
]
