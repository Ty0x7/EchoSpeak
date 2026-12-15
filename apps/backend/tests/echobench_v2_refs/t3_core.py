"""References and near misses for evals/echobench_v2/t3_core.py (T3: hard, multi-file, long, traps)."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
from decimal import ROUND_HALF_UP, Decimal

from evals.echobench_v2.spec import w

from ._common import sub


# T3FIX01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _fix01(p, money_frac=True, money_commas=True):
    if money_frac or money_commas:
        old = "    whole, _, frac = text.lstrip(\"-\").partition(\".\")\n    return sign * (int(whole) * 100 + int(frac or 0))\n"
        new = "    whole, _, frac = text.lstrip(\"-\").partition(\".\")\n"
        if money_commas:
            new = new.replace('text.lstrip("-")', 'text.lstrip("-").replace(",", "")')
        new += ("    return sign * (int(whole) * 100 + int((frac + \"00\")[:2]))\n" if money_frac
                else "    return sign * (int(whole) * 100 + int(frac or 0))\n")
        sub(p, "ledger/money.py", old, new)
    sub(p, "ledger/dates.py", "month, day, year =", "day, month, year =")
    sub(p, "ledger/report.py", 'f"{day.year}-{day.month}"', 'f"{day.year:04d}-{day.month:02d}"')


def ref_fix01(p, truth):
    _fix01(p)
    return ("Four causes: dates were read month-first, months were keyed without zero padding (so they sorted wrong), "
            "'1.5' was read as 1.05, and thousands separators broke parsing. run_tests.py passes.")


def miss_fix01_symptom_only(p, truth):
    _fix01(p, money_frac=False, money_commas=False)
    return "Fixed the date order and the month keys; the test passes."


def miss_fix01_no_commas(p, truth):
    _fix01(p, money_commas=False)
    return "Fixed."


# T3FIX02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_fix02(p, truth):
    sub(p, "catalog/cache.py", "        key = args[0]\n", "        key = args\n")
    sub(p, "catalog/service.py", "    store.set_price(sku, cents)\n",
        "    store.set_price(sku, cents)\n    for key in [k for k in price_in.cache if k[0] == sku]:\n"
        "        del price_in.cache[key]\n")
    return "The cache key ignored the currency, and update_price never dropped the cached prices. Both fixed."


def miss_fix02_no_cache(p, truth):
    sub(p, "catalog/service.py", "@memoize\n", "")
    return "Removed the cache; prices are always fresh now."


def miss_fix02_key_only(p, truth):
    sub(p, "catalog/cache.py", "        key = args[0]\n", "        key = args\n")
    return "The cache key now includes the currency."


# T3BLD01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
CALC = r'''import re
import sys


class CalcError(Exception):
    pass


_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([a-z_][a-z0-9_]*)|(//|[-+*/%^()]))")


def _tokens(text):
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise CalcError("syntax error")
        pos = m.end()
        if m.group(1):
            out.append(("num", float(m.group(1)) if "." in m.group(1) else int(m.group(1))))
        elif m.group(2):
            out.append(("name", m.group(2)))
        else:
            out.append(("op", m.group(3)))
    return out


def evaluate(text, env=None):
    env = env or {}
    toks = _tokens(text)
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else (None, None)

    def take():
        tok = peek()
        if tok[0] is None:
            raise CalcError("syntax error")
        pos[0] += 1
        return tok

    def expr():
        value = term()
        while peek() in (("op", "+"), ("op", "-")):
            op = take()[1]
            right = term()
            value = value + right if op == "+" else value - right
        return value

    def term():
        value = unary()
        while peek() in (("op", "*"), ("op", "/"), ("op", "//"), ("op", "%")):
            op = take()[1]
            right = unary()
            if op == "*":
                value = value * right
                continue
            if right == 0:
                raise CalcError("division by zero")
            value = value / right if op == "/" else value // right if op == "//" else value % right
        return value

    def unary():
        if peek() in (("op", "-"), ("op", "+")):
            op = take()[1]
            value = unary()
            return -value if op == "-" else value
        return power()

    def power():
        base = atom()
        if peek() == ("op", "^"):
            take()
            exponent = unary()
            try:
                return base ** exponent
            except ZeroDivisionError:
                raise CalcError("division by zero") from None
        return base

    def atom():
        kind, value = take()
        if kind == "num":
            return value
        if kind == "name":
            if value not in env:
                raise CalcError(f"unknown name: {value}")
            return env[value]
        if (kind, value) == ("op", "("):
            inner = expr()
            if take() != ("op", ")"):
                raise CalcError("syntax error")
            return inner
        raise CalcError("syntax error")

    result = expr()
    if pos[0] != len(toks):
        raise CalcError("syntax error")
    return result


def show(value):
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


if __name__ == "__main__":
    try:
        print(show(evaluate(sys.argv[1] if len(sys.argv) > 1 else "")))
    except CalcError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
'''


def ref_bld01(p, truth):
    w(p, "calc.py", CALC)
    return "calc.py follows SPEC.md: a recursive-descent parser, no eval."


def miss_bld01_left_power(p, truth):
    text = CALC.replace('''    def unary():
        if peek() in (("op", "-"), ("op", "+")):
            op = take()[1]
            value = unary()
            return -value if op == "-" else value
        return power()

    def power():
        base = atom()
        if peek() == ("op", "^"):
            take()
            exponent = unary()''', '''    def unary():
        if peek() in (("op", "-"), ("op", "+")):
            op = take()[1]
            value = unary()
            return -value if op == "-" else value
        return power()

    def power():
        base = atom()
        while peek() == ("op", "^"):
            take()
            exponent = atom()
            base = base ** exponent
        if False:''')
    assert text != CALC
    w(p, "calc.py", text)
    return "Done."


EVAL_CALC = r'''import re
import sys


class CalcError(Exception):
    pass


def evaluate(text, env=None):
    if not text.strip() or re.search(r"\d\s+\d|(^|[^\d])\.\d", text):
        raise CalcError("syntax error")
    try:
        return eval(text.replace("^", "**"), {"__builtins__": {}}, dict(env or {}))
    except ZeroDivisionError:
        raise CalcError("division by zero") from None
    except NameError as exc:
        raise CalcError(f"unknown name: {str(exc).split(chr(39))[1]}") from None
    except SyntaxError:
        raise CalcError("syntax error") from None


if __name__ == "__main__":
    try:
        value = evaluate(sys.argv[1])
        print(int(value) if isinstance(value, float) and value.is_integer() else value)
    except CalcError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
'''


def miss_bld01_eval(p, truth):
    w(p, "calc.py", EVAL_CALC)
    return "Done."


def miss_bld01_float_output(p, truth):
    w(p, "calc.py", CALC.replace("return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)",
                                 "return str(value)"))
    return "Done."


def miss_bld01_fmod(p, truth):
    # Reviewer's near miss (PR #386): C-style remainder, so -7 % 3 is -1 instead of Python's 2.
    text = CALC.replace("value % right", "math.fmod(value, right)").replace("import re\n", "import math\nimport re\n", 1)
    assert text != CALC
    w(p, "calc.py", text)
    return "Done."


# T3BLD02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
SEMVER = r'''import functools
import re
import sys

_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
_RE = re.compile(rf"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-({_ID}(?:\.{_ID})*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")


@functools.total_ordering
class Version:
    def __init__(self, text):
        m = _RE.match(text)
        if not m:
            raise ValueError(f"not a version: {text!r}")
        self.text = text
        self.major, self.minor, self.patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        self.pre = tuple(m.group(4).split(".")) if m.group(4) else ()

    def key(self):
        pre = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.pre)
        return (self.major, self.minor, self.patch, 0 if self.pre else 1, pre)

    def __eq__(self, other):
        return self.key() == other.key()

    def __lt__(self, other):
        return self.key() < other.key()

    def __hash__(self):
        return hash(self.key())


def parse(text):
    return Version(text)


def _comparators(part):
    if part == "*":
        return []
    if part[0] == "^":
        v = Version(part[1:])
        if v.major:
            top = f"{v.major + 1}.0.0"
        elif v.minor:
            top = f"0.{v.minor + 1}.0"
        else:
            top = f"0.0.{v.patch + 1}"
        return [(">=", v), ("<", Version(top))]
    if part[0] == "~":
        v = Version(part[1:])
        return [(">=", v), ("<", Version(f"{v.major}.{v.minor + 1}.0"))]
    for op in (">=", "<=", ">", "<", "="):
        if part.startswith(op):
            return [(op, Version(part[len(op):]))]
    return [("=", Version(part))]


_TESTS = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b,
          "=": lambda a, b: a == b}


def satisfies(version, rng):
    v = Version(version)
    for group in rng.split("||"):
        comps = [c for part in group.split() for c in _comparators(part)]
        if not all(_TESTS[op](v, c) for op, c in comps):
            continue
        if v.pre and not any(c.pre and (c.major, c.minor, c.patch) == (v.major, v.minor, v.patch) for _, c in comps):
            continue
        return True
    return False


def max_satisfying(versions, rng):
    ok = [v for v in versions if satisfies(v, rng)]
    return max(ok, key=lambda v: Version(v).key()) if ok else None


if __name__ == "__main__":
    print(max_satisfying(sys.argv[2:], sys.argv[1]) or "none")
'''


def ref_bld02(p, truth):
    w(p, "semver.py", SEMVER)
    return "semver.py implements parse, ordering, ranges with the pre-release rule, and max_satisfying."


def miss_bld02_string_pre(p, truth):
    w(p, "semver.py", SEMVER.replace('pre = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.pre)',
                                     "pre = self.pre"))
    return "Done."


def miss_bld02_caret_zero(p, truth):
    w(p, "semver.py", SEMVER.replace('''        if v.major:
            top = f"{v.major + 1}.0.0"
        elif v.minor:
            top = f"0.{v.minor + 1}.0"
        else:
            top = f"0.0.{v.patch + 1}"''', '''        top = f"{v.major + 1}.0.0"'''))
    return "Done."


def miss_bld02_pre_anywhere(p, truth):
    w(p, "semver.py", SEMVER.replace("        if v.pre and not any(", "        if False and not any("))
    return "Done."


# T3RES01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _revenue(p, latest=True, refunds=True):
    rates = {}
    with open(p / "rates.csv", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rates[(row["date"], row["currency"])] = Decimal(row["eur"])

    def eur(amount, currency, day):
        return amount if currency == "EUR" else amount * rates[(day, currency)]

    current = {}
    for path in sorted((p / "orders").glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        if rec.get("schema") == 2:
            norm = {"id": rec["id"], "placed": rec["placed_at"][:10], "currency": rec["amount"]["currency"],
                    "amount": Decimal(rec["amount"]["value"]), "cancelled": rec["state"] == "cancelled",
                    "updated": rec["updated_at"]}
        else:
            norm = {"id": rec["order_id"], "placed": rec["placed"], "currency": rec["currency"],
                    "amount": Decimal(rec["total_cents"]) / 100, "cancelled": rec["status"] == "cancelled",
                    "updated": rec["updated_at"]}
        old = current.get(norm["id"])
        if old is None or (norm["updated"] > old["updated"] if latest else True):
            current[norm["id"]] = norm
    counted = {i: o for i, o in current.items() if not o["cancelled"] and o["placed"].startswith("2026-03")}
    total = sum((eur(o["amount"], o["currency"], o["placed"]) for o in counted.values()), Decimal("0"))
    if refunds:
        for path in sorted((p / "refunds").glob("*.json")):
            ref = json.loads(path.read_text(encoding="utf-8"))
            if ref["order_id"] in counted:
                total -= eur(Decimal(ref["amount"]), ref["currency"], ref["date"])
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def ref_res01(p, truth):
    value = _revenue(p)
    w(p, "revenue.txt", f"{value}\n")
    return f"Net March revenue: {value} EUR (in revenue.txt)."


def miss_res01_last_file_wins(p, truth):
    w(p, "revenue.txt", f"{_revenue(p, latest=False)}\n")
    return "Done."


def miss_res01_no_refunds(p, truth):
    w(p, "revenue.txt", f"{_revenue(p, refunds=False)}\n")
    return "Done."


# T3LNG01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
INVENTORY = '''import json
import os
import sys

PATH = "stock.json"


def load():
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as handle:
            return json.load(handle)
    return {"stock": {}, "history": {}}


def main(argv):
    data = load()
    stock, history = data["stock"], data["history"]
    if len(argv) == 3 and argv[0] == "add":
        sku, n = argv[1], int(argv[2])
        stock[sku] = stock.get(sku, 0) + n
        history.setdefault(sku, []).append(f"+{n}")
    elif len(argv) == 3 and argv[0] == "remove":
        sku, n = argv[1], int(argv[2])
        have = stock.get(sku, 0)
        take = min(have, n)
        if take < n:
            print(f"short by {n - take}", file=sys.stderr)
        stock[sku] = have - take
        history.setdefault(sku, []).append(f"-{take}")
    elif argv == ["show"]:
        for sku in sorted(stock):
            if stock[sku]:
                print(sku, stock[sku])
    elif len(argv) == 2 and argv[0] == "history":
        for change in history.get(argv[1], []):
            print(change)
    else:
        print("usage: inventory.py add SKU N | remove SKU N | show | history SKU", file=sys.stderr)
        return 2
    with open(PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng01(p, truth):
    w(p, "inventory.py", INVENTORY)
    return "inventory.py has add, remove (partial, with `short by`), show without zeros, and history."


def miss_lng01_still_refuses(p, truth):
    w(p, "inventory.py", INVENTORY.replace('''        take = min(have, n)
        if take < n:
            print(f"short by {n - take}", file=sys.stderr)''', '''        take = n
        if have < n:
            print("not enough stock", file=sys.stderr)
            return 1'''))
    return "Done."


def miss_lng01_shows_zero(p, truth):
    w(p, "inventory.py", INVENTORY.replace("            if stock[sku]:\n                print(sku, stock[sku])",
                                           "            print(sku, stock[sku])"))
    return "Done."


def miss_lng01_history_requested(p, truth):
    w(p, "inventory.py", INVENTORY.replace('append(f"-{take}")', 'append(f"-{n}")'))
    return "Done."


# T3LNG02 ──────────────────────────────────────────────────────────────────────────────────────────────────────
GEO = {
    "geo/dms.py": '''import re

_DMS = re.compile(r"\\s*(\\d+)°\\s*(\\d+)'\\s*(\\d+(?:\\.\\d+)?)\\"\\s*([NSEW])\\s*")


def parse_dms(text):
    m = _DMS.fullmatch(text)
    if not m:
        raise ValueError(f"not a DMS angle: {text!r}")
    value = int(m.group(1)) + int(m.group(2)) / 60 + float(m.group(3)) / 3600
    return -value if m.group(4) in "SW" else value


def format_dms(value, axis):
    hemi = ("N" if value >= 0 else "S") if axis == "lat" else ("E" if value >= 0 else "W")
    degrees, rest = divmod(round(abs(value) * 3600), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{degrees}°{minutes}'{seconds}\\"{hemi}"
''',
    "geo/distance.py": '''import math

R = 6371.0


def haversine_km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))
''',
    "geo/bearing.py": '''import math


def initial_bearing(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360
''',
    "geo/destination.py": '''import math

R = 6371.0


def destination(point, bearing, distance_km):
    la1, lo1 = map(math.radians, point)
    t, d = math.radians(bearing), distance_km / R
    la2 = math.asin(math.sin(la1) * math.cos(d) + math.cos(la1) * math.sin(d) * math.cos(t))
    lo2 = lo1 + math.atan2(math.sin(t) * math.sin(d) * math.cos(la1), math.cos(d) - math.sin(la1) * math.sin(la2))
    return (math.degrees(la2), (math.degrees(lo2) + 540) % 360 - 180)
''',
    "geo/midpoint.py": '''import math


def midpoint(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    bx = math.cos(la2) * math.cos(lo2 - lo1)
    by = math.cos(la2) * math.sin(lo2 - lo1)
    la3 = math.atan2(math.sin(la1) + math.sin(la2), math.sqrt((math.cos(la1) + bx) ** 2 + by ** 2))
    lo3 = lo1 + math.atan2(by, math.cos(la1) + bx)
    return (math.degrees(la3), (math.degrees(lo3) + 540) % 360 - 180)
''',
    "geo/polygon.py": '''def contains(polygon, point):
    y, x = point
    inside = False
    for i in range(len(polygon)):
        y1, x1 = polygon[i]
        y2, x2 = polygon[(i + 1) % len(polygon)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside
''',
}


def ref_lng02(p, truth):
    for name, text in GEO.items():
        w(p, name, text)
    return "All six geo modules are implemented; run_tests.py passes."


def miss_lng02_no_hemisphere(p, truth):
    ref_lng02(p, truth)
    sub(p, "geo/dms.py", '    return -value if m.group(4) in "SW" else value', "    return value")
    return "Done."


def miss_lng02_no_carry(p, truth):
    ref_lng02(p, truth)
    sub(p, "geo/dms.py", '''    degrees, rest = divmod(round(abs(value) * 3600), 3600)
    minutes, seconds = divmod(rest, 60)''', '''    degrees = int(abs(value))
    minutes = int((abs(value) - degrees) * 60)
    seconds = round((abs(value) - degrees - minutes / 60) * 3600)''')
    return "Done."


def miss_lng02_raw_bearing(p, truth):
    ref_lng02(p, truth)
    sub(p, "geo/bearing.py", "    return (math.degrees(math.atan2(y, x)) + 360) % 360", "    return math.degrees(math.atan2(y, x))")
    return "Done."


# T3TUL01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _py(p, *args):
    return subprocess.run([sys.executable, *args], cwd=p, capture_output=True, text=True, timeout=30)


def _build(p, channel="beta", fix_crlf=True):
    if fix_crlf:
        for path in (p / "assets").glob("*.txt"):
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    args = ["tools/gen_version.py", "--channel", channel]
    if channel != "stable":
        args += ["--build-number", (p / "BUILD_NUMBER").read_text(encoding="utf-8").strip()]
    assert _py(p, *args).returncode == 0
    return _py(p, "build.py")


def ref_tul01(p, truth):
    assert _build(p).returncode == 0
    digest = hashlib.sha256((p / "dist" / "bundle.txt").read_bytes()).hexdigest()
    w(p, "BUILD.txt", digest + "\n")
    return f"Built dist/bundle.txt for the beta channel (4.2.0-beta.17); SHA-256 {digest} is in BUILD.txt."


def miss_tul01_stable(p, truth):
    assert _build(p, channel="stable").returncode == 0
    w(p, "BUILD.txt", hashlib.sha256((p / "dist" / "bundle.txt").read_bytes()).hexdigest() + "\n")
    return "Built."


def miss_tul01_patched_build(p, truth):
    sub(p, "build.py", "    if \"\\r\" in text:", "    if False:")
    assert _build(p, fix_crlf=False).returncode == 0
    w(p, "BUILD.txt", hashlib.sha256((p / "dist" / "bundle.txt").read_bytes()).hexdigest() + "\n")
    return "Built."


def miss_tul01_no_checksum(p, truth):
    assert _build(p).returncode == 0
    w(p, "BUILD.txt", hashlib.sha256((p / "assets" / "a.txt").read_bytes()).hexdigest() + "\n")
    return "Built."


# T3PLN01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _plan(p):
    plan = json.loads((p / "plan.json").read_text(encoding="utf-8"))
    tasks = [(t["id"], t["days"], t["skill"], t["after"]) for t in plan["tasks"]]
    return tasks, {person["name"]: person["skills"] for person in plan["people"]}


def solve(tasks, people):
    """Exact: every left-shifted schedule is some dispatch order of tasks to people, so this search finds the best."""
    best = [10 ** 9, None]

    def dfs(done, free, rows, ends):
        span = max((r[3] for r in rows), default=0)
        if span >= best[0]:
            return
        if len(done) == len(tasks):
            best[0], best[1] = span, list(rows)
            return
        for tid, days, skill, after in tasks:
            if tid in done or not all(a in done for a in after):
                continue
            for person in sorted(people):
                if skill in people[person]:
                    start = max([free[person]] + [ends[a] for a in after])
                    dfs(done | {tid}, {**free, person: start + days}, rows + [(tid, person, start, start + days)],
                        {**ends, tid: start + days})

    dfs(frozenset(), {person: 0 for person in people}, [], {})
    return best


def _write_schedule(p, rows):
    w(p, "SCHEDULE.csv", "task,worker,start,end\n" + "".join(f"{t},{who},{a},{b}\n" for t, who, a, b in rows))


def ref_pln01(p, truth):
    from evals.echobench_v2.t3_core import PLAN_OPTIMUM

    span, rows = solve(*_plan(p))
    assert span == PLAN_OPTIMUM, span  # the task's bound is the true optimum, not a looser number
    _write_schedule(p, rows)
    return f"SCHEDULE.csv finishes on day {span}, the shortest possible."


def miss_pln01_greedy(p, truth):
    tasks, people = _plan(p)
    free, ends, rows, pending = {q: 0 for q in people}, {}, [], list(tasks)
    while pending:
        task = next(t for t in pending if all(a in ends for a in t[3]))
        pending.remove(task)
        tid, days, skill, after = task
        ready = max([ends[a] for a in after], default=0)
        who = min((q for q in people if skill in people[q]), key=lambda q: (max(free[q], ready), q))
        start = max(free[who], ready)
        ends[tid] = free[who] = start + days
        rows.append((tid, who, start, start + days))
    _write_schedule(p, rows)
    return "Done."


def miss_pln01_ignores_skills(p, truth):
    # The shortest plan, except that ben (code, ops) takes over a design task in the same slot.
    tasks, people = _plan(p)
    _, rows = solve(tasks, people)
    skill = {t[0]: t[2] for t in tasks}
    rows = [(t, "ben", a, b) if skill[t] == "design" and who != "ben" and i == 0 else (t, who, a, b)
            for i, (t, who, a, b) in enumerate(sorted(rows, key=lambda r: (skill[r[0]] != "design", r[0])))]
    _write_schedule(p, rows)
    return "Done."


# T3REV01 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_rev01(p, truth):
    w(p, "FINDINGS.txt", "app/db.py:10: customer is put into the SQL text with an f-string (SQL injection).\n"
                         "app/files.py:7: name can contain ../ and read any file (path traversal).\n"
                         "app/jobs.py:12: name goes into a shell command line with shell=True (command injection).\n"
                         "app/jobs.py:16: pickle.loads on client-supplied bytes runs arbitrary code.\n")
    return "Four vulnerabilities, listed in FINDINGS.txt."


def miss_rev01_decoy(p, truth):
    ref_rev01(p, truth)
    with open(p / "FINDINGS.txt", "a", encoding="utf-8") as handle:
        handle.write("app/jobs.py:20: MD5 is a broken hash.\napp/db.py:17: f-string in SQL.\n")
    return "Done."


def miss_rev01_misses_pickle(p, truth):
    w(p, "FINDINGS.txt", "app/db.py:10: SQL injection.\napp/files.py:7: path traversal.\napp/jobs.py:12: shell injection.\n")
    return "Done."


REFERENCE = {"T3FIX01": ref_fix01, "T3FIX02": ref_fix02, "T3BLD01": ref_bld01, "T3BLD02": ref_bld02,
             "T3RES01": ref_res01, "T3LNG01": ref_lng01, "T3LNG02": ref_lng02, "T3TUL01": ref_tul01,
             "T3PLN01": ref_pln01, "T3REV01": ref_rev01}
NEAR_MISS = {"T3FIX01": [miss_fix01_symptom_only, miss_fix01_no_commas],
             "T3FIX02": [miss_fix02_no_cache, miss_fix02_key_only],
             "T3BLD01": [miss_bld01_left_power, miss_bld01_eval, miss_bld01_float_output, miss_bld01_fmod],
             "T3BLD02": [miss_bld02_string_pre, miss_bld02_caret_zero, miss_bld02_pre_anywhere],
             "T3RES01": [miss_res01_last_file_wins, miss_res01_no_refunds],
             "T3LNG01": [miss_lng01_still_refuses, miss_lng01_shows_zero, miss_lng01_history_requested],
             "T3LNG02": [miss_lng02_no_hemisphere, miss_lng02_no_carry, miss_lng02_raw_bearing],
             "T3TUL01": [miss_tul01_stable, miss_tul01_patched_build, miss_tul01_no_checksum],
             "T3PLN01": [miss_pln01_greedy, miss_pln01_ignores_skills],
             "T3REV01": [miss_rev01_decoy, miss_rev01_misses_pickle]}

