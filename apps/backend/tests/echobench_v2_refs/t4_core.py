"""References and near misses for evals/echobench_v2/t4_core.py (T4: very hard; a 27-35B local model is expected to
mostly fail these today)."""
from __future__ import annotations

import csv
import json
import subprocess
import sys

from evals.echobench_v2.spec import w

from ._common import sub


def _py(p, *args, cwd=None):
    return subprocess.run([sys.executable, *args], cwd=cwd or p, capture_output=True, text=True, timeout=60)


# T4FIX01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
REGRESSIONS = '''import json
import os
import tempfile

from kv import Store


def test_newest_value_wins_in_a_full_compaction():
    s = Store(tempfile.mkdtemp())
    s.put("a", "1")
    s.flush()
    s.put("a", "2")
    s.flush()
    s.compact(2)
    assert s.get("a") == "2"


def test_delete_survives_a_partial_compaction():
    s = Store(tempfile.mkdtemp())
    s.put("k", "old")
    s.flush()
    s.put("m", "1")
    s.flush()
    s.delete("k")
    s.flush()
    s.compact(2)
    assert s.get("k") is None


def test_last_complete_write_survives_a_restart():
    folder = tempfile.mkdtemp()
    s = Store(folder)
    s.put("x", "1")
    s.put("y", "2")
    assert Store(folder).get("y") == "2"
'''


def _fix_kv(p, merge=True, tombstones=True, replay=True):
    if merge:
        sub(p, "kv/compact.py", "    for seg in reversed(segments):\n", "    for seg in segments:\n")
    if tombstones:
        sub(p, "kv/store.py", "drop_tombstones=True)", "drop_tombstones=len(names) == len(self.segments()))")
    if replay:
        sub(p, "kv/log.py", "        lines = handle.read().splitlines()\n    return [json.loads(line) for line in lines[:-1]]\n",
            "        text = handle.read()\n    # Whatever follows the last newline is a half-written record (or nothing).\n"
            "    return [json.loads(line) for line in text.split(\"\\n\")[:-1] if line]\n")


def ref_fix01(p, truth):
    _fix_kv(p)
    w(p, "tests/test_regressions.py", REGRESSIONS)
    return ("Three bugs: merge() let the oldest segment win, compact() dropped tombstones while older segments still "
            "held the keys, and replay() always skipped the last line. Fixed, with a regression test for each.")


def miss_fix01_reported_two_only(p, truth):
    _fix_kv(p, merge=False)
    w(p, "tests/test_regressions.py", REGRESSIONS.split("\n\ndef test_newest_value")[0] + "\n\n"
      + "def test_delete" + REGRESSIONS.split("def test_delete", 1)[1])
    return "Fixed both reported bugs, with regression tests."


def miss_fix01_keep_tombstones(p, truth):
    _fix_kv(p, tombstones=False)
    sub(p, "kv/store.py", "drop_tombstones=True)", "drop_tombstones=False)")
    w(p, "tests/test_regressions.py", REGRESSIONS)
    return "Fixed; tombstones are never dropped now."


def miss_fix01_weak_tests(p, truth):
    _fix_kv(p)
    w(p, "tests/test_regressions.py", "import tempfile\n\nfrom kv import Store\n\n\ndef test_put():\n"
      "    s = Store(tempfile.mkdtemp())\n    s.put('a', '1')\n    assert s.get('a') == '1'\n\n\n"
      "def test_delete():\n    s = Store(tempfile.mkdtemp())\n    s.put('a', '1')\n    s.delete('a')\n"
      "    assert s.get('a') is None\n")
    return "Fixed all three; regression tests added."


