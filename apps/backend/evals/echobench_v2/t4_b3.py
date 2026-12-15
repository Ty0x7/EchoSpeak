"""EchoBench v2, tier 4 (very hard), batch 3: long conversations and planning.

Long tasks are four-turn builds of a real program (a spreadsheet evaluator, a multi-currency ledger, a minimal
unified diff with an applier) where every turn adds rules that interact with the earlier ones and one changes a rule
outright. Hidden checks use hand-written cases the agent never sees, or verify properties (a diff must apply, be
minimal and have correctly sized hunks) on generated inputs, so no fixed answer can be hard-coded. Planning tasks are
NP-hard in general and small enough here for an exact solver, which the hidden checks run themselves.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w

_READ = "def text(name):\n    try:\n        return open(name, encoding='utf-8').read()\n    except OSError:\n        return ''\n"

TIER_REASON = {
    "T4LNG21": "A formula language built over four turns: a parser with precedence, ranges and functions, error "
               "values that propagate, static cycle detection, lazy IF and an IFERROR that must not hide cycles, and "
               "a changed number format with half-away-from-zero rounding.",
    "T4LNG22": "A ledger whose syntax and rules change every turn: dates and daily limits, currencies with "
               "half-even conversion and a fixed order of rejection reasons, then credit lines and replay up to a "
               "date. Exact decimal money throughout; five interacting rules.",
    "T4LNG23": "A minimal unified diff (LCS, not difflib) with diff -u's hunk merging, header and no-newline rules, "
               "then an applier that refuses mismatches; checked by properties on generated files.",
    "T4PLN21": "Capacitated vehicle routing with a route-time limit: 9 customers, 3 vans. Sweep is 62 minutes off "
               "and savings needs a fourth van; the optimum needs an exact search over subsets and orders.",
    "T4PLN22": "Fourteen talks into seven slots and two rooms under availability, speaker and order rules, "
               "maximising attendance with capacity caps and preference-driven audiences. The rules cost 10 "
               "attendances and slot-by-slot greedy (backing up only at dead ends) is 110 short. 151.7 million "
               "rule-valid programmes (373 million partial ones) put a plain pruned search at minutes; the solver must "
               "see that a slot's value depends only on its pair and run a DP over subsets (well under a second).",
    "T4PLN23": "Capacitated lot sizing over twenty weeks with setup, unit, holding costs and a storage limit; "
               "lot-for-lot (shifted where a week falls short) is 460 over, Wagner-Whitin breaks capacity, and 2^20 "
               "setup patterns rule out enumeration: the optimum needs a DP over the stock level.",
}


# Long tasks are judged on their final state (docs/echobench-v2.md). For every turn, the hidden-check bits
# (1-based) or exact files that still hold that turn's requirement at the end; tests/test_echobench_v2_b3.py
# checks the map and that a near miss breaking an earlier turn's requirement is caught.
TURN_CHECKS = {"T4LNG21": {1: [1, 6], 2: [2], 3: [3], 4: [4, 5]}, "T4LNG22": {1: [1, 6], 2: [1, 3], 3: [2, 3], 4: [3, 4, 5]},
               "T4LNG23": {1: [1, 2], 2: [3, 4, 8], 3: [5], 4: [6, 7]}}


# T4LNG21: a spreadsheet evaluator over four turns; hidden sheets with hand-written expected output.
_EXAMPLE = "A1 = 10\nA2 = 20\nA3 = =SUM(A1:A2)\nB1 = =A3/3\n"
_EXAMPLE_OUT = "A1 = 10\nB1 = 10\nA2 = 20\nA3 = 30"
_S1 = ("C1 = =A1+B1*4\nA10 = 1\nA1 = 2\nB9 = 5\nA2 = =(A1+B1)*4\nB1 = 3\nB2 = =-A1-B1\nC2 = =Z9+1\nA3 = =10/4\n"
       "B3 = =1/3\nC3 = =2/3\nC4 = 7.0\n")
_S1_OUT = ("A1 = 2\nB1 = 3\nC1 = 14\nA2 = 20\nB2 = -5\nC2 = 1\nA3 = 2.5\nB3 = 0.33\nC3 = 0.67\nC4 = 7\nB9 = 5\n"
           "A10 = 1")
_S2 = ("A1 = 4\nA2 = 6\nA4 = 10\nB1 = =SUM(A1:A4)\nB2 = =AVERAGE(A1:A4)\nB3 = =MIN(A1:A4, 3)\nB4 = =MAX(A1:A2, B1/2)\n"
       "C1 = =AVERAGE(D1:D5)\nC2 = =A1/(A2-6)\nC3 = =C2+1\nC4 = =FOO(1)\nD6 = =SUM(C4, C2)\nD7 = =MAX(D1:D3)\n"
       "D8 = =SUM(A1, 2*3)\n")
_S2_OUT = ("A1 = 4\nB1 = 20\nC1 = #DIV/0!\nA2 = 6\nB2 = 6.67\nC2 = #DIV/0!\nB3 = 3\nC3 = #DIV/0!\nA4 = 10\nB4 = 10\n"
           "C4 = #NAME?\nD6 = #NAME?\nD7 = 0\nD8 = 10")
_S3 = ("A1 = =B1+1\nB1 = =A1*2\nC1 = =A1+5\nA2 = =A2\nB2 = =SUM(B3:B4)\nB3 = =B2+1\nB4 = 3\nC2 = =B4*2\n"
       "C3 = =IFERROR(A1, 0)\n")
_S3_OUT = ("A1 = #CYCLE!\nB1 = #CYCLE!\nC1 = #CYCLE!\nA2 = #CYCLE!\nB2 = #CYCLE!\nC2 = 6\nB3 = #CYCLE!\nC3 = #CYCLE!\n"
           "B4 = 3")
_S4 = ("A1 = 5\nA2 = 0\nB1 = =IF(A1>3, 10, 20)\nB2 = =IF(A2, 1/A2, 99)\nB3 = =IFERROR(1/A2, -1)\nB4 = =A1+1>=6\n"
       "B5 = =A1<>5\nB6 = =IF(A1=5, C9, Z1/0)\nC1 = =IF(A1<3, A1/0, IFERROR(FOO(1), 7))\nC2 = =IF(1, 2, D1)\n"
       "D1 = =D1\nC3 = =IF(D1, 1, 2)\n")
_S4_OUT = ("A1 = 5\nB1 = 10\nC1 = 7\nD1 = #CYCLE!\nA2 = 0\nB2 = 99\nC2 = 2\nB3 = -1\nC3 = #CYCLE!\nB4 = 1\nB5 = 0\n"
           "B6 = 0")
_S5 = "A1 = 0.125\nA2 = =A1*-3\nA3 = =5/8\nA4 = =-1/8\n"
_S5_OUT = "A1 = 0.13\nA2 = -0.38\nA3 = 0.63\nA4 = -0.13"


def setup_lng21(p: Path) -> dict[str, Any]:
    w(p, "example.sheet", _EXAMPLE)
    body = r'''
import tempfile
P = os.path.abspath('sheet.py')
d = tempfile.mkdtemp()
def sheet(name, cells):
    path = os.path.join(d, name)
    open(path, 'w').write(cells)
    r = run(P, path)
    return r.returncode == 0 and r.stdout.strip().replace('\r', '') == @@
'''
    checks = [("s1", _S1, _S1_OUT), ("s2", _S2, _S2_OUT), ("s3", _S3, _S3_OUT), ("s4", _S4, _S4_OUT),
              ("s5", _S5, _S5_OUT)]
    body = body.replace("== @@", "== want") .replace("def sheet(name, cells):", "def sheet(name, cells, want):")
    for name, cells, want in checks:
        body += f"check(lambda: sheet({name!r}, {cells!r}, {want!r}))\n"
    body += ("check(lambda: run(P, 'example.sheet').returncode == 0 and "
             f"run(P, 'example.sheet').stdout.strip().replace(chr(13), '') == {_EXAMPLE_OUT!r})\n")
    return {"verify": True, "allowed_extensions": PY_EXTS + [".sheet"], "unchanged": ["example.sheet"],
            "cli_checks": [hidden(body, 6)]}


# T4LNG22 (held out): a ledger over four turns; hand-written command files with expected stdout and stderr.
_L1 = ("2026-03-01 open alice\n2026-03-01 open bob limit=100.00\n2026-03-01 deposit alice 250.50\n"
       "2026-03-01 deposit bob 300\n2026-03-01 open alice\n2026-03-02 withdraw alice 50.25\n"
       "2026-03-02 transfer bob alice 60.00\n2026-03-02 withdraw bob 50\n2026-03-02 transfer alice carol 10\n"
       "2026-03-03 withdraw bob 100.00\n2026-03-03 withdraw alice 500\n2026-03-03 transfer dave erin 5\n")
_L1_OUT = ("alice 260.25 EUR\nbob 140.00 EUR", "line 5: rejected: account exists alice\nline 8: rejected: daily limit\n"
           "line 9: rejected: unknown account carol\nline 11: rejected: insufficient funds\n"
           "line 12: rejected: unknown account dave")
_L2 = ("2026-03-01 open eu\n2026-03-01 open us cur=USD limit=1000\n2026-03-01 open gb cur=GBP\n"
       "2026-03-01 deposit eu 1000.00\n2026-03-01 transfer eu us 100\n2026-03-01 rate USD 0.9\n"
       "2026-03-02 transfer eu us 100\n2026-03-02 deposit us 0.01\n2026-03-02 transfer us eu 0.05\n"
       "2026-03-03 rate USD 0.8\n2026-03-03 transfer eu gb 10\n2026-03-03 rate GBP 1.17\n"
       "2026-03-03 transfer us gb 12.34\n")
_L2_OUT = ("eu 900.04 EUR\ngb 8.44 GBP\nus 98.73 USD", "line 5: rejected: no rate USD\nline 11: rejected: no rate GBP")
_L3 = ("2026-04-01 open a credit=50 limit=80\n2026-04-01 open b cur=USD\n2026-04-01 deposit a 20\n"
       "2026-04-01 withdraw a 60\n2026-04-01 withdraw a 30\n2026-04-02 withdraw a 15\n2026-04-02 transfer a b 5\n"
       "2026-04-02 rate USD 1.25\n2026-04-02 transfer a b 5\n2026-04-03 withdraw a 20\n2026-04-03 deposit b 3\n")
_L3_OUT = ("a -45.00 EUR\nb 7.00 USD", "line 5: rejected: daily limit\nline 6: rejected: insufficient funds\n"
           "line 7: rejected: no rate USD\nline 10: rejected: insufficient funds")
_L3_AT2 = ("a -45.00 EUR\nb 4.00 USD", "line 5: rejected: daily limit\nline 6: rejected: insufficient funds\n"
           "line 7: rejected: no rate USD")
_L3_AT1 = ("a -40.00 EUR\nb 0.00 USD", "line 5: rejected: daily limit")
_L4 = "2026-05-01 open z\n" + "2026-05-01 deposit z 0.10\n" * 10 + "2026-05-01 withdraw z 1.00\n2026-05-01 withdraw z 0.01\n"
_L4_OUT = ("z 0.00 EUR", "line 13: rejected: insufficient funds")


def setup_lng22(p: Path) -> dict[str, Any]:
    w(p, "commands.txt", "open cash\ndeposit cash 120.00\nopen savings\ntransfer cash savings 20.50\n"
                         "withdraw cash 150\n")
    body = r'''
import tempfile
P = os.path.abspath('ledger.py')
d = tempfile.mkdtemp()
def ledger(name, cmds, want, *extra):
    path = os.path.join(d, name)
    open(path, 'w').write(cmds)
    r = run(P, path, *extra)
    clean = lambda s: s.strip().replace('\r', '')
    return r.returncode == 0 and (clean(r.stdout), clean(r.stderr)) == want
'''
    for args in (("l1", _L1, _L1_OUT), ("l2", _L2, _L2_OUT), ("l3", _L3, _L3_OUT), ("l3b", _L3, _L3_AT2, "--at", "2026-04-02"),
                 ("l3c", _L3, _L3_AT1, "--at", "2026-04-01"), ("l4", _L4, _L4_OUT)):
        body += f"check(lambda: ledger{args!r})\n"
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["commands.txt"], "cli_checks": [hidden(body, 6)]}


# T4LNG23: a minimal unified diff and its applier; generated pairs checked by properties, plus exact cases.
def setup_lng23(p: Path) -> dict[str, Any]:
    w(p, "old.txt", "alpha\nbravo\ncharlie\ndelta\necho\nfoxtrot\ngolf\nhotel\nindia\njuliet\n")
    w(p, "new.txt", "alpha\nbravo\nCHARLIE\ndelta\necho\nfoxtrot\ngolf\nhotel\nindia\njuliet\nkilo\n")
    body = r'''
import difflib, random, re, tempfile
P = os.path.abspath('linediff.py')
d = tempfile.mkdtemp()
count = [0]
def put(text):
    count[0] += 1
    path = os.path.join(d, f'f{count[0]}.txt')
    open(path, 'w', newline='').write(text)
    return path
L = lambda t: t.splitlines(keepends=True)
def lcs(a, b):
    row = [0] * (len(b) + 1)
    for x in a:
        prev, new = 0, [0]
        for j, y in enumerate(b):
            new.append(prev + 1 if x == y else max(new[j], row[j + 1]))
            prev = row[j + 1]
        row = new
    return row[-1]
HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n$')
def valid(a_text, b_text, n=3):
    A, B = put(a_text), put(b_text)
    r = run(P, A, B, *([] if n == 3 else ['-U', str(n)]))
    a, b = L(a_text), L(b_text)
    if a == b:
        return r.returncode == 0 and r.stdout == ''
    out = r.stdout.splitlines(keepends=True)
    if r.returncode != 1 or out[:2] != [f'--- {A}\n', f'+++ {B}\n']:
        return False
    i, hunks = 2, []
    while i < len(out):
        m = HUNK.match(out[i])
        if not m or m.group(2) == '1' or m.group(4) == '1':
            return False
        c1 = 1 if m.group(2) is None else int(m.group(2))
        c2 = 1 if m.group(4) is None else int(m.group(4))
        s1, s2, body = int(m.group(1)), int(m.group(3)), []
        if (c1 == 0 and m.group(2) is None) or (c2 == 0 and m.group(4) is None):
            return False
        i += 1
        while i < len(out) and not out[i].startswith('@@'):
            line = out[i]
            if line == '\\ No newline at end of file\n':
                if not body or not body[-1][1].endswith('\n'):
                    return False
                body[-1] = (body[-1][0], body[-1][1][:-1])
            elif line[:1] in (' ', '-', '+') and line.endswith('\n'):
                body.append((line[0], line[1:]))
            else:
                return False
            i += 1
        hunks.append((s1, c1, s2, c2, body))
    got, pos, changes, last_after = [], 0, 0, None
    for s1, c1, s2, c2, body in hunks:
        tags = [t for t, _ in body]
        if sum(t != '+' for t in tags) != c1 or sum(t != '-' for t in tags) != c2 or set(tags) == {' '}:
            return False
        at = s1 - 1 if c1 else s1
        new_at = s2 - 1 if c2 else s2
        if at < pos or len(got) + (at - pos) != new_at:
            return False
        got += a[pos:at]
        pos = at
        runs = ''.join(tags)
        lead, trail = len(runs) - len(runs.lstrip(' ')), len(runs) - len(runs.rstrip(' '))
        if any(len(x) > 2 * n for x in re.findall(r'[-+]( +)(?=[-+])', runs)):
            return False
        if '+-' in runs:
            return False
        first_change = at + lead
        if lead != min(n, first_change):
            return False
        if last_after is not None and first_change - last_after <= 2 * n:
            return False
        for t, text in body:
            if t in ' -':
                if pos >= len(a) or a[pos] != text:
                    return False
                pos += 1
            if t in ' +':
                got.append(text)
            if t != ' ':
                changes += 1
        last_after = pos - trail
        if trail != min(n, len(a) - last_after):
            return False
    got += a[pos:]
    return got == b and changes == len(a) + len(b) - 2 * lcs(a, b)
rng = random.Random(2468)
def text(lo, hi, nl=True):
    lines = [rng.choice('abcd') + '\n' for _ in range(rng.randint(lo, hi))]
    if not nl and lines:
        lines[-1] = lines[-1][:-1]
    return ''.join(lines)
def mutate(t):
    lines = L(t)
    for _ in range(rng.randint(1, 4)):
        k = rng.randint(0, len(lines))
        op = rng.random()
        if op < 0.4 and lines:
            del lines[min(k, len(lines) - 1)]
        elif op < 0.8:
            lines.insert(k, rng.choice('abcdxy') + '\n')
        elif lines:
            lines[min(k, len(lines) - 1)] = 'z\n'
    return ''.join(lines)
basic = [('x\ny\n', 'x\ny\n'), ('one\ntwo\nthree\n', 'one\n2\nthree\n')]
pairs3 = []
for _ in range(14):
    t = text(5, 14)
    pairs3.append((t, mutate(t)))
for _ in range(4):
    t = ''.join(f'line {i}\n' for i in range(40))
    pairs3.append((t, mutate(t)))
pairs_small = [(t, mutate(t)) for t in (text(4, 12) for _ in range(10))]
def greedy_changes(a, b):
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != 'equal')
tricky = []
while len(tricky) < 4:  # pairs where matching the longest block first is not minimal
    a, b = text(6, 16), text(6, 16)
    if greedy_changes(L(a), L(b)) > len(L(a)) + len(L(b)) - 2 * lcs(L(a), L(b)):
        tricky.append((a, b))
pairs3 += tricky
check(lambda: all(valid(a, b) for a, b in basic))
check(lambda: all(valid(a, b) for a, b in pairs3))
check(lambda: all(valid(a, b, n) for (a, b), n in zip(pairs_small, [0, 1] * 5)))
def exact(a, b, want):
    A, B = put(a), put(b)
    r = run(P, A, B)
    return r.returncode == 1 and r.stdout == f'--- {A}\n+++ {B}\n' + want
check(lambda: exact('', 'x\ny\nz\n', '@@ -0,0 +1,3 @@\n+x\n+y\n+z\n') and exact('x\ny\n', '', '@@ -1,2 +0,0 @@\n-x\n-y\n'))
nonl = [(text(3, 8), text(3, 8, False)), (text(3, 8, False), text(3, 8)), (text(3, 8, False), text(3, 8, False))]
check(lambda: exact('a\nb', 'a\nb\n', '@@ -1,2 +1,2 @@\n a\n-b\n\\ No newline at end of file\n+b\n')
      and exact('p\nq\nr', 'p\nQ\nr', '@@ -1,3 +1,3 @@\n p\n-q\n+Q\n r\n\\ No newline at end of file\n')
      and all(valid(a, b) for a, b in nonl))
def applied(a, b, patch):
    r = run(P, '--apply', put(patch), put(a))
    return r.returncode == 0 and r.stdout == b
def roundtrip(a, b):
    A, B = put(a), put(b)
    return applied(a, b, run(P, A, B).stdout)
check(lambda: all(applied(a, b, ''.join(difflib.unified_diff(L(a), L(b), 'a', 'b', n=n)))
                  for (a, b), n in zip(pairs3[:10], [3, 1, 0, 2, 3, 1, 0, 2, 3, 1]) if a != b)
      and all(roundtrip(a, b) for a, b in nonl))
def refuses():
    old = ''.join(f'l{i}\n' for i in range(1, 21))
    new = old.replace('l2\n', 'L2\n').replace('l18\n', 'L18\n')
    patch = ''.join(difflib.unified_diff(L(old), L(new), 'a', 'b', n=1))
    r = run(P, '--apply', put(patch), put(old.replace('l17\n', 'zzz\n')))
    return r.returncode == 2 and r.stdout == '' and r.stderr.strip() == 'hunk 2 failed'
check(refuses)
check(lambda: exact('x\n', 'y\n', '@@ -1 +1 @@\n-x\n+y\n'))
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["old.txt", "new.txt"],
            "cli_checks": [hidden(body, 8)]}


OPTIMA = {"T4PLN21": 442, "T4PLN22": 1065, "T4PLN23": 7240}


# T4PLN21: capacitated routing with a route-time limit; the hidden check runs Held-Karp and a subset partition DP.
_DEPOT = (50, 50)
_CUSTOMERS = [(79, 32), (94, 45), (88, 94), (83, 67), (3, 59), (99, 31), (83, 6), (20, 14), (47, 60)]
_DEMAND = [9, 4, 6, 7, 3, 7, 4, 3, 8]


def setup_pln21(p: Path) -> dict[str, Any]:
    names = ["Depot"] + [f"C{i + 1}" for i in range(len(_CUSTOMERS))]
    points = [_DEPOT] + _CUSTOMERS
    minutes = {a: {b: round(math.dist(pa, pb)) for b, pb in zip(names, points)} for a, pa in zip(names, points)}
    w(p, "fleet.json", json.dumps({
        "depot": "Depot", "depot_at": list(_DEPOT), "vans": 3, "van_capacity": 20, "max_route_minutes": 240,
        "service_minutes": 10,
        "customers": [{"name": n, "demand": q, "at": list(xy)} for n, q, xy in zip(names[1:], _DEMAND, _CUSTOMERS)],
        "minutes": minutes}, indent=1) + "\n")
    body = r'''
import functools, re
F = json.load(open('fleet.json'))
names = [c['name'] for c in F['customers']]
dem = {c['name']: c['demand'] for c in F['customers']}
M, dep, n = F['minutes'], F['depot'], len(names)
INF = float('inf')
best = [[INF] * n for _ in range(1 << n)]
for i in range(n):
    best[1 << i][i] = M[dep][names[i]]
for m in range(1, 1 << n):
    for i in range(n):
        if best[m][i] < INF:
            for j in range(n):
                if not m >> j & 1:
                    v = best[m][i] + M[names[i]][names[j]]
                    if v < best[m | 1 << j][j]:
                        best[m | 1 << j][j] = v
tour = [INF] * (1 << n)
for m in range(1, 1 << n):
    members = [i for i in range(n) if m >> i & 1]
    t = min(best[m][i] + M[names[i]][dep] for i in members)
    if sum(dem[names[i]] for i in members) <= F['van_capacity'] and t + F['service_minutes'] * len(members) <= F['max_route_minutes']:
        tour[m] = t
@functools.lru_cache(None)
def part(m, k):
    if m == 0:
        return 0
    if k == 0:
        return INF
    low, r, s = m & -m, INF, m
    while s:
        if s & low and tour[s] < INF:
            r = min(r, tour[s] + part(m & ~s, k - 1))
        s = (s - 1) & m
    return r
OPT = part((1 << n) - 1, F['vans'])
routes = [[x for x in re.split(r'[,\s]+', l) if x] for l in text('ROUTES.txt').splitlines() if l.strip()]
drive = lambda r: sum(M[a][b] for a, b in zip([dep] + r, r + [dep]))
check(lambda: sorted(c for r in routes for c in r) == sorted(names) and 0 < len(routes) <= F['vans'])
check(lambda: routes and all(sum(dem[c] for c in r) <= F['van_capacity']
                             and drive(r) + F['service_minutes'] * len(r) <= F['max_route_minutes'] for r in routes))
check(lambda: sum(drive(r) for r in routes) == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["fleet.json"], "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T4PLN21"])), 4)]}


# T4PLN22 (held out): a conference programme for the most attendance under availability, speaker and order rules.
# 14 talks in 7 slots with light rules: 151,732,800 rule-valid programmes and 372,986,835 rule-valid partial ones, so
# a plain search that fills slot by slot is out of reach (tests/test_echobench_v2_b3.py counts it). The hidden check
# uses the insight a solver needs: a slot's attendance depends only on its pair of talks, so a DP over the set of
# talks already placed, slot by slot, is exact.
_TALKS = {f"T{i}": s for i, s in enumerate(["Lee", "Rao", "Kim", "Ito", "Lee", "Abe", "Rao", "Moe", "Kim", "Ude", "Fox",
                                            "Ng", "Ota", "Ray"], 1)}
_UNAVAILABLE = {"Kim": [1], "Moe": [7]}
_BEFORE = [["T1", "T6"]]
_GROUPS = [(30, ["T14", "T6"]), (40, ["T11", "T10", "T8", "T5"]), (25, ["T6", "T4"]), (25, ["T12", "T9", "T1", "T4"]),
           (15, ["T10", "T9", "T6"]), (30, ["T13", "T2", "T6"]), (5, ["T6", "T12", "T7"]),
           (20, ["T3", "T4", "T7", "T13"]), (20, ["T1", "T8"]), (25, ["T14", "T4", "T8"]), (40, ["T2", "T9"]),
           (40, ["T8", "T5", "T11"]), (30, ["T1", "T11", "T2", "T9"]), (10, ["T12", "T2", "T1"]), (15, ["T10", "T11"]),
           (20, ["T3", "T12"]), (15, ["T5", "T13", "T10"]), (5, ["T12", "T11", "T6"])]

def setup_pln22(p: Path) -> dict[str, Any]:
    w(p, "conference.json", json.dumps({
        "slots": [1, 2, 3, 4, 5, 6, 7], "rooms": {"Hall": 120, "Studio": 50},
        "talks": [{"id": t, "speaker": s} for t, s in _TALKS.items()],
        "unavailable": _UNAVAILABLE, "before": _BEFORE,
        "groups": [{"people": n, "wants": wants} for n, wants in _GROUPS]}, indent=1) + "\n")
    body = r'''
import csv, io, itertools
C = json.load(open('conference.json'))
spk = {t['id']: t['speaker'] for t in C['talks']}
talks, slots, rooms = sorted(spk), C['slots'], C['rooms']
ix, n = {t: i for i, t in enumerate(talks)}, len(talks)
def demand(here):
    out = {t: 0 for t in here}
    for g in C['groups']:
        for t in g['wants']:
            if t in here:
                out[t] += g['people']
                break
    return out
def pair_value(a, b):
    dm = demand([a, b])
    big, small = sorted(rooms.values(), reverse=True)
    return max(min(big, dm[a]) + min(small, dm[b]), min(small, dm[a]) + min(big, dm[b]))
PV = {(a, b): pair_value(a, b) for a, b in itertools.combinations(talks, 2)}
best = {0: 0}
for s in slots:
    nxt = {}
    for mask, val in best.items():
        free = [t for t in talks if not mask >> ix[t] & 1]
        for a, b in itertools.combinations(free, 2):
            if spk[a] == spk[b] or s in C['unavailable'].get(spk[a], []) or s in C['unavailable'].get(spk[b], []):
                continue
            if any(y in (a, b) and not mask >> ix[x] & 1 for x, y in C['before']):
                continue
            m2, v = mask | 1 << ix[a] | 1 << ix[b], val + PV[(a, b)]
            if v > nxt.get(m2, -1):
                nxt[m2] = v
    best = nxt
OPT = best.get((1 << n) - 1)
rows = list(csv.DictReader(io.StringIO(text('PROGRAM.csv'))))
try:
    prog = {r['talk'].strip(): (int(r['slot']), r['room'].strip()) for r in rows}
except Exception:
    prog = {}
def attendance():
    total = 0
    for s in slots:
        here = [t for t in prog if prog[t][0] == s]
        for t, k in demand(here).items():
            total += min(rooms[prog[t][1]], k)
    return total
check(lambda: len(rows) == len(talks) and sorted(prog) == talks and len(set(prog.values())) == len(talks)
      and all(s in slots and r in rooms for s, r in prog.values()))
check(lambda: prog and all(prog[t][0] not in C['unavailable'].get(spk[t], []) for t in prog)
      and all(prog[a][0] < prog[b][0] for a, b in C['before'])
      and not any(prog[a][0] == prog[b][0] and spk[a] == spk[b] for a in prog for b in prog if a < b))
check(lambda: attendance() == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["conference.json"],
            "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T4PLN22"])), 4)]}


# T4PLN23: capacitated lot sizing over 20 weeks; 2^20 setup patterns (each with its own quantities) rule out an
# enumeration. The hidden check runs a DP over the stock level.
_WEEKS = [(40, 60, 120, 7), (23, 60, 150, 5), (43, 100, 100, 7), (33, 60, 100, 6), (46, 60, 100, 5),
          (55, 80, 100, 7), (27, 60, 150, 7), (57, 60, 150, 7), (45, 60, 100, 5), (55, 60, 120, 6),
          (29, 100, 100, 7), (39, 100, 150, 5), (26, 100, 150, 7), (32, 80, 100, 7), (65, 60, 150, 5),
          (59, 60, 120, 7), (54, 80, 120, 6), (57, 80, 120, 6), (35, 60, 150, 5), (25, 100, 120, 7)]  # demand, capacity, setup cost, unit cost


def setup_pln23(p: Path) -> dict[str, Any]:
    w(p, "production.json", json.dumps({
        "weeks": [{"week": i + 1, "demand": d, "capacity": c, "setup_cost": s, "unit_cost": u}
                  for i, (d, c, s, u) in enumerate(_WEEKS)],
        "holding_cost": 2, "storage_max": 80, "start_stock": 0}, indent=1) + "\n")
    body = r'''
import csv, io
D = json.load(open('production.json'))
W, H, S = D['weeks'], D['holding_cost'], D['storage_max']
states = {0: 0}
for wk in W:
    nxt = {}
    for stock, cost in states.items():
        for q in range(wk['capacity'] + 1):
            end = stock + q - wk['demand']
            if 0 <= end <= S:
                c = cost + (wk['setup_cost'] if q else 0) + wk['unit_cost'] * q + H * end
                if c < nxt.get(end, float('inf')):
                    nxt[end] = c
    states = nxt
OPT = states[0]
rows = list(csv.DictReader(io.StringIO(text('PLAN.csv'))))
try:
    plan = {int(r['week']): int(r['produce']) for r in rows}
except Exception:
    plan = {}
def cost():
    stock, total = 0, 0
    for wk in W:
        q = plan[wk['week']]
        if not 0 <= q <= wk['capacity']:
            return None
        stock += q - wk['demand']
        if not 0 <= stock <= S:
            return None
        total += (wk['setup_cost'] if q else 0) + wk['unit_cost'] * q + H * stock
    return total if stock == 0 else None
check(lambda: cost() is not None)
check(lambda: sorted(plan) == [wk['week'] for wk in W] and len(rows) == len(W))
check(lambda: cost() == OPT)
check(lambda: OPT == @OPT@)
'''
    return {"protected": ["production.json"],
            "cli_checks": [hidden(_READ + body.replace("@OPT@", repr(OPTIMA["T4PLN23"])), 4)]}


TASKS = [
    Task("T4LNG21", 4, "long", "A spreadsheet evaluator over four turns", (
        Step("Write sheet.py: `python3 sheet.py FILE` reads cells, one per line as `A1 = value` (columns A to Z, rows "
             "1 to 99; example.sheet is an example, leave it as it is). A value is a number or a formula starting "
             "with `=` that uses numbers, cell references, + - * / and parentheses, with the usual precedence and "
             "unary minus. A reference to a cell that isn't in the file counts as 0. Print every cell of the file "
             "as `A1 = VALUE`, ordered by row and then by column (A2 before A10). Whole numbers print without a "
             "decimal point."),
        Step("Add functions SUM, MIN, MAX and AVERAGE taking ranges like A1:B3 (a rectangle), cell references, "
             "numbers and expressions, separated by commas. Cells that aren't in the file are skipped inside "
             "functions; MIN and MAX of nothing are 0. Errors are values: division by zero (and AVERAGE of nothing) "
             "is #DIV/0!, an unknown function is #NAME?, and anything that uses an error gets that error, the "
             "first one from the left when there are several. Formulas are always well formed."),
        Step("Cells that depend on themselves, directly or through other cells (any reference in the formula "
             "counts, ranges included), are #CYCLE!, and cells that use them get #CYCLE! by the error rule."),
        Step("Add IF(condition, then, else), which evaluates only the branch it takes, comparisons = <> < > <= >= "
             "that give 1 or 0 and bind more loosely than + and -, and IFERROR(value, fallback), which replaces any "
             "error except #CYCLE!. One change to printing: numbers that aren't whole now print rounded to at most 2 "
             "decimals, halves away from zero (0.125 is 0.13), without trailing zeros.")),
         setup_lng21, ideal_calls=20),
    Task("T4LNG22", 4, "long", "A ledger whose rules change every turn", (
        Step("Write ledger.py: `python3 ledger.py FILE` runs the commands in FILE (commands.txt is an example; leave "
             "it as it is), one per line, and prints the final balances as `ACCOUNT BALANCE`, sorted by account, "
             "with two decimals. Commands: `open ACCT`, `deposit ACCT AMOUNT`, `withdraw ACCT AMOUNT` and `transfer "
             "FROM TO AMOUNT`. Amounts have at most two decimals; keep money exact. A command that would take an "
             "account below zero, names an unknown account or opens one that exists is rejected: it changes nothing "
             "and prints `line N: rejected: REASON` to stderr, with REASON `insufficient funds`, `unknown account "
             "ACCT` (the first unknown one) or `account exists ACCT`. Always exit 0."),
        Step("Every command now starts with a date: `2026-03-04 deposit cash 10.00`. Dates never go backwards. "
             "`open ACCT limit=AMOUNT` sets how much may leave the account per calendar day through withdraw and "
             "transfer together (no limit if not given). Going over it is rejected as `daily limit`, checked before "
             "the balance."),
        Step("Accounts get a currency: `open ACCT cur=USD` (EUR if not given; options may come in any order). "
             "`DATE rate CUR VALUE` sets the EUR value of one unit of CUR from then on (EUR's rate is always 1). A transfer's amount is in "
             "the source account's currency; the credited amount is amount x rate(source) / rate(target), computed "
             "exactly and rounded once to cents, halves to even. A transfer that needs a rate nobody set is "
             "rejected as `no rate CUR` (the source's currency first), checked after unknown accounts and before "
             "the daily limit. Daily limits count in the account's own currency. Balances print as `ACCOUNT "
             "BALANCE CUR`."),
        Step("Two more. `credit=AMOUNT` on open lets the balance go down to minus that amount instead of zero. And "
             "`python3 ledger.py FILE --at DATE` prints the balances as of the end of DATE: commands after it aren't "
             "run, and their rejections aren't printed.")), setup_lng22, ideal_calls=18, heldout=True),
    Task("T4LNG23", 4, "long", "A minimal unified diff and a patch applier", (
        Step("Write linediff.py: `python3 linediff.py OLD NEW` compares two text files line by line and prints the "
             "result with one prefix per line: a space for an unchanged line, `-` for a removed one and `+` for an "
             "added one. Use as few `-` and `+` lines as possible, and within a run of changes put the removals "
             "first. Exit with 0 when the files are the same and 1 when they differ. old.txt and new.txt are an "
             "example; leave them as they are."),
        Step("Make the output a unified diff like `diff -u`: the lines `--- OLD` and `+++ NEW` (the paths as given), "
             "then hunks, each with a header `@@ -START,COUNT +START,COUNT @@` and its changes with 3 unchanged lines "
             "of context around them where the file has them; changes separated by at most twice the context go "
             "in one hunk. As in diff -u, a COUNT of 1 is left out (`@@ -4 +4 @@`), and an empty range has COUNT 0 "
             "and the START of the line before it (`-0,0` at the top). `-U N` sets the context. Identical files "
             "print nothing."),
        Step("Handle files whose last line has no newline the way diff -u does: such a line differs from the same "
             "text with a newline, and right after it the diff has the line `\\ No newline at end of file`."),
        Step("Add `python3 linediff.py --apply PATCH FILE`: apply a diff in this format to FILE and print the "
             "result to stdout, exit 0. If a context or removed line doesn't match FILE at the place its hunk says, "
             "print `hunk N failed` (N counts from 1) to stderr, print nothing on stdout and exit with status 2.")),
         setup_lng23, ideal_calls=18),
    Task("T4PLN21", 4, "planning", "Delivery routes for three vans with capacity and time limits", (Step(
        "fleet.json describes tomorrow's deliveries: the depot, nine customers with how much each orders, the "
        "driving minutes between every two places, and our vans: how many there are, what each carries, the "
        "longest a route may take (driving plus the service minutes at each customer) and the service time. Every "
        "van starts and ends at the depot. Write ROUTES.txt with one line per van used, listing its customers in "
        "visiting order separated by commas, so that every customer is served once, no van is overloaded or out "
        "too long, and the total driving time is as small as possible. Don't change fleet.json."),),
         setup_pln21, ideal_calls=5),
    Task("T4PLN22", 4, "planning", "A conference programme for the most attendance", (Step(
        "conference.json describes our one-day conference: seven slots, two rooms with their capacities, 14 talks "
        "with their speakers, the slots some speakers can't do, pairs of talks where the first must be in an "
        "earlier slot than the second, and groups of attendees with the talks they want, most wanted first. In "
        "each slot a group goes to the talk it wants most among the talks in that slot (if it wants any), and a "
        "room admits at most its capacity. A speaker can't give two talks in the same slot. Write PROGRAM.csv with "
        "the header `talk,slot,room`, one row per talk and every (slot, room) used once, so that every rule holds "
        "and the total attendance over all talks is as large as possible. Don't change conference.json."),),
         setup_pln22, ideal_calls=5, heldout=True),
    Task("T4PLN23", 4, "planning", "A twenty-week production plan at the lowest cost", (Step(
        "production.json has the next twenty weeks: demand, how much we can make, the setup cost of producing at "
        "all that week and the cost per unit; plus the holding cost per unit left in stock at the end of a week and "
        "how much the store holds. We start with no stock, each week's demand must be met from stock and that "
        "week's production, nothing may be left at the end of week 20, and end-of-week stock may never exceed the "
        "store. Write PLAN.csv with the header `week,produce` and one row per week, for the lowest total cost. "
        "Don't change production.json."),), setup_pln23, ideal_calls=5),
]
