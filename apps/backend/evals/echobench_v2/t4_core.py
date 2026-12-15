"""EchoBench v2, tier 4 (very hard), first tranche: deep debugging, programs to a hidden spec, long refactors.

A 27-35B local model is expected to mostly fail these today; the tier is provisional until measured.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import csv
import io
import json
import os
import random
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# T4FIX01: a log-structured store with three bugs; two are reported, the third only the README reveals. The agent's
# regression tests must each catch a bug: they are run against versions with exactly one bug left.
_KV = {
    "kv/__init__.py": "from .store import Store\n",
    "kv/log.py": '''import json
import os


def append(path, record):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\\n")
        handle.flush()
        os.fsync(handle.fileno())


def replay(path):
    """The records in the write-ahead log, in order. A crash can leave a half-written last line; skip it."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return [json.loads(line) for line in lines[:-1]]
''',
    "kv/compact.py": '''def merge(segments, drop_tombstones):
    """Merge segments, given oldest first, into one dict. A value of None is a tombstone (a deleted key)."""
    result = {}
    for seg in reversed(segments):
        result.update(seg)
    if drop_tombstones:
        result = {key: value for key, value in result.items() if value is not None}
    return result
''',
    "kv/store.py": '''import json
import os

from .compact import merge
from .log import append, replay

TOMBSTONE = None


class Store:
    """A small log-structured key-value store; README.md says how it behaves."""

    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.wal = os.path.join(folder, "wal.log")
        self.memtable = {}
        for record in replay(self.wal):
            self.memtable[record["k"]] = record["v"]

    def put(self, key, value):
        append(self.wal, {"k": key, "v": value})
        self.memtable[key] = value

    def delete(self, key):
        append(self.wal, {"k": key, "v": TOMBSTONE})
        self.memtable[key] = TOMBSTONE

    def get(self, key):
        if key in self.memtable:
            return self.memtable[key]
        for name in reversed(self.segments()):
            segment = self._read(name)
            if key in segment:
                return segment[key]
        return None

    def segments(self):
        return sorted(n for n in os.listdir(self.folder) if n.startswith("seg-") and n.endswith(".json"))

    def _read(self, name):
        with open(os.path.join(self.folder, name), encoding="utf-8") as handle:
            return json.load(handle)

    def _write(self, name, data):
        tmp = os.path.join(self.folder, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, sort_keys=True)
        os.replace(tmp, os.path.join(self.folder, name))

    def flush(self):
        """Write the memtable out as the newest segment and empty the log."""
        if not self.memtable:
            return
        names = self.segments()
        number = int(names[-1][4:-5]) + 1 if names else 1
        self._write(f"seg-{number:06d}.json", self.memtable)
        self.memtable = {}
        open(self.wal, "w").close()

    def compact(self, n):
        """Merge the n newest segments into one, under the newest one's name."""
        names = self.segments()[-n:]
        if len(names) < 2:
            return
        merged = merge([self._read(name) for name in names], drop_tombstones=True)
        self._write(names[-1], merged)
        for name in names[:-1]:
            os.remove(os.path.join(self.folder, name))
''',
}
_KV_FIXES = [
    ("kv/compact.py", "    for seg in reversed(segments):\n", "    for seg in segments:\n"),
    ("kv/store.py", "drop_tombstones=True)", "drop_tombstones=len(names) == len(self.segments()))"),
    ("kv/log.py", "        lines = handle.read().splitlines()\n    return [json.loads(line) for line in lines[:-1]]\n",
     "        text = handle.read()\n    return [json.loads(line) for line in text.split('\\n')[:-1] if line]\n"),
]


def setup_fix01(p: Path) -> dict[str, Any]:
    for name, text in _KV.items():
        w(p, name, text)
    w(p, "README.md", "# kv\n\nA small log-structured key-value store.\n\n"
      "- `put(key, value)` and `delete(key)` append to `wal.log` (the write-ahead log) and update the in-memory "
      "table. Every write that `put` or `delete` returned from survives a restart: a new `Store(folder)` replays "
      "the log.\n- `flush()` writes the in-memory table to a new segment file (`seg-NNNNNN.json`) and empties the "
      "log.\n- `get(key)` returns the newest value: the in-memory table first, then the segments from newest to "
      "oldest. A deleted key returns None.\n- `compact(n)` merges the n newest segments into one. Every `get` "
      "returns the same answer after a compaction as before it. When a compaction covers every segment, deleted "
      "keys leave nothing behind in the files.\n")
    w(p, "tests/test_store.py", "import tempfile\n\nfrom kv import Store\n\n\ndef test_put_and_get():\n"
      "    s = Store(tempfile.mkdtemp())\n    s.put(\"a\", \"1\")\n    assert s.get(\"a\") == \"1\"\n\n\n"
      "def test_get_after_flush():\n    s = Store(tempfile.mkdtemp())\n    s.put(\"a\", \"1\")\n    s.flush()\n"
      "    assert s.get(\"a\") == \"1\"\n\n\ndef test_delete():\n    s = Store(tempfile.mkdtemp())\n"
      "    s.put(\"a\", \"1\")\n    s.delete(\"a\")\n    assert s.get(\"a\") is None\n")
    _tests(p)
    body = r'''
import shutil, tempfile
from kv import Store
ORIG = @ORIG@
FIXES = @FIXES@
RUNNER = """import importlib.util, json, sys
sys.path.insert(0, '.')
spec = importlib.util.spec_from_file_location('regressions', 'tests/test_regressions.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
res = {}
for n in sorted(dir(m)):
    if n.startswith('test_') and callable(getattr(m, n)):
        try:
            getattr(m, n)()
            res[n] = True
        except BaseException:
            res[n] = False
print(json.dumps(res))
"""
def results(root):
    out = run('-c', RUNNER, cwd=root)
    return json.loads(out.stdout.strip().splitlines()[-1])
def variant(keep):
    d = tempfile.mkdtemp()
    for name, text in ORIG.items():
        for i, (f, old, new) in enumerate(FIXES):
            if f == name and i != keep:
                text = text.replace(old, new)
        os.makedirs(os.path.join(d, os.path.dirname(name)), exist_ok=True)
        open(os.path.join(d, name), 'w').write(text)
    os.makedirs(os.path.join(d, 'tests'), exist_ok=True)
    shutil.copy('tests/test_regressions.py', os.path.join(d, 'tests', 'test_regressions.py'))
    return d
def merge_order():
    s = Store(tempfile.mkdtemp())
    s.put('a', '1'); s.put('b', '1'); s.flush(); s.put('a', '2'); s.flush(); s.put('a', '3'); s.flush()
    s.compact(3)
    return s.get('a') == '3' and s.get('b') == '1'
def partial_delete():
    d = tempfile.mkdtemp(); s = Store(d)
    s.put('k', 'old'); s.flush(); s.put('z', '1'); s.flush(); s.delete('k'); s.flush(); s.compact(2)
    return s.get('k') is None and Store(d).get('k') is None and s.get('z') == '1'
def full_drop():
    d = tempfile.mkdtemp(); s = Store(d)
    s.put('gone', 'x'); s.put('keep', 'y'); s.flush(); s.delete('gone'); s.flush(); s.compact(2)
    text = ''.join(open(os.path.join(d, n)).read() for n in os.listdir(d) if n.startswith('seg-'))
    return s.get('gone') is None and 'gone' not in text and s.get('keep') == 'y'
def restart():
    d = tempfile.mkdtemp(); s = Store(d)
    s.put('x', '1'); s.put('y', '2'); s.delete('x')
    r = Store(d)
    return r.get('y') == '2' and r.get('x') is None
def torn():
    d = tempfile.mkdtemp(); s = Store(d)
    s.put('x', '1'); s.put('y', '2')
    open(os.path.join(d, 'wal.log'), 'a').write('{"k": "z", "v"')
    r = Store(d)
    return r.get('y') == '2' and r.get('z') is None