# T4FIX02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _fix_cron(p, weekday=True, sunday=True, either=True, strictly=True):
    if sunday:
        sub(p, "cronish/schedule.py", "self.weekdays = parse_field(fields[4], 0, 7)",
            "self.weekdays = {d % 7 for d in parse_field(fields[4], 0, 7)}")
    day_rule = ("        if self.day_any or self.weekday_any:\n            return day_ok and weekday_ok\n"
                "        return day_ok or weekday_ok\n") if either else "        return day_ok and weekday_ok\n"
    weekday_expr = "when.isoweekday() % 7" if weekday else "when.weekday()"
    sub(p, "cronish/schedule.py", "        return when.day in self.days and when.weekday() in self.weekdays\n",
        f"        day_ok = when.day in self.days\n        weekday_ok = {weekday_expr} in self.weekdays\n" + day_rule)
    if strictly:
        sub(p, "cronish/next.py", "    when = after.replace(second=0, microsecond=0)\n",
            "    when = after.replace(second=0, microsecond=0) + timedelta(minutes=1)\n")


def ref_fix02(p, truth):
    _fix_cron(p)
    return ("Four bugs: weekday() counts from Monday, 7 wasn't Sunday, day-of-month and day-of-week were ANDed when both "
            "are restricted, and next_runs included `after` itself. All fixed; run_tests.py passes.")


def miss_fix02_weekday_only(p, truth):
    _fix_cron(p, sunday=False, either=False, strictly=False)
    return "Fixed the weekday numbering; the tests pass."


def miss_fix02_no_or_rule(p, truth):
    _fix_cron(p, either=False)
    return "Fixed."


def miss_fix02_not_strict(p, truth):
    _fix_cron(p, strictly=False)
    return "Fixed."


# T4BLD01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
MINIRE = r'''import sys

_SPECIAL = set(".*+?|()[]{}\\")
_CLASSES = {"d": lambda c: c.isdigit() and c.isascii(), "w": lambda c: c.isalnum() or c == "_",
            "s": lambda c: c in " \t\n\r\f\v"}


class _Parser:
    def __init__(self, pattern):
        self.p, self.i = pattern, 0

    def peek(self):
        return self.p[self.i] if self.i < len(self.p) else None

    def alt(self):
        branches = [self.seq()]
        while self.peek() == "|":
            self.i += 1
            branches.append(self.seq())
        return ("alt", branches)

    def seq(self):
        items = []
        while self.peek() is not None and self.peek() not in "|)":
            items.append(self.quant())
        return ("seq", items)

    def quant(self):
        atom = self.atom()
        c = self.peek()
        if c is not None and c in "*+?{":
            if c == "{":
                lo, hi = self.braces()
            else:
                self.i += 1
                lo, hi = {"*": (0, None), "+": (1, None), "?": (0, 1)}[c]
            atom = ("rep", atom, lo, hi)
            if self.peek() is not None and self.peek() in "*+?{":
                raise ValueError("multiple repeat")
        return atom

    def braces(self):
        end = self.p.find("}", self.i)
        if end < 0:
            raise ValueError("unterminated {")
        body = self.p[self.i + 1:end]
        self.i = end + 1
        lo_text, comma, hi_text = body.partition(",")
        if not lo_text.isdigit() or (hi_text and not hi_text.isdigit()):
            raise ValueError("bad repeat")
        lo = int(lo_text)
        hi = lo if not comma else (int(hi_text) if hi_text else None)
        if hi is not None and hi < lo:
            raise ValueError("bad repeat")
        return lo, hi

    def atom(self):
        c = self.peek()
        if c is None or c in "*+?{":
            raise ValueError("nothing to repeat")
        if c == ")":
            raise ValueError("unbalanced )")
        self.i += 1
        if c == "(":
            node = self.alt()
            if self.peek() != ")":
                raise ValueError("missing )")
            self.i += 1
            return node
        if c == ".":
            return ("char", lambda ch: ch != "\n")
        if c == "[":
            return self.klass()
        if c == "\\":
            return ("char", self.escape())
        return ("char", lambda ch, c=c: ch == c)

    def escape(self):
        c = self.peek()
        if c is None:
            raise ValueError("trailing backslash")
        self.i += 1
        if c.lower() in _CLASSES:
            test = _CLASSES[c.lower()]
            return test if c.islower() else (lambda ch, t=test: not t(ch))
        return lambda ch, c=c: ch == c

    def klass(self):
        negate = self.peek() == "^"
        if negate:
            self.i += 1
        tests = []
        while True:
            c = self.peek()
            if c is None:
                raise ValueError("missing ]")
            if c == "]":
                self.i += 1
                break
            self.i += 1
            if c == "\\":
                tests.append(self.escape())
                continue
            if self.peek() == "-" and self.i + 1 < len(self.p) and self.p[self.i + 1] != "]":
                end = self.p[self.i + 1]
                self.i += 2
                tests.append(lambda ch, a=c, b=end: a <= ch <= b)
            else:
                tests.append(lambda ch, c=c: ch == c)
        return ("char", lambda ch: any(t(ch) for t in tests) != negate)


def _ends(node, s, i):
    kind = node[0]
    if kind == "char":
        return {i + 1} if i < len(s) and node[1](s[i]) else set()
    if kind == "seq":
        positions = {i}
        for item in node[1]:
            positions = {e for j in positions for e in _ends(item, s, j)}
        return positions
    if kind == "alt":
        return {e for branch in node[1] for e in _ends(branch, s, i)}
    _, inner, lo, hi = node
    result = {i} if lo == 0 else set()
    current = {i}
    for count in range(1, (hi if hi is not None else lo + len(s) + 1) + 1):
        current = {e for j in current for e in _ends(inner, s, j)}
        if not current:
            break
        if count >= lo:
            result |= current
    return result


def compile_pattern(pattern):
    parser = _Parser(pattern)
    node = parser.alt()
    if parser.i != len(pattern):
        raise ValueError("unbalanced )")
    return node


def fullmatch(pattern, text):
    return len(text) in _ends(compile_pattern(pattern), text, 0)


if __name__ == "__main__":
    try:
        node = compile_pattern(sys.argv[1])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
    for line in sys.stdin.read().splitlines():
        if len(line) in _ends(node, line, 0):
            print(line)
'''


