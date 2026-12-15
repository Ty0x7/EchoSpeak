"""EchoBench v2, tier 3 (hard), batch 3: long conversations and planning.

Long tasks are three or four turns that redesign a component under a growing spec: a later turn replaces an
algorithm, changes a format or adds an undo that must cover the earlier commands. Hidden checks exercise every turn's
rules on inputs the agent never sees, and one compares a random trace with an independent model. Planning tasks need
an exact search (permutations, subsets or backtracking); the hidden checks run their own exhaustive solver.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w

_READ = "def text(name):\n    try:\n        return open(name, encoding='utf-8').read()\n    except OSError:\n        return ''\n"

TIER_REASON = {
    "T3LNG21": "Three turns that replace a token bucket by a sliding-window log while keeping per-key prefixes and "
               "costs, plus retry_after with several expiries; a random trace is compared with an independent model.",
    "T3LNG22": "A stateful CLI where undo, added on turn 2, must cover tag commands from turn 3, restore removed notes "
               "whole, skip failed commands and never hand out an id again.",
    "T3LNG23": "Four turns of a Markdown table formatter: alignment, in-place rewriting with fences and escaped pipes "
               "left alone, then a minimum width, short rows and an all-or-nothing error.",
    "T3LNG24": "A data migration that must accept three versions, merge accounts by normalised email with a stated "
               "keep rule and be idempotent on its own output.",
    "T3PLN21": "Seven stops with time windows: 5,040 orders, most infeasible; nearest-stop and earliest-close both "
               "break a window. Small on purpose: the expected route is to write a small exact solver (a full "
               "search) rather than reason it out by hand; T3 for knowing that a rule of thumb is not enough.",
    "T3PLN22": "Exam slots under student clashes and a seat limit at 297 of 300 seats; biggest-first and "
               "most-clashes-first both need a fourth slot. Small on purpose: the expected route is a small exact "
               "solver (backtracking over slot assignments), not hand reasoning.",
    "T3PLN23": "Twelve orders, one press, deadlines and values: three greedy rules fall short. 2^12 subsets, so "
               "the expected route is a small exact solver (subset search or a weighted-late-jobs DP).",
    "T3PLN24": "Three-machine flow shop with seven jobs: NEH and Johnson's rule are both one minute off. 7! orders, "
               "so the expected route is a small exact solver (a full search) that finds 96.",
}


# Long tasks are judged on their final state (docs/echobench-v2.md). For every turn, the hidden-check bits
# (1-based) or exact files that still hold that turn's requirement at the end; tests/test_echobench_v2_b3.py
# checks the map and that a near miss breaking an earlier turn's requirement is caught.
TURN_CHECKS = {"T3LNG21": {1: [1, 8], 2: [3, 4], 3: [1, 2, 5, 6, 7]}, "T3LNG22": {1: [1], 2: [2, 3, 6], 3: [4, 5, 7]},
               "T3LNG23": {1: [1, 2, 3, 4, 6], 2: [1, 3], 3: [2, 3], 4: [1, 4, 5]},
               "T3LNG24": {1: [1], 2: [4, 5, 6], 3: [2, 3, 4]}}


# T3LNG21: a rate limiter: token bucket (1), per-key prefixes and cost (2), then a sliding-window log (3).
def setup_lng21(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Gateway\n\nThe API gateway's request limiter lives in ratelimit.py.\n")
    body = r'''
import random, tempfile
from ratelimit import Limiter
def seq(L, calls):
    return [L.allow(*c) for c in calls]
check(lambda: seq(Limiter(3, 10), [('k', 0), ('k', 0), ('k', 0), ('k', 5), ('k', 10.5)]) == [True, True, True, False, True])
check(lambda: seq(Limiter(1, 5), [('k', 0), ('k', 4.999), ('k', 5)]) == [True, False, True])
check(lambda: seq(Limiter(5, 10), [('a', 0, 3), ('a', 1, 3), ('a', 1, 2), ('a', 10.5, 3), ('a', 10.5, 1)])
      == [True, False, True, True, False])
d = tempfile.mkdtemp()
CONF = {'default': {'limit': 2, 'window': 60}, 'keys': {'api:': {'limit': 5, 'window': 60},
                                                        'api:upload:': {'limit': 1, 'window': 60}}}
path = os.path.join(d, 'limits.json')
json.dump(CONF, open(path, 'w'))
def prefixes():
    L = Limiter.from_file(path)
    return [sum(L.allow(k, 1.0) for _ in range(6)) for k in ('api:upload:42', 'api:read', 'web')] == [1, 5, 2]
check(prefixes)
def retry():
    L = Limiter(3, 10)
    L.allow('k', 0, 1)
    L.allow('k', 2, 2)
    return (abs(L.retry_after('k', 5) - 5) < 1e-9 and abs(L.retry_after('k', 5, 3) - 7) < 1e-9
            and L.allow('k', 5) is False and L.retry_after('k', 12) == 0)
check(retry)
check(lambda: seq(Limiter(2, 10), [('k', 0), ('k', 1), ('k', 2), ('k', 3), ('k', 10.5)]) == [True, True, False, False, True])
def raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False
def too_big():
    L = Limiter.from_file(path)
    return (raises(lambda: Limiter(2, 10).allow('k', 0, 3)) and raises(lambda: Limiter(2, 10).retry_after('k', 0, 3))
            and raises(lambda: L.allow('api:upload:1', 0, 2)))
check(too_big)
class Model:
    def __init__(self, conf):
        self.conf, self.hist = conf, {}
    def rule(self, key):
        best = ''
        for prefix in self.conf['keys']:
            if key.startswith(prefix) and len(prefix) > len(best):
                best = prefix
        r = self.conf['keys'][best] if best else self.conf['default']
        return r['limit'], r['window']
    def used(self, key, now):
        limit, window = self.rule(key)
        return [(t, c) for t, c in self.hist.get(key, []) if now - window < t]
    def allow(self, key, now, cost):
        limit, window = self.rule(key)
        if sum(c for t, c in self.used(key, now)) + cost > limit:
            return False
        self.hist.setdefault(key, []).append((now, cost))
        return True
    def retry(self, key, now, cost):
        limit, window = self.rule(key)
        live = self.used(key, now)
        for k in range(len(live) + 1):
            if sum(c for t, c in live[k:]) + cost <= limit:
                return 0 if k == 0 else live[k - 1][0] + window - now
def trace():
    rng = random.Random(77)
    conf = {'default': {'limit': 4, 'window': 3}, 'keys': {'u:': {'limit': 6, 'window': 5}, 'u:vip:': {'limit': 9, 'window': 2}}}
    cpath = os.path.join(d, 'trace.json')
    json.dump(conf, open(cpath, 'w'))
    L, M, now = Limiter.from_file(cpath), Model(conf), 0.0
    for _ in range(400):
        now += rng.choice([0, 0, 0.25, 0.5, 1, 2.75])
        key = rng.choice(['u:1', 'u:vip:2', 'x', 'u:vip:'])
        cost = rng.randint(1, 3)
        if rng.random() < 0.3:
            if abs(L.retry_after(key, now, cost) - M.retry(key, now, cost)) > 1e-9:
                return False
        elif L.allow(key, now, cost) != M.allow(key, now, cost):
            return False
    return True
check(trace)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [hidden(body, 8)]}


# T3LNG22: a notes CLI; undo arrives on turn 2 and tags on turn 3, which undo must cover too.
def setup_lng22(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Notes\n\nA small command line for notes.\n")
    body = r'''
import tempfile
N = os.path.abspath('notes.py')
def session():
    d = tempfile.mkdtemp()
    return lambda *a: run(N, *a, cwd=d)
def out(r):
    return r.stdout.strip().replace('\r', '')
def basic():
    r = session()
    ids = [out(r('add', t)) for t in ('a', 'b', 'c')]
    r('done', '2')
    first = out(r('list'))
    r('rm', '1')
    bad = r('done', '9')
    return (ids == ['1', '2', '3'] and first == '1 a\n3 c' and out(r('list')) == '3 c'
            and bad.returncode == 1 and bad.stderr.strip() == 'no note 9')
check(basic)
def undo_basic():
    r = session()
    r('add', 'x'); r('add', 'y'); r('undo')
    one = out(r('list'))
    r('undo')
    empty = out(r('list'))
    last = r('undo')
    return one == '1 x' and empty == '' and last.returncode == 1 and last.stderr.strip() == 'nothing to undo'
check(undo_basic)
def ids_kept():
    r = session()
    r('add', 'a'); r('add', 'b'); r('undo')
    return out(r('add', 'c')) == '3' and out(r('list')) == '1 a\n3 c'
check(ids_kept)
def rm_restores():
    r = session()
    r('add', 'a'); r('tag', '1', 'work'); r('done', '1'); r('rm', '1'); r('undo')
    return out(r('list', '--all')) == '1 x a [work]'
check(rm_restores)
def tags():
    r = session()
    r('add', 'a'); r('add', 'b'); r('tag', '1', 'zeta'); r('tag', '1', 'alpha'); r('tag', '2', 'alpha')
    shown = out(r('list'))
    only = out(r('list', '--tag', 'zeta'))
    r('untag', '1', 'zeta'); r('undo')
    return (shown == '1 a [alpha,zeta]\n2 b [alpha]' and only == '1 a [alpha,zeta]'
            and out(r('list', '--tag', 'zeta')) == '1 a [alpha,zeta]' and out(r('list')) == shown)
check(tags)
def failed_not_undone():
    r = session()
    r('add', 'a'); r('add', 'b'); bad = r('rm', '7'); r('undo')
    return bad.returncode == 1 and out(r('list')) == '1 a'
check(failed_not_undone)
def all_format():
    r = session()
    r('add', 'a'); r('add', 'b'); r('done', '1')
    return out(r('list', '--all')) == '1 x a\n2 b' and out(r('list')) == '2 b'
check(all_format)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [hidden(body, 7)]}


# T3LNG23 (held out): a Markdown table formatter over four turns; hidden documents with hand-written expected output.
_DOC_A = ("# Prices\n\nIntro text with a | pipe that is not a table.\n\n|Item|Qty|Price|\n|:--|:-:|--:|\n|Apple|3|1.20|\n"
          "|Kiwi fruit|12|0.5|\n|Fig||10|\n|Pear|\n\nSome text after.\n")
_DOC_A_OUT = ("# Prices\n\nIntro text with a | pipe that is not a table.\n\n| Item       | Qty | Price |\n"
              "| :--------- | :-: | ----: |\n| Apple      |  3  |  1.20 |\n| Kiwi fruit | 12  |   0.5 |\n"
              "| Fig        |     |    10 |\n| Pear       |     |       |\n\nSome text after.\n")
_DOC_F = "Before.\n\n```text\n|a|b|\n|-|-|\n|not|formatted|\n```\n\n|  k |v   |\n|---|---|\n| key|  value |\n"
_DOC_F_OUT = "Before.\n\n```text\n|a|b|\n|-|-|\n|not|formatted|\n```\n\n| k   | v     |\n| --- | ----- |\n| key | value |\n"
_DOC_B = "|expr|meaning|\n|:-|-:|\n|a \\| b|either|\n|x|y|\n"
_DOC_B_OUT = "| expr   | meaning |\n| :----- | ------: |\n| a \\| b |  either |\n| x      |       y |\n"
_DOC_C = "| just a line |\nnot a table\n|h1|h2|\n|---|---|\n|a|"
_DOC_C_OUT = "| just a line |\nnot a table\n| h1  | h2  |\n| --- | --- |\n| a   |     |"
_DOC_E = "|p|q|\n|-|-|\n|1|2|\n\n|a|b|\n|---|---|\n|1|2|3|\n"


def setup_lng23(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Docs tools\n\nScripts that tidy our Markdown documentation.\n")
    w(p, "sample.md", "| name | role |\n|---|---|\n| Ana | lead |\n| Bartholomew | dev |\n")
    body = r'''
import tempfile
M = os.path.abspath('mdtable.py')
d = tempfile.mkdtemp()
def fmt(name, doc):
    path = os.path.join(d, name)
    open(path, 'w', newline='').write(doc)
    r = run(M, path)
    return r, open(path, newline='').read()
def same(name, doc, want):
    r, got = fmt(name, doc)
    return r.returncode == 0 and got == want
check(lambda: same('a.md', @A@, @A_OUT@))
check(lambda: same('f.md', @F@, @F_OUT@))
check(lambda: same('b.md', @B@, @B_OUT@))
check(lambda: same('c.md', @C@, @C_OUT@))
def error():
    r, got = fmt('e.md', @E@)
    return r.returncode == 1 and r.stderr.strip() == 'line 7: too many cells' and got == @E@
check(error)
check(lambda: same('a2.md', @A_OUT@, @A_OUT@) and same('b2.md', @B_OUT@, @B_OUT@))
'''
    for key, value in {"@A_OUT@": _DOC_A_OUT, "@F_OUT@": _DOC_F_OUT, "@B_OUT@": _DOC_B_OUT, "@C_OUT@": _DOC_C_OUT,
                       "@A@": _DOC_A, "@F@": _DOC_F, "@B@": _DOC_B, "@C@": _DOC_C, "@E@": _DOC_E}.items():
        body = body.replace(key, repr(value))
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [hidden(body, 6)]}


# T3LNG24: a user-data migration, v1 -> v2, then v3 with merges by email; idempotent on its own output.
_USERS_V1 = [{"id": 1, "name": "Grace Hopper", "email": "grace@example.org", "roles": "admin,editor", "created": "2021-04-01"},
             {"id": 2, "name": "Alan Turing", "email": "alan@example.org", "roles": "viewer", "created": "2021-05-12"},
             {"id": 3, "name": "Hedy  Lamarr", "email": "hedy@example.org", "roles": "editor, viewer,editor",
              "created": "2022-01-30"}]
_H_BASIC = [{"id": 3, "name": "Jean Paul Sartre", "email": "jps@example.org", "roles": "viewer,editor,viewer",
             "created": "2022-02-01"},
            {"id": 1, "name": "Plato", "email": "plato@example.org", "roles": " admin , ", "created": "2021-01-01"},
            {"id": 2, "name": "Ada Lovelace", "email": "Ada@Example.org", "roles": "", "created": "2021-06-15"}]
_H_BASIC_OUT = {"version": 3, "users": [
    {"id": 1, "first": "Plato", "last": "", "email": "plato@example.org", "roles": ["admin"], "created": "2021-01-01",
     "merged_ids": []},
    {"id": 2, "first": "Ada", "last": "Lovelace", "email": "ada@example.org", "roles": [], "created": "2021-06-15",
     "merged_ids": []},
    {"id": 3, "first": "Jean Paul", "last": "Sartre", "email": "jps@example.org", "roles": ["editor", "viewer"],
     "created": "2022-02-01", "merged_ids": []}]}
_H_KEEP = [{"id": 5, "name": "Bo Lin", "email": "bo@example.org", "roles": "viewer", "created": "2024-03-01"},
           {"id": 9, "name": "Bo Lin", "email": "bo@example.org", "roles": "admin", "created": "2023-11-20"},
           {"id": 8, "name": "Cy W", "email": "cy@example.org", "roles": "viewer", "created": "2022-01-01"},
           {"id": 6, "name": "Cy Wu", "email": "cy@example.org", "roles": "editor", "created": "2022-01-01"}]
_H_KEEP_OUT = {"version": 3, "users": [
    {"id": 6, "first": "Cy", "last": "Wu", "email": "cy@example.org", "roles": ["editor", "viewer"],
     "created": "2022-01-01", "merged_ids": [8]},
    {"id": 9, "first": "Bo", "last": "Lin", "email": "bo@example.org", "roles": ["admin", "viewer"],
     "created": "2023-11-20", "merged_ids": [5]}]}
_H_NORM = [{"id": 1, "name": "Ann Lee", "email": " ANN@example.org", "roles": "editor", "created": "2020-01-01"},
           {"id": 2, "name": "Ann Lee", "email": "ann@example.org ", "roles": "admin", "created": "2021-01-01"},
           {"id": 3, "name": "Ann L", "email": "Ann@Example.org", "roles": "", "created": "2022-01-01"}]
_H_NORM_OUT = {"version": 3, "users": [
    {"id": 1, "first": "Ann", "last": "Lee", "email": "ann@example.org", "roles": ["admin", "editor"],
     "created": "2020-01-01", "merged_ids": [2, 3]}]}
_H_V2 = {"version": 2, "users": [
    {"id": 4, "first": "Mo", "last": "Diaz", "email": "MO@example.org", "roles": ["viewer"], "created": "2020-05-05"},
    {"id": 2, "first": "Mo", "last": "D", "email": "mo@example.org", "roles": ["admin", "viewer", "admin"],
     "created": "2020-05-05"}]}
_H_V2_OUT = {"version": 3, "users": [
    {"id": 2, "first": "Mo", "last": "D", "email": "mo@example.org", "roles": ["admin", "viewer"],
     "created": "2020-05-05", "merged_ids": [4]}]}


def setup_lng24(p: Path) -> dict[str, Any]:
    w(p, "users_v1.json", json.dumps(_USERS_V1, indent=1) + "\n")
    body = r'''
import tempfile
G = os.path.abspath('migrate.py')
d = tempfile.mkdtemp()
def migrate(data, name, *extra):
    src, dst = os.path.join(d, name + '.in.json'), os.path.join(d, name + '.out.json')
    json.dump(data, open(src, 'w'))
    r = run(G, src, dst, *extra)
    try:
        return r, json.load(open(dst))
    except Exception:
        return r, None
check(lambda: migrate(@BASIC@, 'basic')[1] == @BASIC_OUT@)
check(lambda: migrate(@KEEP@, 'keep')[1] == @KEEP_OUT@)
check(lambda: migrate(@NORM@, 'norm')[1] == @NORM_OUT@)
check(lambda: migrate(@KEEP_OUT@, 'again')[1] == @KEEP_OUT@ and migrate(@NORM_OUT@, 'again2')[1] == @NORM_OUT@)
check(lambda: migrate(@V2@, 'v2')[1] == @V2_OUT@)
def dry():
    r, out = migrate(@KEEP@, 'dry', '--dry-run')
    return r.returncode == 0 and r.stdout.strip() == '2 users' and out is None
check(dry)
'''
    for key, value in {"@BASIC_OUT@": _H_BASIC_OUT, "@KEEP_OUT@": _H_KEEP_OUT, "@NORM_OUT@": _H_NORM_OUT,
                       "@V2_OUT@": _H_V2_OUT, "@BASIC@": _H_BASIC, "@KEEP@": _H_KEEP, "@NORM@": _H_NORM,
                       "@V2@": _H_V2}.items():
        body = body.replace(key, repr(value))
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["users_v1.json"],
            "cli_checks": [hidden(body, 6)]}


OPTIMA = {"T3PLN21": 724, "T3PLN22": 3, "T3PLN23": 266, "T3PLN24": 96}


# T3PLN21: a delivery route under time windows; the hidden check tries all 5,040 orders.
_POINTS = [(10, 26), (26, 40), (18, 30), (13, 30), (32, 11), (32, 33), (15, 0), (0, 23)]
_WINDOWS = [None, (600, 720), (480, 540), (510, 570), (630, 675), (570, 690), (600, 720), (480, 570)]
_STOPS = ["Depot", "Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Gum"]


def setup_pln21(p: Path) -> dict[str, Any]:
    hm = lambda m: f"{m // 60:02d}:{m % 60:02d}"
    minutes = {a: {b: abs(pa[0] - pb[0]) + abs(pa[1] - pb[1]) for b, pb in zip(_STOPS, _POINTS)}
               for a, pa in zip(_STOPS, _POINTS)}
    w(p, "route.json", json.dumps({"depot": "Depot", "start": "08:00", "service_minutes": 10,
                                   "stops": [{"name": s, "open": hm(o), "close": hm(c)}
                                             for s, (o, c) in zip(_STOPS[1:], _WINDOWS[1:])],
                                   "minutes": minutes}, indent=1) + "\n")
    body = r'''
import itertools
D = json.load(open('route.json'))
hm = lambda s: int(s[:2]) * 60 + int(s[3:])
Wn = {s['name']: (hm(s['open']), hm(s['close'])) for s in D['stops']}
T = D['minutes']
def back(route):
    t, here = hm(D['start']), D['depot']
    for s in route:
        t += T[here][s]
        if t > Wn[s][1]:
            return None
        t = max(t, Wn[s][0]) + D['service_minutes']
        here = s
    return t + T[here][D['depot']]
times = [back(r) for r in itertools.permutations(sorted(Wn))]
OPT = min(t for t in times if t is not None)
route = [l.strip() for l in text('ROUTE.txt').splitlines() if l.strip()]
check(lambda: sorted(route) == sorted(Wn))
check(lambda: back(route) is not None)
check(lambda: back(route) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["route.json"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T3PLN21"])), 4)]}


# T3PLN22: exam slots with student clashes and a seat limit; the hidden check backtracks over 1, 2, 3 ... slots.
_EXAM_SIZES = {"algebra": 48, "biology": 45, "chemistry": 40, "drama": 35, "economics": 30, "french": 27,
               "geography": 23, "history": 20, "informatics": 15, "japanese": 14}
_SHARED = {("algebra", "chemistry"): 3, ("algebra", "history"): 2, ("algebra", "informatics"): 4,
           ("french", "history"): 2}


def setup_pln22(p: Path) -> dict[str, Any]:
    rows, n, left = [], 0, dict(_EXAM_SIZES)
    for (a, b), k in _SHARED.items():
        for _ in range(k):
            n += 1
            rows += [(f"S{n:03d}", a), (f"S{n:03d}", b)]
            left[a] -= 1
            left[b] -= 1
    for exam, k in left.items():
        for _ in range(k):
            n += 1
            rows.append((f"S{n:03d}", exam))
    random.Random("t3pln22").shuffle(rows)
    w(p, "enrolments.csv", "student,exam\n" + "".join(f"{s},{e}\n" for s, e in rows))
    w(p, "exams.json", json.dumps({"seats": 100, "note": "One hall; every exam in a slot sits in it at once."},
                                  indent=1) + "\n")
    body = r'''
import csv, re
SEATS = json.load(open('exams.json'))['seats']
takers = {}
for r in csv.DictReader(open('enrolments.csv')):
    takers.setdefault(r['exam'], set()).add(r['student'])
exams = sorted(takers, key=lambda e: -len(takers[e]))
def fits(k):
    slots = [[] for _ in range(k)]
    def go(i):
        if i == len(exams):
            return True
        e, empty_tried = exams[i], False
        for s in slots:
            if not s:
                if empty_tried:
                    continue
                empty_tried = True
            if sum(len(takers[x]) for x in s) + len(takers[e]) <= SEATS and not any(takers[e] & takers[x] for x in s):
                s.append(e)
                if go(i + 1):
                    return True
                s.pop()
        return False
    return go(0)
OPT = next(k for k in range(1, len(exams) + 1) if fits(k))
got = [[x for x in re.split(r'[,\s]+', l) if x] for l in text('SLOTS.txt').splitlines() if l.strip()]
flat = [e for s in got for e in s]
check(lambda: sorted(flat) == sorted(takers) and all(not (takers[a] & takers[b]) for s in got
                                                       for i, a in enumerate(s) for b in s[i + 1:]))
check(lambda: got and all(sum(len(takers[e]) for e in s) <= SEATS for s in got))
check(lambda: len(got) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["enrolments.csv", "exams.json"],
            "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T3PLN22"])), 4)]}


# T3PLN23 (held out): which orders to run, and in what order, for the most value delivered on time.
_ORDERS = [(2, 15, 12), (6, 18, 18), (7, 10, 41), (1, 16, 56), (6, 4, 32), (2, 10, 19), (8, 12, 25), (2, 13, 45),
           (5, 7, 38), (1, 4, 29), (7, 19, 27), (4, 22, 52)]


def setup_pln23(p: Path) -> dict[str, Any]:
    w(p, "orders.csv", "order,hours,due,value\n" + "".join(f"O{i + 1:02d},{h},{d},{v}\n"
                                                            for i, (h, d, v) in enumerate(_ORDERS)))
    body = r'''
import csv
O = {r['order']: (int(r['hours']), int(r['due']), int(r['value'])) for r in csv.DictReader(open('orders.csv'))}
jobs = sorted(O.values(), key=lambda j: j[1])
best = {0: 0}
for h, due, v in jobs:  # Lawler-Moore: by due date, the best value for each total of hours used
    for t, val in list(best.items()):
        if t + h <= due and best.get(t + h, -1) < val + v:
            best[t + h] = val + v
OPT = max(best.values())
seq = [l.strip() for l in text('PRESS.txt').splitlines() if l.strip()]
def on_time():
    t = 0
    for o in seq:
        t += O[o][0]
        if t > O[o][1]:
            return False
    return True
check(lambda: all(o in O for o in seq) and len(set(seq)) == len(seq))
check(lambda: seq and on_time())
check(lambda: sum(O[o][2] for o in seq) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["orders.csv"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T3PLN23"])), 4)]}


# T3PLN24: a three-machine flow shop; the hidden check tries every order of the seven jobs.
_FLOW = [(10, 5, 16), (2, 12, 19), (15, 10, 6), (3, 18, 9), (5, 7, 10), (3, 7, 8), (11, 11, 18)]


def setup_pln24(p: Path) -> dict[str, Any]:
    w(p, "jobs.csv", "job,print,cut,bind\n" + "".join(f"P{i + 1},{a},{b},{c}\n" for i, (a, b, c) in enumerate(_FLOW)))
    body = r'''
import csv, itertools
J = {r['job']: (int(r['print']), int(r['cut']), int(r['bind'])) for r in csv.DictReader(open('jobs.csv'))}
def span(seq):
    done = [0, 0, 0]
    for j in seq:
        for k in range(3):
            done[k] = max(done[k], done[k - 1] if k else 0) + J[j][k]
    return done[2]
OPT = min(span(s) for s in itertools.permutations(J))
seq = [l.strip() for l in text('SEQUENCE.txt').splitlines() if l.strip()]
check(lambda: sorted(seq) == sorted(J))
check(lambda: span(seq) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["jobs.csv"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T3PLN24"])), 3)]}


TASKS = [
    Task("T3LNG21", 3, "long", "A rate limiter redesigned on the third turn", (
        Step("Write ratelimit.py with a class Limiter(rate, burst): a token bucket per key. allow(key, now) returns "
             "True and takes a token when the key has one, else False. Each key starts with `burst` tokens and "
             "gains `rate` tokens per second, up to `burst`. `now` is in seconds (a float) and never goes back."),
        Step("Add per-key limits: Limiter.from_file(path) reads JSON like {\"default\": {\"rate\": R, \"burst\": B}, "
             "\"keys\": {\"api:\": {...}}}; a key uses the entry of the longest prefix it starts with, or the default. "
             "And allow(key, now, cost=1) takes `cost` tokens, refusing without taking any when there aren't enough."),
        Step("We're replacing the token bucket with a sliding-window log: Limiter(limit, window) lets a key use at "
             "most `limit` units in any `window` seconds. At time now, the allowed requests made after now - window "
             "count (one made exactly at now - window no longer does); a request of cost c counts c units; a refused "
             "request isn't recorded. Config entries become {\"limit\": N, \"window\": W}, with the same prefix rule. A "
             "cost above the key's limit raises ValueError. Add retry_after(key, now, cost=1): 0 if allow would "
             "succeed now, otherwise how many seconds until it would if nothing else arrived; it records nothing.")),
         setup_lng21, ideal_calls=12),
    Task("T3LNG22", 3, "long", "A notes command line with undo and tags", (
        Step("Write notes.py, a command line that keeps notes in notes.json in the current folder: `add TEXT` "
             "prints the new note's id (ids start at 1), `done ID` marks it done, `rm ID` deletes it, and `list` "
             "prints the open notes as `ID TEXT` in id order. An id that doesn't exist prints `no note ID` to stderr "
             "and exits with status 1."),
        Step("Add `undo`: it reverts the last change (add, done or rm), and repeating it goes further back. With "
             "nothing left to undo it prints `nothing to undo` to stderr and exits with status 1. A command that "
             "failed changed nothing, so it isn't undone. Ids are never reused, not even after an add is undone."),
        Step("Add tags: `tag ID WORD`, `untag ID WORD`, and `list --tag WORD` for the open notes with that tag. "
             "`list` shows a note's tags after its text as ` [a,b]`, sorted. undo covers tag and untag too, and "
             "undoing an rm brings the note back as it was. Also add `list --all`, which includes done notes, "
             "marked with an x after the id: `3 x TEXT`.")), setup_lng22, ideal_calls=14),
    Task("T3LNG23", 3, "long", "A Markdown table formatter over four turns", (
        Step("Write mdtable.py: `python3 mdtable.py FILE` reads a Markdown pipe table (a header row, a delimiter row "
             "of dashes, then the body rows; each line starts and ends with `|`) and prints it aligned: each cell's "
             "text trimmed and padded with spaces to its column's widest cell, written as `| a | b |` with one space "
             "on each side of every cell, and the delimiter row as dashes as wide as the column. sample.md is an "
             "example."),
        Step("Keep the alignment: a delimiter cell `:--` is left, `:-:` center and `--:` right (plain `---` is left). "
             "Pad the cells that way; center puts the odd space on the right. The delimiter row keeps its colons: "
             "`:----`, `:--:` or `---:`, as wide as the column."),
        Step("Now FILE is a whole Markdown document: rewrite it in place, formatting every table in it, and print "
             "nothing. Leave every other line exactly as it was, including tables inside ``` fenced blocks. A table "
             "starts at a line beginning with `|` whose next line is a delimiter row, and runs while lines begin "
             "with `|`. A `\\|` inside a cell is part of the text, not a column break (keep it written as `\\|`)."),
        Step("Two more rules: every column is at least 3 characters wide; and a body row with fewer cells than the "
             "header gets empty cells at the end. A row with more cells than its header is an error: print `line N: "
             "too many cells` (N is its line number in the file) to stderr, exit with status 1 and leave the file "
             "unchanged.")), setup_lng23, ideal_calls=14, heldout=True),
    Task("T3LNG24", 3, "long", "A user-data migration with merges by email", (
        Step("Write migrate.py: `python3 migrate.py IN OUT` converts users from the v1 format (users_v1.json is an "
             "example; leave it as it is) to v2: {\"version\": 2, \"users\": [...]}, where each user has id, first, "
             "last (the name split at its last space; a one-word name has last \"\"), email, roles (a sorted list "
             "without duplicates or blanks) and created as before."),
        Step("Add `python3 migrate.py IN OUT --dry-run`: print `N users` (how many it would write) and write "
             "nothing. IN may also be a v2 file; converting it again must change nothing."),
        Step("Now OUT is v3: {\"version\": 3, ...}. Emails are trimmed and lowercased. When several accounts share an "
             "email, keep the one created first (the lowest id on a tie), give it the roles of all of them, and list "
             "the ids it absorbed in its merged_ids (sorted); every user has merged_ids, [] when none. Users are "
             "sorted by id. IN may be v1, v2 or v3, and running it on its own output gives the same result.")),
         setup_lng24, ideal_calls=12),
    Task("T3PLN21", 3, "planning", "A delivery route under time windows", (Step(
        "route.json has today's deliveries: our van leaves the depot at the start time, drives the minutes in the "
        "table between places, and spends the service minutes at each stop. It must reach every stop no later than "
        "its closing time; if it arrives before the stop opens it waits until opening. Write ROUTE.txt with the "
        "stop names in the order to visit them, one per line, so that every stop is served in its window and the "
        "van is back at the depot as early as possible. Don't change route.json."),), setup_pln21, ideal_calls=4),
    Task("T3PLN22", 3, "planning", "The fewest exam slots under clashes and a seat limit", (Step(
        "enrolments.csv says which students sit which exams, and exams.json how many seats our hall has. Exams in "
        "the same slot sit in the hall together, so their students must fit in the seats, and no student may have "
        "two exams in one slot. Write SLOTS.txt with one line per slot listing its exams, separated by commas, "
        "using as few slots as possible. Don't change enrolments.csv or exams.json."),), setup_pln22, ideal_calls=4),
    Task("T3PLN23", 3, "planning", "Which orders to print for the most value on time", (Step(
        "orders.csv lists the orders waiting for our one press: hours of press time, the hour by which the "
        "customer needs it (from 0, now), and what it's worth to us. The press runs one order at a time without "
        "breaks; an order finished late is worth nothing, so we don't run those. Write PRESS.txt with the orders to "
        "run, in running order, one per line, so that each finishes by its due hour and the total value is as "
        "high as possible. Don't change orders.csv."),), setup_pln23, ideal_calls=4, heldout=True),
    Task("T3PLN24", 3, "planning", "Sequence print jobs through three machines", (Step(
        "jobs.csv lists seven print jobs and the minutes each needs on our three machines, which every job visits "
        "in the same order: print, then cut, then bind. Each machine handles one job at a time, and all jobs go "
        "through the machines in the same sequence. Write SEQUENCE.txt with the job ids in the order to run them, "
        "one per line, so that the last job leaves the binder as early as possible. Don't change jobs.csv."),),
         setup_pln24, ideal_calls=4),
]