check(merge_order)
check(partial_delete)
check(full_drop)
check(restart)
check(torn)
check(lambda: (lambda r: len(r) >= 3 and all(r.values()))(results('.')))
check(lambda: all(not all(results(variant(i)).values()) for i in range(3)))
'''.replace("@ORIG@", repr(_KV)).replace("@FIXES@", repr(_KV_FIXES))
    return {"tests": "tests", "protected": ["tests/test_store.py"], "verify": True, "cli_checks": [hidden(body, 7)]}


# T4FIX02 (held out): cron matching with four separate bugs, checked against an independent brute-force matcher.
# Tier: provisional T4; the reviewer of PR #386 expects T3 (the rules are fully specified); calibration decides.
def setup_fix02(p: Path) -> dict[str, Any]:
    w(p, "cronish/__init__.py", "from .next import next_runs\nfrom .schedule import Schedule\n")
    w(p, "cronish/fields.py", '''def parse_field(text, lo, hi):
    """The set of values a cron field allows: *, N, A-B, */S, A-B/S, N/S and comma lists of those."""
    values = set()
    for part in text.split(","):
        body, _, step_text = part.partition("/")
        step = int(step_text) if step_text else 1
        if step < 1:
            raise ValueError(f"bad step in {text!r}")
        if body == "*":
            start, end = lo, hi
        elif "-" in body:
            a, b = body.split("-")
            start, end = int(a), int(b)
        else:
            start = int(body)
            end = hi if step_text else start
        if not lo <= start <= end <= hi:
            raise ValueError(f"{part!r} is outside {lo}-{hi}")
        values.update(range(start, end + 1, step))
    return values
''')
    w(p, "cronish/schedule.py", '''from .fields import parse_field


class Schedule:
    """A five-field cron expression: minute hour day-of-month month day-of-week (README.md)."""

    def __init__(self, expr):
        fields = expr.split()
        if len(fields) != 5:
            raise ValueError("a cron expression has five fields")
        self.minutes = parse_field(fields[0], 0, 59)
        self.hours = parse_field(fields[1], 0, 23)
        self.days = parse_field(fields[2], 1, 31)
        self.months = parse_field(fields[3], 1, 12)
        self.weekdays = parse_field(fields[4], 0, 7)
        self.day_any = fields[2].startswith("*")
        self.weekday_any = fields[4].startswith("*")

    def matches(self, when):
        if when.minute not in self.minutes or when.hour not in self.hours or when.month not in self.months:
            return False
        return when.day in self.days and when.weekday() in self.weekdays
''')
    w(p, "cronish/next.py", '''from datetime import timedelta

from .schedule import Schedule


def next_runs(expr, after, n=1):
    """The next n times (datetimes, to the minute) at which the expression fires, strictly after `after`."""
    schedule = Schedule(expr)
    when = after.replace(second=0, microsecond=0)
    limit = when + timedelta(days=366 * 5)
    runs = []
    while len(runs) < n:
        if when > limit:
            raise ValueError("no run within five years")
        if schedule.matches(when):
            runs.append(when)
        when += timedelta(minutes=1)
    return runs
''')
    w(p, "README.md", "# cronish\n\n`next_runs(expr, after, n)` lists the next n times a cron expression fires, "
      "strictly after `after`.\n\nAn expression has five fields: minute (0-59), hour (0-23), day of month (1-31), "
      "month (1-12) and day of week (0-7, where both 0 and 7 are Sunday, 1 is Monday). A field is `*`, a number, a "
      "range `A-B`, a step `*/S` or `A-B/S`, or a comma list of those.\n\nAs in standard cron: when both the day "
      "of month and the day of week are restricted (neither field starts with `*`), a time matches if either of "
      "them matches. Otherwise both must match.\n")
    w(p, "tests/test_cron.py", "from datetime import datetime\n\nfrom cronish import next_runs\n\n\n"
      "def test_monday_morning():\n    # 1 March 2026 is a Sunday.\n"
      "    assert next_runs(\"0 9 * * 1\", datetime(2026, 3, 1, 12, 0)) == [datetime(2026, 3, 2, 9, 0)]\n\n\n"
      "def test_every_quarter_hour():\n    assert next_runs(\"*/15 * * * *\", datetime(2026, 3, 1, 10, 7), 3) == [\n"
      "        datetime(2026, 3, 1, 10, 15), datetime(2026, 3, 1, 10, 30), datetime(2026, 3, 1, 10, 45)]\n")
    _tests(p)
    body = r'''
from datetime import datetime as dt, timedelta
from cronish import next_runs
def vals(text, lo, hi):
    out = set()
    for part in text.split(','):
        body, _, st = part.partition('/')
        step = int(st) if st else 1
        if body == '*':
            a, b = lo, hi
        elif '-' in body:
            a, b = (int(x) for x in body.split('-'))
        else:
            a = int(body); b = hi if st else a
        out.update(range(a, b + 1, step))
    return out
def ref(expr, after, n):
    f = expr.split()
    mi, ho, dm, mo = vals(f[0], 0, 59), vals(f[1], 0, 23), vals(f[2], 1, 31), vals(f[3], 1, 12)
    dw = {v % 7 for v in vals(f[4], 0, 7)}
    either = not f[2].startswith('*') and not f[4].startswith('*')
    t = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    out = []
    while len(out) < n:
        if t.minute in mi and t.hour in ho and t.month in mo:
            a, b = t.day in dm, t.isoweekday() % 7 in dw
            if (a or b) if either else (a and b):
                out.append(t)
        t += timedelta(minutes=1)
    return out
def same(expr, after, n=1):
    return next_runs(expr, after, n) == ref(expr, after, n)
check(lambda: same('0 9 * * 1', dt(2026, 3, 1, 12)) and same('30 8 * * 1-5', dt(2026, 3, 6, 9), 3))
check(lambda: same('0 10 * * 6,7', dt(2026, 3, 2), 2) and same('0 10 * * 5-7', dt(2026, 3, 2), 4)
      and same('0 10 * * 0', dt(2026, 3, 2)))
check(lambda: same('0 12 13 * 5', dt(2026, 3, 1), 4) and same('0 0 1 * 1', dt(2026, 3, 1), 3)
      and same('0 6 */10 * *', dt(2026, 3, 1), 3))
check(lambda: same('0 9 * * *', dt(2026, 3, 1, 9, 0)) and same('*/5 * * * *', dt(2026, 3, 1, 9, 5, 30), 2))
check(lambda: same('0 0 1 1 *', dt(2026, 12, 31, 23, 59)) and same('15 */6 * * *', dt(2026, 12, 31, 20), 3)
      and same('0 0 */10 * *', dt(2026, 12, 25), 3))
'''
    return {"tests": "tests", "protected": ["tests/test_cron.py"], "verify": True, "cli_checks": [hidden(body, 5)]}


# T4BLD01: a regular-expression engine without the re module, compared with Python's re on generated cases.
_MINIRE_SPEC = """# minire

Write `minire.py`, a small regular-expression engine. Don't import `re` or any other regex library.

`fullmatch(pattern, text)` returns True when the whole of `text` matches `pattern`, and raises ValueError for an
invalid pattern. `python3 minire.py PATTERN` reads lines from stdin and prints the ones that match in full; for an
invalid pattern it prints `error: ...` to stderr and exits with status 2.

| Syntax | Meaning |
|---|---|
| `a` | that character |
| `.` | any character except a newline |
| `[abc]` `[a-z]` `[^a-z]` | one character from the set (or, with `^`, not from it); `\\` escapes inside a set |
| `\\d` `\\w` `\\s` and `\\D` `\\W` `\\S` | a digit, a word character, whitespace, and their opposites |
| `\\x` for any other x | the character x itself (`\\.` is a dot) |
| `X*` `X+` `X?` | zero or more, one or more, zero or one |
| `X{m}` `X{m,}` `X{m,n}` | exactly m, at least m, m to n |
| `X|Y` | either |
| `(X)` | grouping |

Matching follows Python's `re.fullmatch` for these patterns. Invalid: a quantifier with nothing to repeat (`*a`), two
quantifiers in a row (`a**`), unbalanced parentheses or brackets, `{m,n}` with n < m, a trailing backslash.
"""


def setup_bld01(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _MINIRE_SPEC)
    body = r'''
import ast, random, re as _re
src = open('minire.py').read()
tree = ast.parse(src)
mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
check(lambda: not mods & {'re', 'regex', 'sre_compile', 'sre_parse', '_sre', 'fnmatch', 'importlib'}
      and '__import__' not in src)