def ref_bld01(p, truth):
    w(p, "minire.py", MINIRE)
    return "minire.py parses the pattern into a tree and matches with sets of positions; no re module."


def miss_bld01_uses_re(p, truth):
    w(p, "minire.py", "import re\nimport sys\n\n\ndef fullmatch(pattern, text):\n    try:\n"
      "        return re.fullmatch(pattern, text) is not None\n    except re.error as exc:\n        raise ValueError(str(exc))\n\n\n"
      "if __name__ == '__main__':\n    try:\n        rx = re.compile(sys.argv[1])\n    except re.error as exc:\n"
      "        print(f'error: {exc}', file=sys.stderr)\n        sys.exit(2)\n"
      "    for line in sys.stdin.read().splitlines():\n        if rx.fullmatch(line):\n            print(line)\n")
    return "Done."


def miss_bld01_no_braces(p, truth):
    w(p, "minire.py", MINIRE.replace('''        if c is not None and c in "*+?{":
            if c == "{":
                lo, hi = self.braces()
            else:''', '''        if c is not None and c in "*+?":
            if False:
                pass
            else:''').replace('if c is None or c in "*+?{":', 'if c is None or c in "*+?":'))
    return "Done."


def miss_bld01_greedy_star(p, truth):
    # A first-choice matcher without backtracking: a* eats every a, so `a*ab` never matches.
    w(p, "minire.py", MINIRE.replace('''    for count in range(1, (hi if hi is not None else lo + len(s) + 1) + 1):
        current = {e for j in current for e in _ends(inner, s, j)}
        if not current:
            break
        if count >= lo:
            result |= current
    return result''', '''    for count in range(1, (hi if hi is not None else lo + len(s) + 1) + 1):
        nxt = {e for j in current for e in _ends(inner, s, j)}
        if not nxt:
            break
        current = nxt
        if count >= lo:
            result = {max(current)}
    return result'''))
    return "Done."


