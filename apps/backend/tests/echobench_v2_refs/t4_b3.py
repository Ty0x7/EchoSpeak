"""References and near misses for evals/echobench_v2/t4_b3.py (T4, batch 3: long and planning).

The long references are complete programs after the last turn (a spreadsheet evaluator, a multi-currency ledger, a
minimal unified diff with its applier); the hidden checks compare them with hand-written expected outputs or verify
structural properties (a diff must apply, be minimal and have the right hunks). The planning solvers are exact and
written independently of the hidden checks' solvers.
"""
from __future__ import annotations

import csv
import functools
import itertools
import json

from evals.echobench_v2.spec import w

from ._b3 import bits, write_csv


# T4LNG21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
SHEET = r'''import re
import sys
from decimal import ROUND_HALF_UP, Decimal


class Err(Exception):
    def __init__(self, code):
        self.code = code


TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([A-Z]+[0-9]+(?::[A-Z]+[0-9]+)?)\b|([A-Z]+)\s*\(|(<>|<=|>=|[-+*/(),=<>]))")
CELL = re.compile(r"^([A-Z])([0-9]+)$")


def tokens(text):
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise SyntaxError(text[pos:])
        if m.group(1):
            out.append(("num", float(m.group(1))))
        elif m.group(2):
            out.append(("ref", m.group(2)))
        elif m.group(3):
            out.append(("fn", m.group(3)))
        else:
            out.append(("op", m.group(4)))
        pos = m.end()
    return out


class Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("end", None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def compare(self):
        left = self.additive()
        while self.peek()[0] == "op" and self.peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            left = ("cmp", op, left, self.additive())
        return left

    def additive(self):
        left = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.take()[1]
            left = ("bin", op, left, self.term())
        return left

    def term(self):
        left = self.unary()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = self.take()[1]
            left = ("bin", op, left, self.unary())
        return left

    def unary(self):
        if self.peek() == ("op", "-"):
            self.take()
            return ("neg", self.unary())
        if self.peek() == ("op", "+"):
            self.take()
            return self.unary()
        return self.atom()

    def atom(self):
        kind, value = self.take()
        if kind == "num":
            return ("num", value)
        if kind == "ref":
            return ("range", value) if ":" in value else ("ref", value)
        if kind == "fn":
            args = []
            if self.peek() != ("op", ")"):
                args.append(self.compare())
                while self.peek() == ("op", ","):
                    self.take()
                    args.append(self.compare())
            self.take()
            return ("fn", value, args)
        if (kind, value) == ("op", "("):
            node = self.compare()
            self.take()
            return node
        raise SyntaxError(value)


def key(name):
    m = CELL.match(name)
    return int(m.group(2)), m.group(1)


def expand(rng):
    a, b = rng.split(":")
    (r1, c1), (r2, c2) = key(a), key(b)
    return [f"{chr(c)}{r}" for r in range(r1, r2 + 1) for c in range(ord(c1), ord(c2) + 1)]


def refs(node):
    if node[0] == "ref":
        return [node[1]]
    if node[0] == "range":
        return expand(node[1])
    return [r for child in node[1:] if isinstance(child, tuple) for r in refs(child)] + \
        [r for child in (node[2] if node[0] == "fn" else []) for r in refs(child)]


class Sheet:
    def __init__(self, cells):
        self.raw = cells
        self.ast = {}
        for name, value in cells.items():
            if value.startswith("="):
                self.ast[name] = Parser(tokens(value[1:])).compare()
            else:
                self.ast[name] = ("num", float(value))
        self.cycle = self.find_cycles()
        self.memo = {}

    def find_cycles(self):
        graph = {n: [r for r in refs(a) if r in self.ast] for n, a in self.ast.items()}
        index, low, stack, on, out, counter = {}, {}, [], set(), set(), [0]

        def strong(v):
            index[v] = low[v] = counter[0]
            counter[0] += 1
            stack.append(v)
            on.add(v)
            for u in graph[v]:
                if u not in index:
                    strong(u)
                    low[v] = min(low[v], low[u])
                elif u in on:
                    low[v] = min(low[v], index[u])
            if low[v] == index[v]:
                comp = []
                while True:
                    u = stack.pop()
                    on.discard(u)
                    comp.append(u)
                    if u == v:
                        break
                if len(comp) > 1 or v in graph[v]:
                    out.update(comp)
        sys.setrecursionlimit(10000)
        for v in graph:
            if v not in index:
                strong(v)
        return out

    def value(self, name):
        if name in self.cycle:
            raise Err("#CYCLE!")
        if name not in self.ast:
            return None
        if name not in self.memo:
            try:
                self.memo[name] = ("ok", self.ev(self.ast[name]))
            except Err as exc:
                self.memo[name] = ("err", exc.code)
        kind, v = self.memo[name]
        if kind == "err":
            raise Err(v)
        return v

    def num(self, node):
        if node[0] == "range":
            raise Err("#VALUE!")
        v = self.ev(node)
        return 0.0 if v is None else v

    def ev(self, node):
        kind = node[0]
        if kind == "num":
            return node[1]
        if kind == "ref":
            v = self.value(node[1])
            return 0.0 if v is None else v
        if kind == "neg":
            return -self.num(node[1])
        if kind == "bin":
            a, b = self.num(node[2]), self.num(node[3])
            if node[1] == "/":
                if b == 0:
                    raise Err("#DIV/0!")
                return a / b
            return a + b if node[1] == "+" else a - b if node[1] == "-" else a * b
        if kind == "cmp":
            a, b = self.num(node[2]), self.num(node[3])
            return float({"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[node[1]])
        if kind == "fn":
            name, args = node[1], node[2]
            if name == "IF":
                return self.num(args[1]) if self.num(args[0]) != 0 else self.num(args[2])
            if name == "IFERROR":
                try:
                    return self.num(args[0])
                except Err as exc:
                    if exc.code == "#CYCLE!":
                        raise
                    return self.num(args[1])
            if name not in ("SUM", "MIN", "MAX", "AVERAGE"):
                raise Err("#NAME?")
            values = []
            for arg in args:
                cells = expand(arg[1]) if arg[0] == "range" else [arg[1]] if arg[0] == "ref" else None
                if cells is None:
                    values.append(self.ev(arg))
                    continue
                for cell in cells:
                    v = self.value(cell)
                    if v is not None:
                        values.append(v)
            if name == "SUM":
                return sum(values)
            if name == "AVERAGE":
                if not values:
                    raise Err("#DIV/0!")
                return sum(values) / len(values)
            if not values:
                return 0.0
            return min(values) if name == "MIN" else max(values)
        raise Err("#VALUE!")


def show(v):
    d = Decimal(repr(v)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def main(argv):
    cells = {}
    with open(argv[0], encoding="utf-8") as handle:
        for line in handle:
            if "=" in line and line.strip() and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                cells[name.strip()] = value.strip()
    sheet = Sheet(cells)
    for name in sorted(cells, key=key):
        try:
            print(f"{name} = {show(sheet.value(name))}")
        except Err as exc:
            print(f"{name} = {exc.code}")


if __name__ == "__main__":
    main(sys.argv[1:])
'''