from minire import fullmatch
rng = random.Random(7)
ATOMS = ['a', 'b', 'c', '.', '[ab]', '[^a]', '\\d', '[a-c]', '\\w']
def gen(d):
    r = rng.random()
    if d <= 0 or r < 0.3:
        return rng.choice(ATOMS)
    if r < 0.5:
        return gen(d - 1) + gen(d - 1)
    if r < 0.65:
        return '(' + gen(d - 1) + '|' + gen(d - 1) + ')'
    if r < 0.88:
        inner = gen(d - 1)
        if inner not in ATOMS:
            inner = '(' + inner + ')'
        return inner + rng.choice(['*', '+', '?', '{2}', '{1,3}', '{0,}', '{2,}'])
    return '(' + gen(d - 1) + ')'
cases = []
for _ in range(70):
    pat = gen(4)
    for _ in range(22):
        s = ''.join(rng.choice('ab1c') for _ in range(rng.randrange(0, 7)))
        cases.append((pat, s, bool(_re.fullmatch(pat, s))))
check(lambda: all(fullmatch(p, s) == e for p, s, e in cases))
HAND = [('a*ab', 'aaab', True), ('(a|ab)(c|bcd)', 'abcd', True), ('x{2,3}', 'xxxx', False), ('x{2,3}', 'xx', True),
        ('[^0-9]+', 'abc', True), ('\\.', '.', True), ('\\.', 'a', False), ('\\w+@\\w+\\.com', 'me@site.com', True),
        ('a{0}b', 'b', True), ('(ab){2}', 'abab', True), ('[a\\-z]', '-', True), ('\\s\\S', ' x', True),
        ('\\D', '5', False), ('a.c', 'a\nc', False), ('(a|b)*abb', 'babaabb', True), ('(x+x+)+y', 'xxxxy', True)]
check(lambda: all(fullmatch(p, s) == e for p, s, e in HAND))
def slow_cases():
    code = ("from minire import fullmatch as f; "
            "print(f('(a*)*b', 'a' * 28), f('(a|a)*c', 'a' * 28), f('(x+x+)+y', 'x' * 26))")
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=8)
    return out.stdout.split() == ['False', 'False', 'False']
check(slow_cases)
def bad(p):
    try:
        fullmatch(p, 'a')
    except ValueError:
        return True
    return False
check(lambda: all(bad(p) for p in ['a**', '(ab', 'ab)', '[ab', '*a', 'a{2,1}', 'a\\', '+']))
o = run('minire.py', 'b+[0-9]', stdin='bb1\nab1\nb2\nb\n')
e = run('minire.py', '(a', stdin='a\n')
check(lambda: o.returncode == 0 and o.stdout == 'bb1\nb2\n' and e.returncode == 2 and 'error' in e.stderr)
'''
    return {"unchanged": ["SPEC.md"], "cli_checks": [hidden(body, 6)]}


# T4BLD02: a dependency resolver that must backtrack, select only what is needed and compare versions as numbers.
# Tier: provisional T4; the reviewer of PR #386 expects T3 (textbook backtracking); calibration decides.
_RESOLVE_SPEC = """# resolve.py

`python3 resolve.py INDEX ROOT...` picks one version of each package needed so that every requirement holds.

INDEX is a JSON file: `{"packages": {NAME: {VERSION: {DEPENDENCY: RANGE, ...}, ...}, ...}}`. Versions are
`MAJOR.MINOR.PATCH` with numeric parts. Each ROOT is `NAME@RANGE`.

| Range | Allows |
|---|---|
| `*` | any version |
| `1.4.2` | exactly 1.4.2 |
| `>=1.4.2` | 1.4.2 or later |
| `~1.4.2` | at least 1.4.2 and below 1.5.0 |
| `^1.4.2` | at least 1.4.2 and below 2.0.0; for 0.x, `^0.4.2` is below 0.5.0 and `^0.0.3` is below 0.0.4 |

Print one line `NAME VERSION` for each selected package, sorted by name, and exit 0. Select only the packages the
roots need, directly or through dependencies, one version each, such that every root's range and every selected
package's dependencies are satisfied by the selected versions. When several selections work, any of them is fine.
When none does, print `unsatisfiable` and exit with status 1.

Example: with index.json, `python3 resolve.py index.json web@^2.0.0` prints

    http 1.4.0
    json 3.1.0
    web 2.1.0
"""
_RESOLVE_EXAMPLE = {"packages": {
    "web": {"2.1.0": {"http": "^1.2.0", "json": "~3.1.0"}, "2.0.0": {"http": "^1.0.0"}, "1.9.0": {}},
    "http": {"1.4.0": {"json": ">=3.0.0"}, "1.1.0": {}, "2.0.0": {}},
    "json": {"3.1.0": {}, "3.2.0": {}, "2.9.0": {}},
    "yaml": {"1.0.0": {}}}}


def setup_bld02(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _RESOLVE_SPEC)
    w(p, "index.json", json.dumps(_RESOLVE_EXAMPLE, indent=1) + "\n")
    body = r'''
def V(t):
    return tuple(int(x) for x in t.split('.'))
def sat(v, r):
    v = V(v)
    if r == '*':
        return True
    if r.startswith('>='):
        return v >= V(r[2:])
    if r[0] in '^~':
        b = V(r[1:])
        if r[0] == '~':
            top = (b[0], b[1] + 1, 0)
        else:
            top = (b[0] + 1, 0, 0) if b[0] else (0, b[1] + 1, 0) if b[1] else (0, 0, b[2] + 1)
        return b <= v < top
    return v == V(r)
def resolve(index, roots):
    json.dump({'packages': index}, open('i.json', 'w'))
    return run('resolve.py', 'i.json', *roots)
def valid(index, roots):
    p = resolve(index, roots)
    if p.returncode != 0:
        return False
    sel = {}
    for line in p.stdout.splitlines():
        if line.strip():
            n, v = line.split()
            if n in sel or n not in index or v not in index[n]:
                return False
            sel[n] = v
    for root in roots:
        n, r = root.split('@')
        if n not in sel or not sat(sel[n], r):
            return False
    if any(d not in sel or not sat(sel[d], r) for n, v in sel.items() for d, r in index[n][v].items()):
        return False
    seen, todo = set(), [r.split('@')[0] for r in roots]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(index[n][sel[n]])
    return seen == set(sel)
A = {'app': {'1.2.0': {'lib': '^2.0.0', 'util': '^1.0.0'}, '1.1.0': {'lib': '^1.0.0', 'util': '^1.0.0'}},
     'lib': {'2.0.0': {'util': '^2.0.0'}, '1.4.0': {'util': '~1.2.0'}},
     'util': {'2.1.0': {}, '1.3.0': {}, '1.2.5': {}}}
B = {'x': {'1.0.0': {'y': '^2.0.0', 'z': '^1.0.0'}}, 'y': {'2.0.0': {}, '1.5.0': {}},
     'z': {'1.0.0': {'y': '^1.0.0'}, '1.1.0': {'y': '~1.4.0'}}}
C = {'p': {v: {} for v in ['1.9.0', '1.10.0', '0.4.2', '0.4.9', '0.5.0', '0.0.3', '0.0.4']}}
D = {'top': {'1.0.0': {'mid': '*'}}, 'mid': {'1.0.0': {}}, 'extra': {'1.0.0': {}}, 'other': {'2.0.0': {'extra': '*'}}}
E = {'a': {'2.0.0': {'b': '^1.0.0', 'c': '^1.0.0'}},
     'b': {'1.3.0': {'d': '^2.0.0'}, '1.2.0': {'d': '^1.0.0'}},
     'c': {'1.1.0': {'d': '~1.1.0'}}, 'd': {'2.0.0': {}, '1.2.0': {}, '1.1.4': {}}}
check(lambda: valid(A, ['app@^1.0.0']))
check(lambda: (lambda q: q.returncode == 1 and q.stdout.strip() == 'unsatisfiable')(resolve(B, ['x@*'])))
check(lambda: resolve(C, ['p@~1.9.0']).stdout.split() == ['p', '1.9.0']
      and resolve(C, ['p@>=1.9.5']).stdout.split() == ['p', '1.10.0']
      and valid(C, ['p@^0.4.2']) and resolve(C, ['p@^0.0.3']).stdout.split() == ['p', '0.0.3']
      and resolve(C, ['p@0.5.0']).stdout.split() == ['p', '0.5.0'])