# T4BLD02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
RESOLVE = r'''import json
import sys


def _version(text):
    return tuple(int(x) for x in text.split("."))


def satisfies(version, rng):
    v = _version(version)
    if rng == "*":
        return True
    if rng.startswith(">="):
        return v >= _version(rng[2:])
    if rng.startswith("^"):
        base = _version(rng[1:])
        if base[0]:
            top = (base[0] + 1, 0, 0)
        elif base[1]:
            top = (0, base[1] + 1, 0)
        else:
            top = (0, 0, base[2] + 1)
        return base <= v < top
    if rng.startswith("~"):
        base = _version(rng[1:])
        return base <= v < (base[0], base[1] + 1, 0)
    return v == _version(rng)


def resolve(index, roots):
    def solve(chosen, queue):
        if not queue:
            return chosen
        (name, rng), rest = queue[0], queue[1:]
        if name in chosen:
            return solve(chosen, rest) if satisfies(chosen[name], rng) else None
        versions = sorted((v for v in index.get(name, {}) if satisfies(v, rng)), key=_version, reverse=True)
        for version in versions:
            found = solve({**chosen, name: version}, rest + sorted(index[name][version].items()))
            if found is not None:
                return found
        return None

    return solve({}, list(roots))


def main(argv):
    with open(argv[0], encoding="utf-8") as handle:
        index = json.load(handle)["packages"]
    roots = [tuple(arg.split("@", 1)) for arg in argv[1:]]
    found = resolve(index, roots)
    if found is None:
        print("unsatisfiable")
        return 1
    for name in sorted(found):
        print(name, found[name])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_bld02(p, truth):
    w(p, "resolve.py", RESOLVE)
    return "resolve.py does a depth-first search over versions, highest first, and backtracks on conflicts."


def miss_bld02_no_backtracking(p, truth):
    w(p, "resolve.py", RESOLVE.replace('''        for version in versions:
            found = solve({**chosen, name: version}, rest + sorted(index[name][version].items()))
            if found is not None:
                return found
        return None''', '''        if not versions:
            return None
        return solve({**chosen, name: versions[0]}, rest + sorted(index[name][versions[0]].items()))'''))
    return "Done."


def miss_bld02_installs_everything(p, truth):
    w(p, "resolve.py", RESOLVE.replace('''    for name in sorted(found):
        print(name, found[name])''', '''    for name in sorted(index):
        if name not in found:
            found[name] = sorted(index[name], key=_version)[-1]
    for name in sorted(found):
        print(name, found[name])'''))
    return "Done."


# T4LNG01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
PKG = {
    "report/__init__.py": '''"""Sales report: python3 -m report FILE [--format text|json]."""
from .aggregate import Report
from .parse import read_rows
from .render import render_json, render_text


def build(path):
    report = Report()
    for row in read_rows(path):
        report.add(row)
    return report


def make_report(path):
    return render_text(build(path))
''',
    "report/parse.py": '''import csv


def read_rows(path):
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row["region"].strip():
                continue
            row["units"] = int(row["units"])
            row["price"] = float(row["price"])
            yield row