def ref_lng21(p, truth):
    w(p, "sheet.py", SHEET)
    return "sheet.py evaluates formulas with functions, errors, cycles, IF/IFERROR and the 2-decimal output."


def miss_lng21_python_round(p, truth):
    w(p, "sheet.py", SHEET.replace('''    d = Decimal(repr(v)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    text = format(d, "f")''', '''    text = str(round(v, 2))'''))
    return "Done."


def miss_lng21_iferror_catches_cycle(p, truth):
    w(p, "sheet.py", SHEET.replace('''                    if exc.code == "#CYCLE!":
                        raise
''', ""))
    return "Done."


def miss_lng21_eager_if(p, truth):
    w(p, "sheet.py", SHEET.replace(
        '                return self.num(args[1]) if self.num(args[0]) != 0 else self.num(args[2])',
        '                cond, yes, no = self.num(args[0]), self.num(args[1]), self.num(args[2])\n'
        '                return yes if cond != 0 else no'))
    return "Done."


def miss_lng21_name_order(p, truth):
    w(p, "sheet.py", SHEET.replace("    for name in sorted(cells, key=key):", "    for name in sorted(cells):"))
    return "Done."


# T4LNG22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
LEDGER = r'''import sys
from decimal import ROUND_HALF_EVEN, Decimal

CENT = Decimal("0.01")


def run(path, at=None):
    accounts, rates, out_today, errors = {}, {"EUR": Decimal(1)}, {}, []
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    for number, raw in enumerate(lines, 1):
        parts = raw.split()
        if not parts or parts[0].startswith("#"):
            continue
        date, command, args = parts[0], parts[1], parts[2:]
        if at is not None and date > at:
            break
        reason = step(date, command, args, accounts, rates, out_today)
        if reason:
            errors.append(f"line {number}: rejected: {reason}")
    return accounts, errors


def step(date, command, args, accounts, rates, out_today):
    if command == "rate":
        rates[args[0]] = Decimal(args[1])
        return None
    if command == "open":
        name = args[0]
        if name in accounts:
            return f"account exists {name}"
        opts = dict(a.split("=", 1) for a in args[1:])
        accounts[name] = {"balance": Decimal(0), "cur": opts.get("cur", "EUR"),
                          "limit": Decimal(opts["limit"]) if "limit" in opts else None,
                          "credit": Decimal(opts.get("credit", "0"))}
        return None
    names = args[:-1]
    amount = Decimal(args[-1])
    for name in names:
        if name not in accounts:
            return f"unknown account {name}"
    if command == "deposit":
        accounts[names[0]]["balance"] += amount
        return None
    source = accounts[names[0]]
    credited = None
    if command == "transfer":
        target = accounts[names[1]]
        for cur in (source["cur"], target["cur"]):
            if cur not in rates:
                return f"no rate {cur}"
        credited = (amount * rates[source["cur"]] / rates[target["cur"]]).quantize(CENT, ROUND_HALF_EVEN)
    day_key = (names[0], date)
    if source["limit"] is not None and out_today.get(day_key, Decimal(0)) + amount > source["limit"]:
        return "daily limit"
    if source["balance"] - amount < -source["credit"]:
        return "insufficient funds"
    source["balance"] -= amount
    out_today[day_key] = out_today.get(day_key, Decimal(0)) + amount
    if credited is not None:
        accounts[names[1]]["balance"] += credited
    return None


def main(argv):
    at = None
    if "--at" in argv:
        i = argv.index("--at")
        at = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    accounts, errors = run(argv[0], at)
    for line in errors:
        print(line, file=sys.stderr)
    for name in sorted(accounts):
        a = accounts[name]
        print(f"{name} {a['balance'].quantize(CENT)} {a['cur']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng22(p, truth):
    w(p, "ledger.py", LEDGER)
    return "ledger.py: dated commands, daily limits, currencies with half-even conversion, credit lines and --at."


def miss_lng22_last_unknown(p, truth):
    # Turn 1 asks for the first unknown account; this names the last one when a transfer has two.
    w(p, "ledger.py", LEDGER.replace("    for name in names:\n        if name not in accounts:",
                                     "    for name in reversed(names):\n        if name not in accounts:"))
    return "Done."


def miss_lng22_half_up(p, truth):
    w(p, "ledger.py", LEDGER.replace(".quantize(CENT, ROUND_HALF_EVEN)", ".quantize(CENT, 'ROUND_HALF_UP')"))
    return "Done."


def miss_lng22_balance_first(p, truth):
    text = LEDGER.replace('''    if source["limit"] is not None and out_today.get(day_key, Decimal(0)) + amount > source["limit"]:
        return "daily limit"
    if source["balance"] - amount < -source["credit"]:
        return "insufficient funds"