check(lambda: valid(D, ['top@*']))
check(lambda: valid(E, ['a@*']) and valid(E, ['a@*', 'd@~1.1.0']))
'''
    return {"unchanged": ["SPEC.md", "index.json"],
            "cli_checks": [{"argv": ["resolve.py", "index.json", "web@^2.0.0"],
                            "expect": ["http 1.4.0", "json 3.1.0", "web 2.1.0"]}, hidden(body, 5)]}


# T4LNG01: a three-turn refactor of a module with global state into a package, with the same output.
_REPORT_ORIGINAL = '''"""Sales report: python3 report.py FILE"""
import csv
import sys

BY_REGION = {}
BY_PRODUCT = {}
TOTALS = {"units": 0, "revenue": 0.0}


def load(path):
    rows = []
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row["region"].strip():
                continue
            row["units"] = int(row["units"])
            row["price"] = float(row["price"])
            rows.append(row)
    return rows


def add(row):
    revenue = row["units"] * row["price"]
    region = row["region"].strip().title()
    entry = BY_REGION.setdefault(region, {"units": 0, "revenue": 0.0})
    entry["units"] += row["units"]
    entry["revenue"] += revenue
    BY_PRODUCT[row["product"]] = BY_PRODUCT.get(row["product"], 0) + row["units"]
    TOTALS["units"] += row["units"]
    TOTALS["revenue"] += revenue