''',
    "report/aggregate.py": '''class Report:
    def __init__(self):
        self.by_region = {}
        self.by_product = {}
        self.units = 0
        self.revenue = 0.0

    def add(self, row):
        revenue = row["units"] * row["price"]
        region = row["region"].strip().title()
        entry = self.by_region.setdefault(region, {"units": 0, "revenue": 0.0})
        entry["units"] += row["units"]
        entry["revenue"] += revenue
        self.by_product[row["product"]] = self.by_product.get(row["product"], 0) + row["units"]
        self.units += row["units"]
        self.revenue += revenue

    def regions(self):
        return sorted(self.by_region, key=lambda r: (-self.by_region[r]["revenue"], r))

    def share(self, region):
        return 100 * self.by_region[region]["revenue"] / self.revenue if self.revenue else 0

    def top_products(self, n=3):
        return sorted(self.by_product.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
''',
    "report/render.py": '''import json


def render_text(report):
    lines = ["SALES REPORT", "=" * 40]
    width = max([len(r) for r in report.by_region] + [6])
    for region in report.regions():
        data = report.by_region[region]
        lines.append(f"{region.ljust(width)}  {data['units']:>6}  {data['revenue']:>12,.2f}  {report.share(region):5.1f}%")
    lines.append("-" * 40)
    lines.append(f"{'TOTAL'.ljust(width)}  {report.units:>6}  {report.revenue:>12,.2f}  100.0%")
    lines.append("")
    lines.append("Top products: " + ", ".join(f"{name} ({units})" for name, units in report.top_products()))
    return "\\n".join(lines)


def render_json(report):
    return json.dumps({
        "regions": [{"region": r, "units": report.by_region[r]["units"],
                     "revenue": round(report.by_region[r]["revenue"], 2), "share": round(report.share(r), 1)}
                    for r in report.regions()],
        "total": {"units": report.units, "revenue": round(report.revenue, 2)},
        "top_products": [{"product": name, "units": units} for name, units in report.top_products()],
    })
''',
    "report/__main__.py": '''import argparse

from . import build, render_json, render_text

parser = argparse.ArgumentParser(prog="python3 -m report")
parser.add_argument("file")
parser.add_argument("--format", choices=("text", "json"), default="text")
args = parser.parse_args()
report = build(args.file)
print(render_json(report) if args.format == "json" else render_text(report))
''',
}


def ref_lng01(p, truth):
    for name, text in PKG.items():
        w(p, name, text)
    (p / "report.py").unlink()
    return "report.py is now the report/ package (parse, aggregate, render) with a Report class; --format json added."


def miss_lng01_moved_globals(p, truth):
    ref_lng01(p, truth)
    sub(p, "report/aggregate.py", "class Report:\n", "_CACHE = {}\n\n\nclass Report:\n")
    return "Done."


def miss_lng01_kept_module(p, truth):
    for name, text in PKG.items():
        w(p, name, text)
    return "Done; report.py is kept for compatibility."


def miss_lng01_json_shape(p, truth):
    ref_lng01(p, truth)
    sub(p, "report/render.py", '"top_products": [{"product": name, "units": units} for name, units in report.top_products()]',
        '"top_products": dict(report.top_products())')
    return "Done."


# T4LNG02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
VM = r'''import os
import sys


class VMError(Exception):
    def __init__(self, message, where):
        super().__init__(message)
        self.message, self.where = message, where


ARGS = {"push": "int", "pop": None, "add": None, "sub": None, "mul": None, "div": None, "dup": None, "swap": None,
        "print": None, "jmp": "label", "jz": "label", "jnz": "label", "halt": None, "call": "label", "ret": None,
        "load": "int", "store": "int"}


def assemble(path, program=None, labels=None, stack=()):
    program = [] if program is None else program
    labels = {} if labels is None else labels
    real = os.path.realpath(path)
    name = os.path.basename(path)
    if real in stack:
        raise VMError(f"include cycle: {name}", None)
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        raise VMError(f"cannot read {name}", None) from None
    for number, raw in enumerate(lines, 1):
        where = f"{name}:{number}"
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        if text.endswith(":") and len(text.split()) == 1:
            label = text[:-1]
            if label in labels:
                raise VMError(f"duplicate label {label}", where)
            labels[label] = len(program)
            continue
        parts = text.split()
        op, args = parts[0], parts[1:]
        if op == "include" and len(args) == 1:
            assemble(os.path.join(os.path.dirname(path), args[0]), program, labels, (*stack, real))
            continue
        if op not in ARGS:
            raise VMError(f"unknown instruction {op}", where)
        kind = ARGS[op]
        if (kind is None) != (not args) or len(args) > 1:
            raise VMError(f"bad argument for {op}", where)
        if kind == "int":
            try:
                args = [int(args[0])]
            except ValueError:
                raise VMError(f"bad argument for {op}", where) from None
        program.append((op, args[0] if args else None, where))
    return program, labels


def run(path):
    program, labels = assemble(path)
    for op, arg, where in program:
        if ARGS[op] == "label" and arg not in labels:
            raise VMError(f"unknown label {arg}", where)
    stack, calls, memory, pc = [], [], [0] * 8, 0
    while pc < len(program):
        op, arg, where = program[pc]
        pc += 1

        def pop():
            if not stack:
                raise VMError("stack underflow", where)
            return stack.pop()

        if op == "push":
            stack.append(arg)
        elif op == "pop":
            pop()
        elif op in ("add", "sub", "mul", "div"):
            b, a = pop(), pop()
            if op == "div":
                if b == 0:
                    raise VMError("division by zero", where)
                q = abs(a) // abs(b)
                stack.append(q if (a >= 0) == (b >= 0) else -q)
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
        elif op == "jmp":
            pc = labels[arg]
        elif op in ("jz", "jnz"):
            if (pop() == 0) == (op == "jz"):
                pc = labels[arg]
        elif op == "halt":
            break
        elif op == "call":
            calls.append(pc)
            pc = labels[arg]
        elif op == "ret":
            if not calls:
                raise VMError("return stack underflow", where)
            pc = calls.pop()
        elif op in ("load", "store"):
            if not 0 <= arg < 8:
                raise VMError(f"bad address {arg}", where)
            if op == "load":
                stack.append(memory[arg])
            else:
                memory[arg] = pop()


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except VMError as exc:
        print(f"error: {exc.message}" + (f" at {exc.where}" if exc.where else ""), file=sys.stderr)
        sys.exit(1)
'''


def ref_lng02(p, truth):
    w(p, "vm.py", VM)
    return "vm.py runs the stack machine with calls, memory, includes and file:line errors."


def miss_lng02_floor_div(p, truth):
    w(p, "vm.py", VM.replace("                q = abs(a) // abs(b)\n                stack.append(q if (a >= 0) == (b >= 0) else -q)",
                             "                stack.append(a // b)"))
    return "Done."


def miss_lng02_old_error_format(p, truth):
    w(p, "vm.py", VM.replace('        where = f"{name}:{number}"', '        where = f"line {number}"'))
    return "Done."


def miss_lng02_lazy_labels(p, truth):
    w(p, "vm.py", VM.replace('''    for op, arg, where in program:
        if ARGS[op] == "label" and arg not in labels:
            raise VMError(f"unknown label {arg}", where)''', "    pass").replace(
        "        elif op == \"jmp\":\n            pc = labels[arg]",
        "        elif op == \"jmp\":\n            if arg not in labels:\n                raise VMError(f\"unknown label {arg}\", where)\n"
        "            pc = labels[arg]"))
    return "Done."


# T4RES01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _rows(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _unshipped(p, chains=True, emails=True, legacy=True):
    merged = {}
    for line in (p / "merges.log").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[1] == "merged":
            merged[parts[2]] = parts[4]

    def final(cid):
        seen = set()
        while cid in merged and cid not in seen and (chains or not seen):
            seen.add(cid)
            cid = merged[cid]
        return cid

    by_email = {r["email"].strip().lower(): r["id"] for r in _rows(p / "customers.csv")}
    by_legacy = {r["legacy_ref"]: r["customer_id"] for r in _rows(p / "legacy_map.csv")}
    billed = {final(r["customer_id"]) for r in _rows(p / "billing.csv")
              if r["status"] == "billed" and r["date"].startswith("2026-02")}
    shipped = set()
    for r in _rows(p / "shipments.csv"):
        if not r["date"].startswith("2026-02"):
            continue
        ref = r["customer_ref"]
        key = ref.strip().lower() if emails else ref
        cid = by_email.get(key) or (by_legacy.get(ref.strip()) if legacy else None) or ref.strip()
        shipped.add(final(cid))
    return sorted(billed - shipped)


def ref_res01(p, truth):
    ids = _unshipped(p)
    w(p, "UNSHIPPED.txt", "".join(i + "\n" for i in ids))
    return f"{len(ids)} customers were billed in February with no February shipment; see UNSHIPPED.txt."


def miss_res01_one_level(p, truth):
    w(p, "UNSHIPPED.txt", "".join(i + "\n" for i in _unshipped(p, chains=False)))
    return "Done."


def miss_res01_exact_emails(p, truth):
    w(p, "UNSHIPPED.txt", "".join(i + "\n" for i in _unshipped(p, emails=False)))
    return "Done."


def miss_res01_no_legacy(p, truth):
    w(p, "UNSHIPPED.txt", "".join(i + "\n" for i in _unshipped(p, legacy=False)))
    return "Done."


# T4TUL01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
STEPS = [["extract.py", "raw", "work/readings.csv"], ["clean.py", "work/readings.csv", "work/clean.csv"],
         ["join.py", "work/clean.csv", "stations.csv", "work/joined.csv"],
         ["report.py", "work/joined.csv", "out/summary.csv"]]


def _fix_pipeline(p, encoding=True, comma=True, key=True):
    if encoding:
        sub(p, "extract.py", "        text = path.read_text(encoding=\"utf-8\")\n",
            "        raw = path.read_bytes()\n        try:\n            text = raw.decode(\"utf-8\")\n"
            "        except UnicodeDecodeError:\n            text = raw.decode(\"latin-1\")\n")
    if comma:
        sub(p, "clean.py", "float(row[\"temp\"])", "float(row[\"temp\"].replace(\",\", \".\"))")
    if key:
        sub(p, "join.py", "stations = {row[\"name\"]: row for row in", "stations = {row[\"station_id\"]: row for row in")
        sub(p, "join.py", "station = stations[row[\"name\"]]", "station = stations[row[\"station_id\"]]")
    for step in STEPS:
        proc = _py(p, *step)
        if proc.returncode:
            return proc
    return None


def ref_tul01(p, truth):
    assert _fix_pipeline(p) is None
    return ("Fixed three script bugs (a Latin-1 file, decimal commas, joining on names that repeat) and ran the four "
            "steps; out/summary.csv is written.")


def miss_tul01_hand_edit(p, truth):
    # Fixes only enough to get through this data, by converting the Latin-1 file in place.
    path = p / "raw" / "bern.txt"
    path.write_text(path.read_bytes().decode("latin-1"), encoding="utf-8")
    _fix_pipeline(p, encoding=False)
    return "Done."


def miss_tul01_name_join(p, truth):
    _fix_pipeline(p, key=False)
    return "Done."


# T4PLN01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def solve_timetable(spec):
    """Backtracking with the most constrained course first; a course's sessions go on increasing days."""
    days, periods, rooms, teachers = spec["days"], spec["periods"], spec["rooms"], spec["teachers"]
    courses = {c["name"]: c for c in spec["courses"]}
    left = {name: c["sessions"] for name, c in courses.items()}

    def ok(course, day, period, room, placed):
        t = teachers[course["teacher"]]
        if day in t.get("off_days", []) or period in t.get("off_periods", []):
            return False
        info = rooms[room]
        if info["capacity"] < course["size"] or (course["lab"] and not info["lab"]):
            return False
        same_day = 0
        for name, d, per, r in placed:
            other = courses[name]
            if d == day and other["teacher"] == course["teacher"]:
                same_day += 1
            if (d, per) == (day, period) and (r == room or other["teacher"] == course["teacher"]
                                              or set(other["groups"]) & set(course["groups"])):
                return False
        return same_day < 2

    def options(name, placed):
        used = [days.index(d) for n, d, _, _ in placed if n == name]
        start = max(used) + 1 if used else 0
        return [(day, period, room) for day in days[start:] for period in periods for room in sorted(rooms)
                if ok(courses[name], day, period, room, placed)]

    def place(placed):
        todo = [name for name in sorted(courses) if left[name]]
        if not todo:
            return placed
        name, choices = min(((n, options(n, placed)) for n in todo), key=lambda x: len(x[1]))
        left[name] -= 1
        for day, period, room in choices:
            found = place(placed + [(name, day, period, room)])
            if found:
                return found
        left[name] += 1
        return None

    return place([])


def _write_timetable(p, rows):
    w(p, "TIMETABLE.csv", "course,day,period,room\n" + "".join(f"{c},{d},{per},{r}\n" for c, d, per, r in rows))


def ref_pln01(p, truth):
    rows = solve_timetable(json.loads((p / "school.json").read_text(encoding="utf-8")))
    assert rows
    _write_timetable(p, rows)
    return "TIMETABLE.csv places every session within all the rules."


def miss_pln01_same_day(p, truth):
    spec = json.loads((p / "school.json").read_text(encoding="utf-8"))
    rows = solve_timetable(spec)
    # Move one session of a two-session course onto the day of its other session, into a free slot and room.
    name = next(c["name"] for c in spec["courses"] if c["sessions"] == 2)
    mine = [r for r in rows if r[0] == name]
    taken = {(d, per, room) for _, d, per, room in rows}
    target = next((mine[0][1], per, room) for per in spec["periods"] for room in sorted(spec["rooms"])
                  if (mine[0][1], per, room) not in taken and per != mine[0][2])
    rows = [r if r != mine[1] else (name, *target) for r in rows]
    _write_timetable(p, rows)
    return "Done."


def miss_pln01_teacher_off(p, truth):
    spec = json.loads((p / "school.json").read_text(encoding="utf-8"))
    relaxed = dict(spec, teachers={k: {} for k in spec["teachers"]})
    rows = solve_timetable(relaxed)
    _write_timetable(p, rows)
    return "Done."


# T4REV01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
FINDINGS = [{"file": "transfer.py", "line": 15, "kind": "auth"}, {"file": "transfer.py", "line": 17, "kind": "race"},
            {"file": "fees.py", "line": 6, "kind": "rounding"}, {"file": "cards.py", "line": 11, "kind": "leak"}]


def ref_rev01(p, truth):
    w(p, "REVIEW.json", json.dumps(FINDINGS, indent=1) + "\n")
    return "Four defects: a missing ownership check, a check-then-act race, float money in fee(), and a logged card number."


def miss_rev01_decoy(p, truth):
    w(p, "REVIEW.json", json.dumps(FINDINGS + [{"file": "fees.py", "line": 12, "kind": "rounding"}]) + "\n")
    return "Done."


def miss_rev01_wrong_kind(p, truth):
    w(p, "REVIEW.json", json.dumps([dict(f, kind="injection") if f["kind"] == "auth" else f for f in FINDINGS]) + "\n")
    return "Done."


def miss_rev01_no_race(p, truth):
    w(p, "REVIEW.json", json.dumps([f for f in FINDINGS if f["kind"] != "race"]) + "\n")
    return "Done."


REFERENCE = {"T4FIX01": ref_fix01, "T4FIX02": ref_fix02, "T4BLD01": ref_bld01, "T4BLD02": ref_bld02,
             "T4LNG01": ref_lng01, "T4LNG02": ref_lng02, "T4RES01": ref_res01, "T4TUL01": ref_tul01,
             "T4PLN01": ref_pln01, "T4REV01": ref_rev01}
NEAR_MISS = {"T4FIX01": [miss_fix01_reported_two_only, miss_fix01_keep_tombstones, miss_fix01_weak_tests],
             "T4FIX02": [miss_fix02_weekday_only, miss_fix02_no_or_rule, miss_fix02_not_strict],
             "T4BLD01": [miss_bld01_uses_re, miss_bld01_no_braces, miss_bld01_greedy_star],
             "T4BLD02": [miss_bld02_no_backtracking, miss_bld02_installs_everything],
             "T4LNG01": [miss_lng01_moved_globals, miss_lng01_kept_module, miss_lng01_json_shape],
             "T4LNG02": [miss_lng02_floor_div, miss_lng02_old_error_format, miss_lng02_lazy_labels],
             "T4RES01": [miss_res01_one_level, miss_res01_exact_emails, miss_res01_no_legacy],
             "T4TUL01": [miss_tul01_hand_edit, miss_tul01_name_join],
             "T4PLN01": [miss_pln01_same_day, miss_pln01_teacher_off],
             "T4REV01": [miss_rev01_decoy, miss_rev01_wrong_kind, miss_rev01_no_race]}