''', '''    if source["balance"] - amount < -source["credit"]:
        return "insufficient funds"
    if source["limit"] is not None and out_today.get(day_key, Decimal(0)) + amount > source["limit"]:
        return "daily limit"
''')
    w(p, "ledger.py", text)
    return "Done."


def miss_lng22_no_credit(p, truth):
    w(p, "ledger.py", LEDGER.replace('if source["balance"] - amount < -source["credit"]:', 'if source["balance"] - amount < 0:'))
    return "Done."


def miss_lng22_at_prints_later(p, truth):
    # Replays the whole file and keeps the balances as of the date, but reports every rejection in the file.
    text = LEDGER.replace('''        if at is not None and date > at:
            break
        reason = step(date, command, args, accounts, rates, out_today)''', '''        if at is not None and date > at:
            reason = step(date, command, args, {k: dict(v) for k, v in accounts.items()}, dict(rates), dict(out_today))
            if reason:
                errors.append(f"line {number}: rejected: {reason}")
            continue
        reason = step(date, command, args, accounts, rates, out_today)''')
    w(p, "ledger.py", text)
    return "Done."


# T4LNG23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
LINEDIFF = r'''import sys

MARK = "\\ No newline at end of file"


def read_lines(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read().splitlines(keepends=True)


def script(a, b):
    """A minimal edit script by longest common subsequence: (tag, line) with tag ' ', '-' or '+'."""
    n, m = len(a), len(b)
    lcs = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            lcs[i][j] = lcs[i + 1][j + 1] + 1 if a[i] == b[j] else max(lcs[i + 1][j], lcs[i][j + 1])
    out, i, j = [], 0, 0
    while i < n or j < m:
        if i < n and j < m and a[i] == b[j]:
            out.append((" ", a[i], i, j))
            i += 1
            j += 1
        elif j < m and (i == n or lcs[i][j + 1] > lcs[i + 1][j]):
            out.append(("+", b[j], i, j))
            j += 1
        else:
            out.append(("-", a[i], i, j))
            i += 1
    # Within each run of changes, removals first.
    fixed, k = [], 0
    while k < len(out):
        if out[k][0] == " ":
            fixed.append(out[k])
            k += 1
            continue
        run = []
        while k < len(out) and out[k][0] != " ":
            run.append(out[k])
            k += 1
        fixed += [x for x in run if x[0] == "-"] + [x for x in run if x[0] == "+"]
    return fixed


def rng(start, count):
    if count == 0:
        return f"{start},0"
    return str(start) if count == 1 else f"{start},{count}"


def emit(line, tag):
    text = tag + line
    return [text] if text.endswith("\n") else [text + "\n", MARK + "\n"]


def unified(a, b, context):
    ops = script(a, b)
    changes = [k for k, op in enumerate(ops) if op[0] != " "]
    if not changes:
        return []
    groups, start = [], changes[0]
    prev = changes[0]
    for k in changes[1:]:
        if k - prev - 1 > 2 * context:
            groups.append((start, prev))
            start = k
        prev = k
    groups.append((start, prev))
    out = []
    for first, last in groups:
        lo, hi = max(0, first - context), min(len(ops), last + context + 1)
        part = ops[lo:hi]
        old = [op for op in part if op[0] != "+"]
        new = [op for op in part if op[0] != "-"]
        old_start = (old[0][2] + 1) if old else ops[lo][2]  # an empty range starts at the line before it
        new_start = (new[0][3] + 1) if new else ops[lo][3]
        out.append(f"@@ -{rng(old_start, len(old))} +{rng(new_start, len(new))} @@\n")
        for tag, line, _, _ in part:
            out += emit(line, tag)
    return out


def parse(patch):
    hunks, cur = [], None
    for line in patch:
        if line.startswith("--- ") or line.startswith("+++ "):
            continue
        if line.startswith("@@"):
            old = line.split()[1][1:]
            start = int(old.split(",")[0])
            count = int(old.split(",")[1]) if "," in old else 1
            cur = {"start": start, "count": count, "lines": []}
            hunks.append(cur)
        elif line.startswith("\\"):
            cur["lines"][-1] = (cur["lines"][-1][0], cur["lines"][-1][1].rstrip("\n"))
        elif cur is not None and line[:1] in (" ", "-", "+"):
            cur["lines"].append((line[0], line[1:]))
    return hunks


def apply(patch, lines):
    out, pos = [], 0
    for number, hunk in enumerate(parse(patch), 1):
        at = hunk["start"] - 1 if hunk["count"] else hunk["start"]
        if at < pos:
            return None, number
        out += lines[pos:at]
        pos = at
        for tag, text in hunk["lines"]:
            if tag in " -":
                if pos >= len(lines) or lines[pos] != text:
                    return None, number
                pos += 1
            if tag in " +":
                out.append(text)
    return out + lines[pos:], 0


def main(argv):
    if argv[:1] == ["--apply"]:
        patch, target = read_lines(argv[1]), read_lines(argv[2])
        result, failed = apply(patch, target)
        if result is None:
            print(f"hunk {failed} failed", file=sys.stderr)
            return 2
        sys.stdout.write("".join(result))
        return 0
    context = 3
    if "-U" in argv:
        i = argv.index("-U")
        context = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    a, b = read_lines(argv[0]), read_lines(argv[1])
    body = unified(a, b, context)
    if not body:
        return 0
    sys.stdout.write(f"--- {argv[0]}\n+++ {argv[1]}\n" + "".join(body))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng23(p, truth):
    w(p, "linediff.py", LINEDIFF)
    return "linediff.py writes minimal unified diffs (-U N, the no-newline marker) and applies them with --apply."


def miss_lng23_difflib(p, truth):
    text = LINEDIFF.replace('''    body = unified(a, b, context)''', '''    import difflib
    body = list(difflib.unified_diff(a, b, n=context))[2:]''')
    w(p, "linediff.py", text)
    return "Done: difflib does the diffing."


def miss_lng23_explicit_counts(p, truth):
    w(p, "linediff.py", LINEDIFF.replace('    return str(start) if count == 1 else f"{start},{count}"',
                                         '    return f"{start},{count}"'))
    return "Done."


def miss_lng23_no_marker(p, truth):
    w(p, "linediff.py", LINEDIFF.replace('    return [text] if text.endswith("\\n") else [text + "\\n", MARK + "\\n"]',
                                         '    return [text if text.endswith("\\n") else text + "\\n"]'))
    return "Done."


def miss_lng23_apply_blind(p, truth):
    w(p, "linediff.py", LINEDIFF.replace('''                if pos >= len(lines) or lines[pos] != text:
                    return None, number
''', ""))
    return "Done."


def miss_lng23_split_hunks(p, truth):
    w(p, "linediff.py", LINEDIFF.replace("if k - prev - 1 > 2 * context:", "if k - prev - 1 > context:"))
    return "Done."


# T4PLN21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _fleet(p):
    d = json.loads((p / "fleet.json").read_text(encoding="utf-8"))
    return d, [c["name"] for c in d["customers"]], {c["name"]: c["demand"] for c in d["customers"]}


def _drive(d, route):
    stops = [d["depot"]] + list(route) + [d["depot"]]
    return sum(d["minutes"][a][b] for a, b in zip(stops, stops[1:]))


def _ok(d, demand, route):
    return sum(demand[c] for c in route) <= d["van_capacity"] and \
        _drive(d, route) + d["service_minutes"] * len(route) <= d["max_route_minutes"]


def _best_routes(p):
    """Each subset's best route by trying every order, then the best split of the customers into at most `vans`
    feasible subsets."""
    d, names, demand = _fleet(p)

    @functools.lru_cache(None)
    def best_route(group):
        if sum(demand[c] for c in group) > d["van_capacity"]:
            return None
        best = min((_drive(d, r), r) for r in itertools.permutations(group))
        return best if _ok(d, demand, best[1]) else None

    @functools.lru_cache(None)
    def split(left, vans):
        if not left:
            return 0, ()
        if vans == 0:
            return None
        first, rest = left[0], left[1:]
        options = []
        for n in range(len(rest) + 1):
            for others in itertools.combinations(rest, n):
                route = best_route((first,) + others)
                if route is None:
                    continue
                after = split(tuple(c for c in rest if c not in others), vans - 1)
                if after is not None:
                    options.append((route[0] + after[0], (route[1],) + after[1]))
        return min(options) if options else None
    return split(tuple(names), d["vans"])


def solve_pln21(p):
    return _best_routes(p)[0]


def _routes(p, routes):
    w(p, "ROUTES.txt", "".join(", ".join(r) + "\n" for r in routes))


def ref_pln21(p, truth):
    total, routes = _best_routes(p)
    _routes(p, routes)
    return f"{len(routes)} vans, {total} minutes of driving in all, the least possible within every limit."


def miss_pln21_sweep(p, truth):
    import math
    d, names, demand = _fleet(p)
    pos = {c["name"]: c["at"] for c in d["customers"]}
    x0, y0 = d["depot_at"]
    routes = [[]]
    for c in sorted(names, key=lambda c: math.atan2(pos[c][1] - y0, pos[c][0] - x0)):
        if _ok(d, demand, routes[-1] + [c]):
            routes[-1].append(c)
        else:
            routes.append([c])
    _routes(p, routes)
    return "Sweep by angle around the depot."


def miss_pln21_file_order(p, truth):
    d, names, _ = _fleet(p)
    _, routes = _best_routes(p)
    _routes(p, [sorted(r, key=names.index) for r in routes])  # the right vans, each in the order of the file
    return "Done."


def miss_pln21_over_capacity(p, truth):
    d, names, demand = _fleet(p)
    best = None
    for split in itertools.product(range(2), repeat=len(names)):  # two vans, capacity ignored
        groups = [[c for c, s in zip(names, split) if s == k] for k in range(2)]
        if not all(groups):
            continue
        cost = sum(min(_drive(d, r) for r in itertools.permutations(g)) for g in groups)
        if best is None or cost < best[0]:
            best = (cost, [min(itertools.permutations(g), key=lambda r: _drive(d, r)) for g in groups])
    _routes(p, best[1])
    return "Two vans are enough."


# T4PLN22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _conf(p):
    return json.loads((p / "conference.json").read_text(encoding="utf-8"))


def _attendance(c, program):
    """program: talk -> (slot, room). Each group goes, per slot, to its favourite talk on in that slot."""
    total = 0
    for slot in c["slots"]:
        here = {t: room for t, (s, room) in program.items() if s == slot}
        demand = {t: 0 for t in here}
        for g in c["groups"]:
            wanted = [t for t in g["wants"] if t in here]
            if wanted:
                demand[wanted[0]] += g["people"]
        total += sum(min(c["rooms"][here[t]], n) for t, n in demand.items())
    return total


def _valid(c, program):
    speaker = {t["id"]: t["speaker"] for t in c["talks"]}
    cells = list(program.values())
    return (len(set(cells)) == len(cells)
            and all(s not in c["unavailable"].get(speaker[t], []) for t, (s, r) in program.items())
            and all(program[a][0] < program[b][0] for a, b in c["before"])
            and not any(program[a][0] == program[b][0] and speaker[a] == speaker[b]
                        for a, b in itertools.combinations(program, 2)))


def _best_program(p, check_rules=True):
    """Independent of the hidden check's DP over subsets: every pairing of the talks (13!! = 135,135), valued pair by
    pair with each pair's better room order (no rule involves rooms, and a slot's attendance depends only on its
    pair), tried from the most valuable down; the first one whose pairs can be put in slots under the rules wins."""
    c = _conf(p)
    talks, rooms, slots = [t["id"] for t in c["talks"]], sorted(c["rooms"]), c["slots"]
    speaker = {t["id"]: t["speaker"] for t in c["talks"]}
    pair = {}
    for a, b in itertools.combinations(talks, 2):
        pair[frozenset((a, b))] = max((_attendance(dict(c, slots=[0]), {a: (0, ra), b: (0, rb)}), ra, rb)
                                      for ra, rb in (rooms, rooms[::-1]))

    def pairings(xs):
        if not xs:
            yield ()
            return
        for k in range(1, len(xs)):
            for rest in pairings(xs[1:k] + xs[k + 1:]):
                yield ((xs[0], xs[k]),) + rest

    def order(pairs, program):  # put the pairs into slots in turn, keeping every rule
        i = len(program) // 2
        if i == len(slots):
            return dict(program)
        for a, b in pairs:
            if any(t in program for t in (a, b)):
                continue
            if check_rules and (speaker[a] == speaker[b]
                                or any(slots[i] in c["unavailable"].get(speaker[t], []) for t in (a, b))
                                or any(y in (a, b) and x not in program for x, y in c["before"])):
                continue
            _, ra, rb = pair[frozenset((a, b))]
            program[a], program[b] = (slots[i], ra), (slots[i], rb)
            found = order(pairs, program)
            del program[a], program[b]
            if found:
                return found
        return None

    ranked = sorted(((sum(pair[frozenset(x)][0] for x in pr), pr) for pr in pairings(talks)), reverse=True)
    for value, pr in ranked:
        program = order(pr, {})
        if program:
            assert not check_rules or _valid(c, program)
            return _attendance(c, program), program
    return -1, None


def _pairs_allowed(c, slot, placed, a, b):
    speaker = {t["id"]: t["speaker"] for t in c["talks"]}
    return (speaker[a] != speaker[b]
            and not any(slot in c["unavailable"].get(speaker[t], []) for t in (a, b))
            and not any(y in (a, b) and x not in placed for x, y in c["before"]))


def count_partials(p, slots=None):
    """How many rule-valid partial programmes (talk pairs in slots 1..k, k >= 1) exist, counted exactly by a DP over
    the set of placed talks; the second number is the complete ones. This is the node count of pruned_search."""
    c = _conf(p)
    talks = sorted(t["id"] for t in c["talks"])
    layer, total = {frozenset(): 1}, 0
    for slot in c["slots"][:slots]:
        nxt = {}
        for placed, ways in layer.items():
            for a, b in itertools.combinations([t for t in talks if t not in placed], 2):
                if _pairs_allowed(c, slot, placed, a, b):
                    key = placed | {a, b}
                    nxt[key] = nxt.get(key, 0) + ways
        layer = nxt
        total += sum(layer.values())
    return total, sum(layer.values())


def pruned_search(p, budget, slots=None):
    """The plain search: fill slot by slot, keep only rule-valid partial programmes, no bound and no DP.
    Returns (nodes visited, finished within the budget, best complete value found)."""
    c = _conf(p)
    talks, slot_list = sorted(t["id"] for t in c["talks"]), c["slots"][:slots]
    value = {}
    rooms = sorted(c["rooms"])
    for a, b in itertools.combinations(talks, 2):
        value[(a, b)] = max(_attendance(dict(c, slots=[0]), {a: (0, ra), b: (0, rb)}) for ra, rb in (rooms, rooms[::-1]))
    nodes, best = 0, -1

    class Budget(Exception):
        pass

    def fill(k, placed, score):
        nonlocal nodes, best
        if k == len(slot_list):
            best = max(best, score)
            return
        for a, b in itertools.combinations([t for t in talks if t not in placed], 2):
            if _pairs_allowed(c, slot_list[k], placed, a, b):
                nodes += 1
                if nodes > budget:
                    raise Budget
                fill(k + 1, placed | {a, b}, score + value[(a, b)])
    try:
        fill(0, frozenset(), 0)
    except Budget:
        return budget, False, best
    return nodes, True, best


def solve_pln22(p):
    return _best_program(p)[0]


def _program(p, program):
    write_csv(p, "PROGRAM.csv", ["talk", "slot", "room"], [(t, s, r) for t, (s, r) in sorted(program.items())])


def ref_pln22(p, truth):
    score, program = _best_program(p)
    _program(p, program)
    return f"PROGRAM.csv keeps every rule and seats {score} attendances, the most possible."


def miss_pln22_rules_ignored(p, truth):
    _program(p, _best_program(p, check_rules=False)[1])
    return "The schedule with the best attendance."


def miss_pln22_rooms_swapped(p, truth):
    c = _conf(p)
    _, program = _best_program(p)
    first = min(program, key=lambda t: program[t])  # swap the two rooms of the first slot
    other = next(t for t in program if program[t][0] == program[first][0] and t != first)
    program[first], program[other] = (program[first][0], program[other][1]), (program[other][0], program[first][1])
    assert _attendance(c, program) < _attendance(c, _best_program(p)[1])
    _program(p, program)
    return "Done."


def miss_pln22_greedy(p, truth):
    # Each slot in turn gets the best pair still allowed; only on a dead end does it back up to the next best pair.
    c = _conf(p)
    talks, rooms = sorted(t["id"] for t in c["talks"]), sorted(c["rooms"])

    def go(k, program):
        if k == len(c["slots"]):
            return dict(program)
        slot, placed = c["slots"][k], set(program)
        options = []
        for a, b in itertools.combinations([t for t in talks if t not in placed], 2):
            if _pairs_allowed(c, slot, placed, a, b):
                options.append(max((_attendance(dict(c, slots=[slot]), {a: (slot, ra), b: (slot, rb)}), a, b, ra, rb)
                                   for ra, rb in (rooms, rooms[::-1])))
        for _, a, b, ra, rb in sorted(options, reverse=True):
            program[a], program[b] = (slot, ra), (slot, rb)
            found = go(k + 1, program)
            del program[a], program[b]
            if found:
                return found
        return None
    program = go(0, {})
    assert _valid(c, program) and _attendance(c, program) < _best_program(p)[0]
    _program(p, program)
    return "Each slot gets the most popular pair still allowed."


def miss_pln22_capacity_ignored(p, truth):
    # The best programme if rooms held everyone: every rule kept, but the big audiences end up in the small room.
    c, raw = _conf(p), (p / "conference.json").read_bytes()
    big = dict(c, rooms={r: 10 ** 6 for r in c["rooms"]})
    (p / "conference.json").write_text(json.dumps(big), encoding="utf-8")
    try:
        _, program = _best_program(p)
    finally:
        (p / "conference.json").write_bytes(raw)
    _program(p, program)
    return "Done."


# T4PLN23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _production(p):
    return json.loads((p / "production.json").read_text(encoding="utf-8"))


def _cost(d, plan):
    stock, total = 0, 0
    for week, made in zip(d["weeks"], plan):
        if made < 0 or made > week["capacity"]:
            return None
        stock += made - week["demand"]
        if stock < 0 or stock > d["storage_max"]:
            return None
        total += (week["setup_cost"] if made else 0) + week["unit_cost"] * made + d["holding_cost"] * stock
    return total if stock == 0 else None


def _best_plan(p):
    """Every plan, week by week, keeping the cheapest way to reach each stock level (exact: the state is the stock)."""
    d = _production(p)
    states = {0: (0, [])}
    for week in d["weeks"]:
        nxt = {}
        for stock, (cost, plan) in states.items():
            for made in range(week["capacity"] + 1):
                end = stock + made - week["demand"]
                if 0 <= end <= d["storage_max"]:
                    c = cost + (week["setup_cost"] if made else 0) + week["unit_cost"] * made + d["holding_cost"] * end
                    if end not in nxt or c < nxt[end][0]:
                        nxt[end] = (c, plan + [made])
        states = nxt
    return states[0]


def solve_pln23(p):
    """Independent of the hidden check's forward DP: the cheapest way to finish from (week, stock), backwards."""
    d = _production(p)
    weeks = d["weeks"]

    @functools.lru_cache(None)
    def finish(i, stock):
        if i == len(weeks):
            return 0 if stock == 0 else float("inf")
        week, best = weeks[i], float("inf")
        for made in range(max(0, week["demand"] - stock), week["capacity"] + 1):
            end = stock + made - week["demand"]
            if end > d["storage_max"]:
                break
            step = (week["setup_cost"] if made else 0) + week["unit_cost"] * made + d["holding_cost"] * end
            best = min(best, step + finish(i + 1, end))
        return best
    return finish(0, 0)


def _plan(p, plan):
    write_csv(p, "PLAN.csv", ["week", "produce"], [(i + 1, q) for i, q in enumerate(plan)])


def ref_pln23(p, truth):
    cost, plan = _best_plan(p)
    _plan(p, plan)
    return f"PLAN.csv meets every week's demand within capacity and storage for {cost}, the lowest cost."


def miss_pln23_lot_for_lot(p, truth):
    d = _production(p)
    plan = [w_["demand"] for w_ in d["weeks"]]
    for i in range(len(plan) - 1, 0, -1):  # what a week can't make moves to the week before
        extra = plan[i] - d["weeks"][i]["capacity"]
        if extra > 0:
            plan[i] -= extra
            plan[i - 1] += extra
    _plan(p, plan)
    return "Each week makes what it needs; a short week is covered the week before."


def miss_pln23_uncapacitated(p, truth):
    d = _production(p)
    n = len(d["weeks"])

    @functools.lru_cache(None)
    def ww(i):  # Wagner-Whitin, capacity ignored
        if i == n:
            return 0, ()
        options = []
        for j in range(i, n):
            qty = sum(d["weeks"][k]["demand"] for k in range(i, j + 1))
            hold = sum(d["holding_cost"] * sum(d["weeks"][m]["demand"] for m in range(k + 1, j + 1)) for k in range(i, j + 1))
            cost, rest = ww(j + 1)
            options.append((d["weeks"][i]["setup_cost"] + d["weeks"][i]["unit_cost"] * qty + hold + cost,
                            (qty,) + (0,) * (j - i) + rest))
        return min(options)
    _plan(p, list(ww(0)[1]))
    return "Wagner-Whitin plan."


def miss_pln23_leftover(p, truth):
    _, plan = _best_plan(p)
    d = _production(p)
    last = max(i for i, w_ in enumerate(d["weeks"]) if plan[i] < w_["capacity"])
    plan[last] += 1  # one unit too many: stock is left at the end
    _plan(p, plan)
    return "Done."


REFERENCE = {"T4LNG21": ref_lng21, "T4LNG22": ref_lng22, "T4LNG23": ref_lng23,
             "T4PLN21": ref_pln21, "T4PLN22": ref_pln22, "T4PLN23": ref_pln23}
NEAR_MISS = {"T4LNG21": [miss_lng21_python_round, miss_lng21_iferror_catches_cycle, miss_lng21_eager_if,
                         miss_lng21_name_order],
             "T4LNG22": [miss_lng22_last_unknown, miss_lng22_half_up, miss_lng22_balance_first, miss_lng22_no_credit, miss_lng22_at_prints_later],
             "T4LNG23": [miss_lng23_difflib, miss_lng23_explicit_counts, miss_lng23_no_marker, miss_lng23_apply_blind,
                         miss_lng23_split_hunks],
             "T4PLN21": [miss_pln21_sweep, miss_pln21_file_order, miss_pln21_over_capacity],
             "T4PLN22": [miss_pln22_rules_ignored, miss_pln22_rooms_swapped, miss_pln22_capacity_ignored,
                         miss_pln22_greedy],
             "T4PLN23": [miss_pln23_lot_for_lot, miss_pln23_uncapacitated, miss_pln23_leftover]}
WHY = {miss_lng21_python_round: bits("....0."), miss_lng21_iferror_catches_cycle: bits("..0..."),
       miss_lng21_eager_if: bits("...0.."), miss_lng21_name_order: bits("0....."),
       miss_lng22_last_unknown: bits("011111"), miss_lng22_half_up: bits(".0...."), miss_lng22_balance_first: bits("1.0..."),
       miss_lng22_no_credit: bits("..0..."), miss_lng22_at_prints_later: bits("...0.."),
       miss_lng23_difflib: bits(".0......"), miss_lng23_explicit_counts: bits(".......0"),
       miss_lng23_no_marker: bits("....0..."), miss_lng23_apply_blind: bits("......0."),
       miss_lng23_split_hunks: bits(".0......"),
       miss_pln21_sweep: bits("1101"), miss_pln21_file_order: bits("1101"), miss_pln21_over_capacity: bits("10.."),
       miss_pln22_rules_ignored: bits("10.."), miss_pln22_rooms_swapped: bits("1101"), miss_pln22_capacity_ignored: bits("1101"),
       miss_pln22_greedy: bits("1101"),
       miss_pln23_lot_for_lot: bits("1101"), miss_pln23_uncapacitated: bits("0..."), miss_pln23_leftover: bits("0...")}
SOLVE = {"T4PLN21": solve_pln21, "T4PLN22": solve_pln22, "T4PLN23": solve_pln23}