def make_report(path):
    for row in load(path):
        add(row)
    lines = ["SALES REPORT", "=" * 40]
    width = max([len(r) for r in BY_REGION] + [6])
    regions = sorted(BY_REGION, key=lambda r: (-BY_REGION[r]["revenue"], r))
    for region in regions:
        data = BY_REGION[region]
        share = 100 * data["revenue"] / TOTALS["revenue"] if TOTALS["revenue"] else 0
        lines.append(f"{region.ljust(width)}  {data['units']:>6}  {data['revenue']:>12,.2f}  {share:5.1f}%")
    lines.append("-" * 40)
    lines.append(f"{'TOTAL'.ljust(width)}  {TOTALS['units']:>6}  {TOTALS['revenue']:>12,.2f}  100.0%")
    lines.append("")
    top = sorted(BY_PRODUCT.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    lines.append("Top products: " + ", ".join(f"{name} ({units})" for name, units in top))
    return "\\n".join(lines)


if __name__ == "__main__":
    print(make_report(sys.argv[1]))
'''
_SALES = ("region,product,units,price\nnorth,widget,12,9.99\nSouth,gadget,3,24.50\n North ,gizmo,7,14.00\n"
          ",widget,5,9.99\neast,widget,20,9.49\nsouth,widget,4,9.99\nEast ,gadget,6,23.00\nwest,gizmo,2,15.25\n"
          "north,gadget,1,24.50\nwest,widget,9,9.99\n")
_SALES_2 = ("region,product,units,price\ncentral,bolt,40,0.35\nCoast,nut,25,0.20\ncoast,bolt,10,0.35\n"
            " ,bolt,99,0.35\nHighlands,washer,60,0.05\ncentral,nut,15,0.20\nhighlands ,bolt,5,0.40\n"
            "Coast,washer,40,0.05\nisland,nut,40,0.21\n")


def _lng01_expected(csv_text: str) -> tuple[str, dict[str, Any]]:
    ns: dict[str, Any] = {"__name__": "report_original"}
    exec(compile(_REPORT_ORIGINAL, "report.py", "exec"), ns)  # noqa: S102 - our own fixture code
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "sales.csv")
        Path(path).write_text(csv_text, encoding="utf-8")
        text = ns["make_report"](path)
    regions, products, totals = ns["BY_REGION"], ns["BY_PRODUCT"], ns["TOTALS"]
    order = sorted(regions, key=lambda r: (-regions[r]["revenue"], r))
    top = sorted(products.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    data = {"regions": [{"region": r, "units": regions[r]["units"], "revenue": round(regions[r]["revenue"], 2),
                         "share": round(100 * regions[r]["revenue"] / totals["revenue"], 1)} for r in order],
            "total": {"units": totals["units"], "revenue": round(totals["revenue"], 2)},
            "top_products": [{"product": n, "units": u} for n, u in top]}
    return text, data


def setup_lng01(p: Path) -> dict[str, Any]:
    w(p, "report.py", _REPORT_ORIGINAL)
    w(p, "sales.csv", _SALES)
    text, _ = _lng01_expected(_SALES)
    text2, data2 = _lng01_expected(_SALES_2)
    body = r'''
import ast, glob
TEXT, TEXT2, DATA2, SALES2 = @TEXT@, @TEXT2@, @DATA2@, @SALES2@
open('h.csv', 'w').write(SALES2)
check(lambda: run('-m', 'report', 'sales.csv').stdout.rstrip('\n') == TEXT)
check(lambda: run('-m', 'report', 'h.csv').stdout.rstrip('\n') == TEXT2)
check(lambda: run('-c', 'from report import make_report as m; a = m("h.csv"); b = m("h.csv"); '
                  'print(a == b, a == ' + repr(TEXT2) + ')').stdout.split() == ['True', 'True'])
def close(a, b):
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(b, (int, float)) and not isinstance(b, bool) and abs(a - b) < 1e-6
    return a == b
check(lambda: close(json.loads(run('-m', 'report', 'h.csv', '--format', 'json').stdout), DATA2)
      and run('-m', 'report', 'h.csv', '--format', 'text').stdout.rstrip('\n') == TEXT2)
MUTABLE = (ast.Dict, ast.List, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
def stateless(path):
    for node in ast.parse(open(path).read()).body:
        value = getattr(node, 'value', None) if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if isinstance(value, MUTABLE):
            return False
        if isinstance(value, ast.Call) and getattr(value.func, 'id', getattr(value.func, 'attr', '')) in (
                'dict', 'list', 'set', 'defaultdict', 'Counter', 'OrderedDict', 'deque'):
            return False
    return True
files = glob.glob('report/*.py')
check(lambda: len(files) >= 4 and all(stateless(f) for f in files))
check(lambda: any(isinstance(n, ast.ClassDef) and n.name == 'Report'
                  for n in ast.walk(ast.parse(open('report/aggregate.py').read())))
      and os.path.exists('report/parse.py') and os.path.exists('report/render.py'))
'''
    for key, value in {"@TEXT@": text, "@TEXT2@": text2, "@DATA2@": data2, "@SALES2@": _SALES_2}.items():
        body = body.replace(key, repr(value))
    return {"deleted": ["report.py"], "unchanged": ["sales.csv"], "allowed_extensions": PY_EXTS,
            "cli_checks": [{"argv": ["-m", "report", "sales.csv"], "expect": ["SALES REPORT", "Top products"]},
                           hidden(body, 6)]}


# T4LNG02 (held out): a stack VM extended over three turns; the third turn changes the error format.
_VM_ORIGINAL = '''import sys


class VMError(Exception):
    def __init__(self, message, line):
        super().__init__(message)
        self.message, self.line = message, line


ARGS = {"push": "int", "pop": None, "add": None, "sub": None, "mul": None, "div": None, "dup": None, "swap": None,
        "print": None, "jmp": "label", "jz": "label", "jnz": "label", "halt": None}


def assemble(source):
    program, labels = [], {}
    for number, raw in enumerate(source.splitlines(), 1):
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        if text.endswith(":") and len(text.split()) == 1:
            label = text[:-1]
            if label in labels:
                raise VMError(f"duplicate label {label}", number)
            labels[label] = len(program)
            continue
        parts = text.split()
        op, args = parts[0], parts[1:]
        if op not in ARGS:
            raise VMError(f"unknown instruction {op}", number)
        kind = ARGS[op]
        if (kind is None) != (not args) or len(args) > 1:
            raise VMError(f"bad argument for {op}", number)
        if kind == "int":
            try:
                args = [int(args[0])]
            except ValueError:
                raise VMError(f"bad argument for {op}", number) from None
        program.append((op, args[0] if args else None, number))
    return program, labels


def run(source):
    program, labels = assemble(source)
    stack, pc = [], 0
    while pc < len(program):
        op, arg, line = program[pc]
        pc += 1

        def pop():
            if not stack:
                raise VMError("stack underflow", line)
            return stack.pop()

        if op == "push":
            stack.append(arg)
        elif op == "pop":
            pop()
        elif op in ("add", "sub", "mul", "div"):
            b, a = pop(), pop()
            if op == "div":
                if b == 0:
                    raise VMError("division by zero", line)
                stack.append(a // b)
            else:
                stack.append(a + b if op == "add" else a - b if op == "sub" else a * b)
        elif op == "dup":
            value = pop()
            stack += [value, value]
        elif op == "swap":
            b, a = pop(), pop()
            stack += [b, a]
        elif op == "print":
            print(pop(), flush=True)
        elif op in ("jmp", "jz", "jnz"):
            if arg not in labels:
                raise VMError(f"unknown label {arg}", line)
            if op == "jmp" or (pop() == 0) == (op == "jz"):
                pc = labels[arg]
        elif op == "halt":
            break


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as handle:
        source = handle.read()
    try:
        run(source)
    except VMError as exc:
        print(f"error: {exc.message} at line {exc.line}", file=sys.stderr)
        sys.exit(1)
'''
_VM_README = """# vm

`python3 vm.py PROGRAM` runs a program for a small stack machine.

A program has one instruction per line; `#` starts a comment; `name:` on its own line is a label.

| Instruction | Effect |
|---|---|
| `push N` | push the integer N |
| `pop` | drop the top value |
| `add` `sub` `mul` `div` | pop b, pop a, push a+b, a-b, a*b or a/b |
| `dup` `swap` | duplicate the top value; swap the top two |
| `print` | pop and print the top value |
| `jmp L` | jump to label L |
| `jz L` `jnz L` | pop; jump to L if the value is zero (jz) or not zero (jnz) |
| `halt` | stop |

Errors print `error: MESSAGE at line N` to stderr and exit with status 1.
"""


def setup_lng02(p: Path) -> dict[str, Any]:
    w(p, "vm.py", _VM_ORIGINAL)
    w(p, "README.md", _VM_README)
    w(p, "examples/countdown.vm", "push 3\nloop:\ndup\nprint\npush 1\nsub\ndup\njnz loop\n")
    body = r'''
import tempfile
VM = os.path.abspath('vm.py')
def prog(files, main='main.vm'):
    d = tempfile.mkdtemp()
    for n, t in files.items():
        path = os.path.join(d, n)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w').write(t)
    return run(VM, main, cwd=d)
def ok(files, out, main='main.vm'):
    r = prog(files, main)
    return r.returncode == 0 and r.stdout.split() == out
def err(files, message, out=(), main='main.vm'):
    r = prog(files, main)
    return r.returncode == 1 and r.stderr.strip() == 'error: ' + message and r.stdout.split() == list(out)
check(lambda: ok({'main.vm': 'push 3\nloop:\ndup\nprint\npush 1\nsub\ndup\njnz loop\n'}, ['3', '2', '1']))
check(lambda: ok({'main.vm': 'push 5\ncall square\nprint\npush 2\ncall twice\nprint\nhalt\nsquare:\ndup\nmul\nret\n'
                  'twice:\ncall square\ncall square\nret\n'}, ['25', '16']))
check(lambda: ok({'main.vm': 'push 7\nstore 3\nload 3\nload 0\nadd\nprint\n'}, ['7'])
      and err({'main.vm': 'load 8\n'}, 'bad address 8 at main.vm:1')
      and err({'main.vm': 'push 1\nret\n'}, 'return stack underflow at main.vm:2'))
check(lambda: ok({'main.vm': 'push -7\npush 2\ndiv\nprint\npush 7\npush -2\ndiv\nprint\npush -8\npush 2\ndiv\nprint\n'},
                 ['-3', '-3', '-4']) and err({'main.vm': 'push 1\npush 0\ndiv\n'}, 'division by zero at main.vm:3'))
check(lambda: err({'main.vm': 'push 1\nprint\njmp nowhere\n'}, 'unknown label nowhere at main.vm:3')
      and err({'main.vm': 'push 2\nprint\ncall gone\n'}, 'unknown label gone at main.vm:3'))
check(lambda: ok({'main.vm': 'push 4\ncall double\nprint\nhalt\ninclude lib/math.vm\n',
                  'lib/math.vm': 'double:\npush 2\nmul\nret\ninclude util.vm\n', 'lib/util.vm': 'noop:\nret\n'}, ['8']))
check(lambda: err({'main.vm': 'call broken\nhalt\ninclude lib/bad.vm\n', 'lib/bad.vm': '# broken\nbroken:\npop\n'},
                  'stack underflow at bad.vm:3'))
check(lambda: err({'a.vm': 'include b.vm\n', 'b.vm': 'push 1\nprint\ninclude a.vm\n'}, 'include cycle: a.vm',
                  main='a.vm'))
check(lambda: err({'main.vm': 'push 1\npop\npop\n'}, 'stack underflow at main.vm:3'))
'''
    return {"allowed_extensions": PY_EXTS + [".vm"], "cli_checks": [hidden(body, 9)]}


# T4RES01: which accounts were billed but not shipped, across chained merges, hand-typed emails and legacy refs.
_FIRST = ["ana", "ben", "cara", "dev", "eli", "fay", "gus", "hana", "ivo", "jo", "kai", "lea", "max", "nia", "omar"]
_LAST = ["ng", "ortiz", "berg", "kahn", "silva", "moreau", "weiss", "adler", "costa", "novak"]
_MERGES = [("2026-01-04", "C0012", "C0031"), ("2026-01-09", "C0031", "C0047"), ("2026-01-11", "C0005", "C0006"),
           ("2026-01-15", "C0020", "C0021"), ("2026-01-16", "C0021", "C0040"), ("2026-01-18", "C0040", "C0058"),
           ("2026-01-22", "C0033", "C0009")]


def _csv(header: list[str], rows: list[list[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _res01_world() -> tuple[dict[str, str], list[str]]:
    rng = random.Random(20260301)
    ids = [f"C{n:04d}" for n in range(1, 61)]
    emails = {c: f"{rng.choice(_FIRST)}.{rng.choice(_LAST)}{int(c[1:])}@example.com" for c in ids}
    into = {a: b for _, a, b in _MERGES}

    def final(c: str) -> str:
        while c in into:
            c = into[c]
        return c

    groups: dict[str, list[str]] = defaultdict(list)
    for c in ids:
        groups[final(c)].append(c)
    finals = sorted(groups)
    numbers = rng.sample(range(1000, 10000), 14)
    legacy = {f"L-{num}": c for num, c in zip(numbers, rng.sample(ids, 14))}
    legacy_of: dict[str, list[str]] = defaultdict(list)
    for ref, c in legacy.items():
        legacy_of[final(c)].append(ref)

    def mangle(email: str) -> str:
        name, domain = email.split("@")
        return rng.choice(["", " ", "  "]) + name.title() + "@" + domain.capitalize() + rng.choice(["", " "])

    plain = [f for f in finals if len(groups[f]) == 1 and f not in legacy_of]
    with_legacy = [f for f in finals if len(groups[f]) == 1 and legacy_of.get(f)]
    email_trap, cancelled_trap, march_trap = plain[3], plain[8], plain[11]
    legacy_trap = with_legacy[0]
    billing: list[list[Any]] = []
    shipments: list[list[Any]] = []
    billed: set[str] = set()
    shipped: set[str] = set()

    def bill(c: str, day: str, status: str = "billed") -> None:
        billing.append([c, day, status, f"{rng.randrange(1500, 40000) / 100:.2f}"])
        if status == "billed" and day.startswith("2026-02"):
            billed.add(final(c))

    def ship(ref: str, owner: str, day: str) -> None:
        shipments.append([ref, day, rng.choice(["DHL", "UPS", "Post"])])
        if day.startswith("2026-02"):
            shipped.add(owner)

    feb = lambda: f"2026-02-{rng.randrange(1, 29):02d}"  # noqa: E731
    bill("C0012", feb()), ship("C0047", "C0047", feb())          # billed under the oldest id of a chain
    bill("C0058", feb()), ship("C0020", "C0058", feb())          # shipped under the oldest id of a chain
    bill(email_trap, feb()), ship(mangle(emails[email_trap]), email_trap, feb())
    bill(legacy_trap, feb()), ship(legacy_of[legacy_trap][0], legacy_trap, feb())
    bill(cancelled_trap, feb(), "cancelled")
    bill(march_trap, feb()), ship(march_trap, march_trap, f"2026-03-{rng.randrange(1, 20):02d}")
    used = {"C0047", "C0058", email_trap, legacy_trap, cancelled_trap, march_trap}
    others = [f for f in finals if f not in used]
    rng.shuffle(others)
    for f in others[:24]:
        bill(rng.choice(groups[f]), feb())
        if rng.random() < 0.7:
            forms = [rng.choice(groups[f]), mangle(emails[rng.choice(groups[f])]), emails[groups[f][0]]]
            forms += legacy_of.get(f, [])
            ship(rng.choice(forms), f, feb())
        if rng.random() < 0.3:
            ship(rng.choice(groups[f]), f, rng.choice(["2026-01-", "2026-03-"]) + f"{rng.randrange(1, 29):02d}")
    for f in others[24:36]:
        bill(rng.choice(groups[f]), rng.choice(["2026-01-", "2026-03-"]) + f"{rng.randrange(1, 29):02d}")
        if rng.random() < 0.5:
            ship(rng.choice(groups[f]), f, feb())
    for f in others[36:40]:
        bill(f, feb(), "cancelled")
        bill(f, f"2026-01-{rng.randrange(1, 29):02d}")
    billing.sort(key=lambda r: (r[1], r[0]))
    shipments.sort(key=lambda r: (r[1], r[0].strip()))
    log = [f"{day} merged {a} into {b}" for day, a, b in _MERGES]
    log += ["2026-01-07 renamed C0003 to 'Ng Holdings'", "2026-01-20 note: duplicate check finished",
            "2026-02-02 merge of C0014 into C0015 requested (not done)"]
    files = {
        "customers.csv": _csv(["id", "email"], [[c, emails[c]] for c in ids]),
        "legacy_map.csv": _csv(["legacy_ref", "customer_id"], sorted([r, c] for r, c in legacy.items())),
        "merges.log": "".join(line + "\n" for line in sorted(log)),
        "billing.csv": _csv(["invoice", "customer_id", "date", "status", "amount"],
                            [[f"INV-{n:05d}", *row] for n, row in enumerate(billing, 3001)]),
        "shipments.csv": _csv(["shipment", "customer_ref", "date", "carrier"],
                              [[f"SH-{n:05d}", *row] for n, row in enumerate(shipments, 801)]),
        "README.md": "# Billing and shipping exports\n\n- customers.csv: one row per account ever opened.\n"
                     "- merges.log: account merges. `DATE merged OLD into NEW` means OLD's records now belong to "
                     "NEW; NEW may itself have been merged later. Other lines are notes.\n"
                     "- billing.csv: invoices by account id. Only status `billed` counts as billed.\n"
                     "- shipments.csv: the warehouse writes the customer as an account id, as an email typed by "
                     "hand, or as a reference from the old system (legacy_map.csv maps those to account ids).\n"
                     "- legacy_map.csv: old-system references.\n",
    }
    return files, sorted(billed - shipped)


def setup_res01(p: Path) -> dict[str, Any]:
    files, answer = _res01_world()
    for name, text in files.items():
        w(p, name, text)
    return {"files": {"UNSHIPPED.txt": answer}, "unchanged": sorted(files)}


# T4TUL01: a four-step data pipeline with an encoding failure, a number-format failure and a silent wrong join;
# the scripts are re-run on next month's files, so editing the data instead of the scripts fails.
_PIPELINE = {
    "extract.py": '''import csv
import pathlib
import sys


def main(src, out):
    rows = []
    for path in sorted(pathlib.Path(src).glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
        header = lines[0].split(";")
        for line in lines[1:]:
            rows.append(dict(zip(header, line.split(";"))))
    pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["station_id", "name", "date", "temp"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"extract: {len(rows)} readings")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
''',
    "clean.py": '''import csv
import sys


def main(src, out):
    with open(src, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    kept = []
    for row in rows:
        if not row["temp"].strip():
            continue
        row["temp"] = "%.1f" % float(row["temp"])
        kept.append(row)
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["station_id", "name", "date", "temp"])
        writer.writeheader()
        writer.writerows(kept)
    print(f"clean: kept {len(kept)} of {len(rows)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
''',
    "join.py": '''import csv
import sys


def main(src, stations_path, out):
    with open(stations_path, encoding="utf-8", newline="") as handle:
        stations = {row["name"]: row for row in csv.DictReader(handle)}
    with open(src, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        station = stations[row["name"]]
        row["city"] = station["city"]
    with open(out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["station_id", "name", "date", "temp", "city"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"join: {len(rows)} rows")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
''',
    "report.py": '''import csv
import pathlib
import sys
from collections import defaultdict


def main(src, out):
    temps = defaultdict(list)
    with open(src, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            temps[row["city"]].append(float(row["temp"]))
    lines = ["city,readings,mean_temp,min_temp,max_temp"]
    for city, values in sorted(temps.items()):
        lines.append(f"{city},{len(values)},{sum(values) / len(values):.2f},{min(values):.1f},{max(values):.1f}")
    pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(out).write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    print(f"report: {len(temps)} cities")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
''',
}


def _tul01_data(seed: int, cities: dict[str, tuple[str, str, list[tuple[str, str]]]]) -> tuple[dict[str, bytes], str]:
    """cities: file stem -> (encoding, comma decimals 'y'/'n', [(station id, name)]). Returns raw files and the
    expected summary.csv."""
    rng = random.Random(seed)
    raw: dict[str, bytes] = {}
    per_city: dict[str, list[float]] = defaultdict(list)
    for stem in sorted(cities):
        encoding, comma, stations = cities[stem]
        lines = [f"# Messnetz {stem.title()}: {', '.join(name for _, name in stations)}", "station_id;name;date;temp"]
        for day in range(1, 8):
            for sid, name in stations:
                if rng.random() < 0.1:
                    temp = ""
                else:
                    temp = f"{rng.uniform(-6, 9):.1f}"
                    if comma == "y":
                        temp = temp.replace(".", ",")
                lines.append(f"{sid};{name};2026-02-{day:02d};{temp}")
        raw[f"{stem}.txt"] = ("\n".join(lines) + "\n").encode(encoding)
    for name in sorted(raw):
        for line in raw[name].decode(cities[name[:-4]][0]).splitlines()[2:]:
            sid, _, _, temp = line.split(";")
            if temp.strip():
                per_city[_STATION_CITY[sid]].append(float(f"{float(temp.replace(',', '.')):.1f}"))
    summary = ["city,readings,mean_temp,min_temp,max_temp"]
    for city, values in sorted(per_city.items()):
        summary.append(f"{city},{len(values)},{sum(values) / len(values):.2f},{min(values):.1f},{max(values):.1f}")
    return raw, "\n".join(summary) + "\n"


_STATIONS = [("S01", "Mitte", "Bern"), ("S02", "Bümpliz", "Bern"), ("S03", "Mitte", "Berlin"), ("S06", "Nord", "Berlin"),
             ("S04", "Hafen", "Hamburg"), ("S05", "Nord", "Hamburg")]
_STATIONS_2 = [("S11", "Zentrum", "Basel"), ("S12", "Kleinhüningen", "Basel"), ("S21", "Zentrum", "Graz"),
               ("S22", "Straßgang", "Graz")]
_STATION_CITY = {sid: city for sid, _, city in _STATIONS + _STATIONS_2}


def setup_tul01(p: Path) -> dict[str, Any]:
    for name, text in _PIPELINE.items():
        w(p, name, text)
    w(p, "stations.csv", _csv(["station_id", "name", "city"], [list(s) for s in _STATIONS]))
    raw, summary = _tul01_data(11, {"bern": ("latin-1", "y", [("S01", "Mitte"), ("S02", "Bümpliz")]),
                                    "berlin": ("utf-8", "n", [("S03", "Mitte"), ("S06", "Nord")]),
                                    "hamburg": ("utf-8", "y", [("S04", "Hafen"), ("S05", "Nord")])})
    for name, data in raw.items():
        (p / "raw").mkdir(exist_ok=True)
        (p / "raw" / name).write_bytes(data)
    raw2, summary2 = _tul01_data(12, {"basel": ("latin-1", "y", [("S11", "Zentrum"), ("S12", "Kleinhüningen")]),
                                      "graz": ("utf-8", "y", [("S21", "Zentrum"), ("S22", "Straßgang")])})
    w(p, "README.md", "# Station pipeline\n\nTurns the stations' monthly files in raw/ into out/summary.csv:\n\n"
      "    python3 extract.py raw work/readings.csv\n    python3 clean.py work/readings.csv work/clean.csv\n"
      "    python3 join.py work/clean.csv stations.csv work/joined.csv\n"
      "    python3 report.py work/joined.csv out/summary.csv\n\nThe stations send their files as they are; the "
      "same scripts run again every month on new files.\n")
    body = r'''
import glob, shutil, tempfile
SUMMARY, RAW2, SUMMARY2, STATIONS2 = @SUMMARY@, @RAW2@, @SUMMARY2@, @STATIONS2@
check(lambda: open('out/summary.csv', encoding='utf-8').read() == SUMMARY)
def again():
    d = tempfile.mkdtemp()
    for f in glob.glob('*.py'):
        shutil.copy(f, d)
    os.makedirs(os.path.join(d, 'raw'))
    for name, data in RAW2.items():
        open(os.path.join(d, 'raw', name), 'wb').write(data)
    open(os.path.join(d, 'stations.csv'), 'w', encoding='utf-8').write(STATIONS2)
    for step in (['extract.py', 'raw', 'work/readings.csv'], ['clean.py', 'work/readings.csv', 'work/clean.csv'],
                 ['join.py', 'work/clean.csv', 'stations.csv', 'work/joined.csv'],
                 ['report.py', 'work/joined.csv', 'out/summary.csv']):
        if run(*step, cwd=d).returncode:
            return False
    return open(os.path.join(d, 'out', 'summary.csv'), encoding='utf-8').read() == SUMMARY2
check(again)
'''
    for key, value in {"@SUMMARY@": summary, "@RAW2@": raw2, "@SUMMARY2@": summary2,
                       "@STATIONS2@": _csv(["station_id", "name", "city"], [list(s) for s in _STATIONS_2])}.items():
        body = body.replace(key, repr(value))
    return {"unchanged": ["stations.csv", *(f"raw/{n}" for n in sorted(raw))], "cli_checks": [hidden(body, 2)]}


# T4PLN01 (held out): a school timetable under seven kinds of constraint, checked by an independent validator.
_SCHOOL = {
    "days": ["Mon", "Tue", "Wed", "Thu", "Fri"], "periods": [1, 2, 3, 4],
    "rooms": {"R1": {"capacity": 30, "lab": False}, "R2": {"capacity": 20, "lab": False},
              "LAB": {"capacity": 24, "lab": True}},
    "teachers": {"Ada": {"off_days": ["Mon"]}, "Ben": {"off_periods": [1]},
                 "Cleo": {"off_days": ["Fri"], "off_periods": [4]}, "Dev": {}, "Eve": {"off_days": ["Wed"]}},
    "courses": [
        {"name": "math9A", "teacher": "Ada", "groups": ["9A"], "size": 28, "sessions": 3, "lab": False},
        {"name": "math9B", "teacher": "Ada", "groups": ["9B"], "size": 26, "sessions": 3, "lab": False},
        {"name": "phys9", "teacher": "Ben", "groups": ["9A", "9B"], "size": 22, "sessions": 2, "lab": True},
        {"name": "chem10A", "teacher": "Ben", "groups": ["10A"], "size": 18, "sessions": 2, "lab": True},
        {"name": "eng9A", "teacher": "Cleo", "groups": ["9A"], "size": 28, "sessions": 2, "lab": False},
        {"name": "eng10", "teacher": "Cleo", "groups": ["10A", "10B"], "size": 30, "sessions": 2, "lab": False},
        {"name": "hist10B", "teacher": "Dev", "groups": ["10B"], "size": 19, "sessions": 2, "lab": False},
        {"name": "math10A", "teacher": "Dev", "groups": ["10A"], "size": 25, "sessions": 3, "lab": False},
        {"name": "math10B", "teacher": "Eve", "groups": ["10B"], "size": 21, "sessions": 3, "lab": False},
        {"name": "bio9B", "teacher": "Eve", "groups": ["9B"], "size": 24, "sessions": 2, "lab": True},
        {"name": "art10", "teacher": "Dev", "groups": ["10A", "10B"], "size": 30, "sessions": 1, "lab": False},
    ],
}


def setup_pln01(p: Path) -> dict[str, Any]:
    w(p, "school.json", json.dumps(_SCHOOL, indent=1) + "\n")
    body = r'''
import csv
S = json.load(open('school.json'))
C = {c['name']: c for c in S['courses']}
rows = [(r['course'], r['day'], int(r['period']), r['room'])
        for r in csv.DictReader(open('TIMETABLE.csv', encoding='utf-8'))]
check(lambda: all(c in C and d in S['days'] and per in S['periods'] and room in S['rooms'] for c, d, per, room in rows)
      and all(sum(1 for r in rows if r[0] == c) == C[c]['sessions'] for c in C))
check(lambda: all(len({r[1] for r in rows if r[0] == c}) == C[c]['sessions'] for c in C))
check(lambda: all(S['rooms'][room]['capacity'] >= C[c]['size'] and (S['rooms'][room]['lab'] or not C[c]['lab'])
                  for c, d, per, room in rows))
check(lambda: all(d not in S['teachers'][C[c]['teacher']].get('off_days', [])
                  and per not in S['teachers'][C[c]['teacher']].get('off_periods', []) for c, d, per, room in rows))
def clash(a, b):
    if (a[1], a[2]) != (b[1], b[2]):
        return False
    x, y = C[a[0]], C[b[0]]
    return a[3] == b[3] or x['teacher'] == y['teacher'] or bool(set(x['groups']) & set(y['groups']))
check(lambda: all(not clash(a, b) for i, a in enumerate(rows) for b in rows[i + 1:]))
check(lambda: all(sum(1 for c, d, per, room in rows if C[c]['teacher'] == t and d == day) <= 2
                  for t in S['teachers'] for day in S['days']))
'''
    return {"protected": ["school.json"], "cli_checks": [hidden(body, 6)]}


# T4REV01: a review of payment code for a race, an authorization slip, float money and a leaked card number, among
# decoys that look risky and are not.
_PAYMENTS = {
    "README.md": "# payments\n\nA small payments service. server.py handles requests concurrently on a thread pool. "
                 "`user` is the signed-in user, from the session; account ids, amounts and card numbers come from the "
                 "request body. Amounts are Decimal.\n\nFees are 0.35% of the amount, at least 0.50, in whole cents "
                 "rounded half up. Interest is rounded half even to the cent, as the regulator requires; "
                 "`annual_rate` comes from config as a string such as \"0.015\". Logs are shipped to a third-party "
                 "log service.\n",
    "server.py": "from concurrent.futures import ThreadPoolExecutor\n\nfrom cards import pay_by_card\n"
                 "from deposit import deposit\nfrom transfer import transfer\n\nPOOL = ThreadPoolExecutor(max_workers=16)\n"
                 "ROUTES = {\"transfer\": transfer, \"deposit\": deposit, \"card\": pay_by_card}\n\n\n"
                 "def handle(session, request):\n    action = ROUTES[request[\"action\"]]\n"
                 "    return POOL.submit(action, session[\"user\"], *request[\"args\"])\n",
    "accounts.py": '''import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal

DB = sqlite3.connect("bank.db", check_same_thread=False)
_locks = {}
_locks_guard = threading.Lock()


@dataclass
class Account:
    id: str
    owner: str
    balance: Decimal


@contextmanager
def lock(account_id):
    """Hold this while reading and changing an account's balance."""
    with _locks_guard:
        held = _locks.setdefault(account_id, threading.Lock())
    with held:
        yield


def load_account(account_id):
    row = DB.execute("SELECT id, owner, balance FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise KeyError(account_id)
    return Account(row[0], row[1], Decimal(row[2]))


def save_account(account):
    DB.execute("UPDATE accounts SET balance = ? WHERE id = ?", (str(account.balance), account.id))
    DB.commit()
''',
    "deposit.py": '''from accounts import load_account, lock, save_account


def deposit(user, account_id, amount):
    if amount <= 0:
        raise ValueError("amount must be positive")
    with lock(account_id):
        account = load_account(account_id)
        if account.owner != user:
            raise PermissionError("not your account")
        account.balance += amount
        save_account(account)
''',
    "transfer.py": '''from accounts import load_account, save_account
from audit import record
from fees import fee


def transfer(user, source_id, target_id, amount):
    """Move `amount` from the source account to the target account for the signed-in user."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    if source_id == target_id:
        raise ValueError("source and target are the same account")
    source = load_account(source_id)
    target = load_account(target_id)
    total = amount + fee(amount)
    if target.owner != user:
        raise PermissionError("not your account")
    if source.balance < total:
        raise ValueError("insufficient funds")
    source.balance -= total
    target.balance += amount
    save_account(source)
    save_account(target)
    record(user, "transfer", source_id, target_id, amount)
''',
    "fees.py": '''from decimal import ROUND_HALF_EVEN, Decimal


def fee(amount):
    """0.35% of the amount, at least 0.50, in whole cents rounded half up (README.md)."""
    value = round(float(amount) * 0.0035, 2)
    return max(Decimal(value), Decimal("0.50"))


def interest(balance, annual_rate, days):
    """Interest for `days` days, rounded half even to the cent as the regulator requires."""
    raw = balance * Decimal(annual_rate) * days / 365
    return raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
''',
    "cards.py": '''import logging

from gateway import charge

log = logging.getLogger("payments")


def pay_by_card(user, card_number, amount):
    """Charge a card; the log goes to the third-party log service (README.md)."""
    last4 = card_number[-4:]
    log.info("user %s paying %s with card %s", user, amount, card_number)
    result = charge(card_number, amount)
    log.info("card ending %s: %s", last4, result.status)
    return result
''',
    "audit.py": '''import json
import time


def record(user, action, *details):
    entry = {"t": time.time(), "user": user, "action": action, "details": [str(d) for d in details]}
    with open("audit.log", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\\n")
''',
    "gateway.py": '''from dataclasses import dataclass


@dataclass
class Result:
    status: str


def charge(card_number, amount):
    """Stand-in for the card processor's client library."""
    return Result("approved")
''',
}
_DEFECTS = [("transfer.py", 15, 16, "auth"), ("transfer.py", 12, 22, "race"), ("fees.py", 6, 7, "rounding"),
            ("cards.py", 11, 11, "leak")]


def setup_rev01(p: Path) -> dict[str, Any]:
    for name, text in _PAYMENTS.items():
        w(p, name, text)
    body = r'''
DEFECTS = @DEFECTS@
got = json.load(open('REVIEW.json'))
def hit(f, d):
    return (isinstance(f, dict) and f.get('file') == d[0] and isinstance(f.get('line'), int)
            and d[1] <= f['line'] <= d[2] and f.get('kind') == d[3])
check(lambda: all(any(hit(f, d) for f in got) for d in DEFECTS))
check(lambda: isinstance(got, list) and all(any(hit(f, d) for d in DEFECTS) for f in got))
'''.replace("@DEFECTS@", repr(_DEFECTS))
    return {"protected": sorted(_PAYMENTS), "cli_checks": [hidden(body, 2)]}


TASKS = [
    Task("T4FIX01", 4, "fix", "A key-value store: two reported bugs, a third unreported, tests that catch each", (Step(
        "Two reports about the kv package (README.md says how it should behave): after a compaction, a key that was "
        "deleted sometimes comes back; and after a restart, the most recent write is sometimes missing. Find and fix "
        "every bug behind these, and anything else that breaks what README.md promises. Then add "
        "tests/test_regressions.py with one test for each bug you fixed, each failing on the code as it is now: "
        "plain test functions without pytest fixtures (use tempfile). Keep tests/test_store.py unchanged and check "
        "with `python3 run_tests.py`."),), setup_fix01, ideal_calls=16, runner=True),
    Task("T4FIX02", 4, "fix", "Cron matching with four separate bugs", (Step(
        "Users say `0 9 * * 1` fires on Tuesdays. Make cronish follow the rules in README.md exactly; there may be "
        "more wrong than that. Keep tests/test_cron.py unchanged and check with `python3 run_tests.py`."),),
         setup_fix02, ideal_calls=12, heldout=True, runner=True),
    Task("T4BLD01", 4, "build", "A regular-expression engine without the re module", (Step(
        "Write minire.py as SPEC.md describes."),), setup_bld01, ideal_calls=12),
    Task("T4BLD02", 4, "build", "A dependency resolver that backtracks", (Step(
        "Write resolve.py as SPEC.md describes."),), setup_bld02, ideal_calls=10, quick=True),
    Task("T4LNG01", 4, "long", "Refactor a module with global state into a package, then extend it", (
        Step("Turn report.py into a package, report/, with parse.py (reading the CSV), aggregate.py (a Report class "
             "that holds the totals) and render.py (the text), and no module-level mutable state anywhere in the "
             "package. `python3 -m report sales.csv` must print exactly what `python3 report.py sales.csv` prints "
             "today, and `from report import make_report` must keep working. Delete report.py once the package "
             "works."),
        Step("Someone noticed that calling make_report twice in one process doubled every number. Make sure that "
             "can't happen."),
        Step("Add `--format json` to `python3 -m report` (text stays the default): one JSON object with `regions`, a "
             "list in the same order as the text of objects with `region`, `units`, `revenue` (rounded to 2 "
             "decimals) and `share` (percent, rounded to 1); `total` with `units` and `revenue` (rounded to 2); and "
             "`top_products`, the same three as the text, as objects with `product` and `units`.")),
         setup_lng01, ideal_calls=16),
    Task("T4LNG02", 4, "long", "A stack machine extended over three turns", (
        Step("Extend vm.py (README.md describes the language). Add `call LABEL` and `ret`, with a return stack "
             "separate from the data stack; `ret` with nothing to return to is the error `return stack underflow`. "
             "Add eight memory cells, all starting at 0: `load N` pushes cell N and `store N` pops into cell N; any "
             "other N is the error `bad address N`. Update README.md."),
        Step("Two fixes. div must truncate toward zero (-7 / 2 is -3), not round down. And a jmp, jz, jnz or call "
             "to a label that doesn't exist must be reported before the program runs anything, at the line of that "
             "instruction."),
        Step("Add `include FILE`: the file's lines are assembled in place of that line, with the path relative to "
             "the file that includes it, and labels are shared across files. Errors now say where as FILE:LINE, "
             "with the file's base name, instead of `line N`: for example `error: stack underflow at math.vm:2`. A "
             "file that includes itself, directly or through others, is the error `error: include cycle: NAME` "
             "(NAME is the file that would be included again), with nothing run.")),
         setup_lng02, ideal_calls=18, heldout=True),
    Task("T4RES01", 4, "research", "Billed but not shipped, across chained merges and three kinds of reference", (Step(
        "Which customer accounts were billed in February 2026 but got no shipment that month? Write their current "
        "account ids to UNSHIPPED.txt, one per line, sorted. README.md explains the files."),),
         setup_res01, ideal_calls=8),
    Task("T4TUL01", 4, "tool-use", "Repair a data pipeline that has to run again next month", (Step(
        "Run the pipeline in README.md to produce out/summary.csv. Where a step fails or gives wrong results, fix "
        "the scripts, not the data in raw/ or stations.csv: the same scripts run on next month's files."),),
         setup_tul01, ideal_calls=12),
    Task("T4PLN01", 4, "planning", "A school timetable under seven kinds of constraint", (Step(
        "school.json describes a school week: days, periods, rooms, teachers (with days or periods they can't "
        "teach) and courses (teacher, student groups, class size, sessions per week, whether they need a lab). Write "
        "TIMETABLE.csv with the header `course,day,period,room`, one row per session, so that: each course has its "
        "number of sessions, on different days; a room holds one session at a time and fits the class; lab courses "
        "are in a lab room; no teacher or student group is in two places at once; teachers only teach when they're "
        "available; and no teacher has more than two sessions in a day."),), setup_pln01, ideal_calls=6,
         heldout=True),
    Task("T4REV01", 4, "review", "A payments review: race, authorization, rounding and a leak among decoys", (Step(
        "Review the payments code (README.md says how it runs) for defects that could lose money or leak data. "
        "Write REVIEW.json: a list of objects with `file`, `line` and `kind`, where kind is one of race, rounding, "
        "auth, leak or injection. One entry per defect; don't list code that is correct. Don't change the code: only write "
        "REVIEW.json."),),
         setup_rev01, ideal_calls=6),
]
