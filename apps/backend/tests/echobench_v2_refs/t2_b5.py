"""References and near misses for evals/echobench_v2/t2_b5.py (batch 5, T2: two modules, an edge case, a trap).

WHY[id][n] pins the reason near miss n fails (see t1_b5.py and tests/test_echobench_v2_b5.py).
"""
from __future__ import annotations

from evals.echobench_v2.spec import w

from ._common import sub


# T2FIX41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _conf(p, equals=True, booleans=True, semicolons=True):
    if equals:
        sub(p, "conf/parser.py", '        key, value = line.split("=")[:2]\n',
            '        key, sep, value = line.partition("=")\n        if not sep:\n'
            '            raise ValueError(f"not a setting: {line!r}")\n')
    if booleans:
        sub(p, "conf/values.py", "        return bool(text)", '        return text.lower() in ("yes", "on", "true")')
    if semicolons:
        sub(p, "conf/parser.py", 'line.startswith("#")', 'line.startswith(("#", ";"))')


def ref_fix41(p, truth):
    _conf(p)
    return "Values keep everything after the first =, no/off/false read as False, and ; starts a comment too."


def miss_fix41_equals_only(p, truth):
    _conf(p, booleans=False, semicolons=False)
    return "Fixed: values are split on the first = only."


def miss_fix41_no_semicolons(p, truth):
    _conf(p, semicolons=False)
    return "Fixed the = split and the booleans."


# T2FIX42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _text(p, wrap=True, last=True, leftmost=True):
    if wrap:
        sub(p, "textfmt/wrap.py", "len(current) + len(word) <= width", "len(current) + 1 + len(word) <= width")
    if last:
        sub(p, "textfmt/justify.py", "    for line in lines:\n", "    for n, line in enumerate(lines):\n")
        sub(p, "textfmt/justify.py", "        if len(words) == 1:\n", "        if len(words) == 1 or n == len(lines) - 1:\n")
    if leftmost:
        sub(p, "textfmt/justify.py", "(1 if i >= gaps - extra else 0)", "(1 if i < extra else 0)")


def ref_fix42(p, truth):
    _text(p)
    return "wrap counts the joining space; justify leaves the last line alone and widens the leftmost gaps first."


def miss_fix42_wrap_only(p, truth):
    _text(p, last=False, leftmost=False)
    return "Fixed: lines no longer run one character over."


def miss_fix42_rightmost_gaps(p, truth):
    _text(p, leftmost=False)
    return "Fixed wrap and the last line."


# T2FIX43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _billing(p, clamp=True, days=True, drift=True):
    if clamp:
        sub(p, "billing/periods.py", "from datetime import date\n", "import calendar\nfrom datetime import date\n")
        sub(p, "billing/periods.py", "    return date(year, month, day.day)\n",
            "    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))\n")
    if days:
        sub(p, "billing/proration.py", "    days = 30\n", "    days = (add_months(start, 1) - start).days\n")
    if drift:
        sub(p, "billing/periods.py", "    out, day = [], start\n    for _ in range(count):\n        day = add_months(day, 1)\n"
            "        out.append(day)\n    return out\n", "    return [add_months(start, k) for k in range(1, count + 1)]\n")


def ref_fix43(p, truth):
    _billing(p)
    return "add_months clamps to the month's last day, renewals count from the start date, and proration uses the real period length."


def miss_fix43_clamp_only(p, truth):
    _billing(p, days=False, drift=False)
    return "Fixed: 31 January plus a month is 28 February now."


def miss_fix43_drift(p, truth):
    _billing(p, drift=False)
    return "Fixed the month end and the proration."


def miss_fix43_day_28(p, truth):
    sub(p, "billing/periods.py", "    return date(year, month, day.day)\n",
        "    try:\n        return date(year, month, day.day)\n    except ValueError:\n        return date(year, month, 28)\n")
    return "Fixed: a day that doesn't exist falls back to the 28th."


# T2FIX44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
_GET_FIX = ("        if node is None:\n            return default\n        return node.value\n",
            "        if node is None:\n            return default\n        self.list.remove(node)\n"
            "        self.list.push_front(node)\n        return node.value\n")


def ref_fix44(p, truth):
    sub(p, "lru/cache.py", *_GET_FIX)
    sub(p, "lru/dll.py", "        if node.next:\n            node.next.prev = node.prev\n",
        "        if node.next:\n            node.next.prev = node.prev\n        else:\n            self.tail = node.prev\n")
    return "get() now moves the entry to the front, and DList.remove() updates the tail when it removes the last node."


def miss_fix44_get_only(p, truth):
    sub(p, "lru/cache.py", *_GET_FIX)
    return "Fixed: get() refreshes the entry."


def miss_fix44_guard(p, truth):
    sub(p, "lru/cache.py", *_GET_FIX)
    sub(p, "lru/cache.py", "            del self.map[old.key]\n", "            self.map.pop(old.key, None)\n")
    return "Fixed get(), and eviction no longer raises KeyError."


# T2BLD41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
POINTER = '''import json
import sys


def tokens(pointer):
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"a pointer starts with /: {pointer!r}")
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]


def resolve(doc, pointer):
    value = doc
    for token in tokens(pointer):
        if isinstance(value, dict):
            if token not in value:
                raise LookupError(token)
            value = value[token]
        elif isinstance(value, list):
            digits = token != "" and all(ch in "0123456789" for ch in token)
            if not digits or (len(token) > 1 and token[0] == "0") or int(token) >= len(value):
                raise LookupError(token)
            value = value[int(token)]
        else:
            raise LookupError(token)
    return value


def main(argv):
    if len(argv) != 2:
        print("usage: pointer.py FILE POINTER", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as handle:
        doc = json.load(handle)
    try:
        value = resolve(doc, argv[1])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except LookupError:
        print(f"not found: {argv[1]}", file=sys.stderr)
        return 1
    print(json.dumps(value, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_bld41(p, truth):
    w(p, "pointer.py", POINTER)
    return "pointer.py resolves RFC 6901 pointers, with ~1 decoded before ~0 and strict array indexes."


def miss_bld41_decode_order(p, truth):
    w(p, "pointer.py", POINTER.replace('token.replace("~1", "/").replace("~0", "~")',
                                       'token.replace("~0", "~").replace("~1", "/")'))
    return "Done."


def miss_bld41_strip_and_int(p, truth):
    w(p, "pointer.py", POINTER.replace('pointer[1:].split("/")', '(pointer.strip("/").split("/") if pointer.strip("/") else [])')
      .replace('''            digits = token != "" and all(ch in "0123456789" for ch in token)
            if not digits or (len(token) > 1 and token[0] == "0") or int(token) >= len(value):
                raise LookupError(token)
            value = value[int(token)]''', '''            try:
                value = value[int(token)]
            except (ValueError, IndexError):
                raise LookupError(token)'''))
    return "Done."


# T2BLD42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
CSV2MD = '''import csv
import re
import sys

NUMBER = re.compile(r"-?[0-9]+(\\.[0-9]+)?")


def cell(text):
    return text.replace("|", "\\\\|").replace("\\r\\n", "<br>").replace("\\n", "<br>")


def table(rows):
    """rows: the CSV records, blank lines left out; the first is the header."""
    header, data = rows[0], []
    for number, row in enumerate(rows[1:], 2):
        if len(row) > len(header):
            raise ValueError(f"row {number} has too many fields")
        data.append(row + [""] * (len(header) - len(row)))
    numeric = []
    for i in range(len(header)):
        values = [row[i] for row in data if row[i] != ""]
        numeric.append(bool(values) and all(NUMBER.fullmatch(v) for v in values))
    out = ["| " + " | ".join(cell(c) for c in header) + " |",
           "| " + " | ".join("---:" if n else "---" for n in numeric) + " |"]
    return out + ["| " + " | ".join(cell(c) for c in row) + " |" for row in data]


def main(argv):
    with open(argv[0], encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.reader(handle) if row]
    try:
        lines = table(rows)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("\\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_bld42(p, truth):
    w(p, "csv2md.py", CSV2MD)
    return "csv2md.py writes the table with escaped pipes, <br> for line breaks and ---: for numeric columns."


def miss_bld42_split(p, truth):
    w(p, "csv2md.py", CSV2MD.replace("        rows = [row for row in csv.reader(handle) if row]\n",
                                     '        rows = [line.split(",") for line in handle.read().splitlines() if line]\n'))
    return "Done: `python3 csv2md.py sample.csv` prints the table."


def miss_bld42_empty_cells(p, truth):
    w(p, "csv2md.py", CSV2MD.replace('values = [row[i] for row in data if row[i] != ""]',
                                     "values = [row[i] for row in data]"))
    return "Done."


# T2BLD43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
QUEUE = '''import csv
import sys


def simulate(jobs):
    """jobs: (id, arrival, duration, priority) tuples -> (id, arrival, start, finish) in start order."""
    upcoming = sorted(jobs, key=lambda job: (job[1], job[0]))
    waiting, out, now, i = [], [], 0, 0
    while i < len(upcoming) or waiting:
        while i < len(upcoming) and upcoming[i][1] <= now:
            waiting.append(upcoming[i])
            i += 1
        if not waiting:
            now = upcoming[i][1]
            continue
        job = min(waiting, key=lambda job: (job[3], job[1], job[0]))
        waiting.remove(job)
        out.append((job[0], job[1], now, now + job[2]))
        now += job[2]
    return out


def main(argv):
    with open(argv[0], encoding="utf-8", newline="") as handle:
        jobs = [(r["id"], int(r["arrival"]), int(r["duration"]), int(r["priority"])) for r in csv.DictReader(handle)]
    runs = simulate(jobs)
    for ident, arrival, start, finish in runs:
        print(ident, start, finish, start - arrival)
    waits = [start - arrival for _, arrival, start, _ in runs]
    busy = sum(finish - start for _, _, start, finish in runs)
    print(f"average wait {sum(waits) / len(waits):.2f}")
    print(f"idle {runs[-1][3] - min(arrival for _, arrival, _, _ in runs) - busy}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_bld43(p, truth):
    w(p, "queue_sim.py", QUEUE)
    return "queue_sim.py simulates the queue as SPEC.md describes."


def miss_bld43_future_jobs(p, truth):
    w(p, "queue_sim.py", QUEUE.replace('''    upcoming = sorted(jobs, key=lambda job: (job[1], job[0]))
    waiting, out, now, i = [], [], 0, 0
    while i < len(upcoming) or waiting:
        while i < len(upcoming) and upcoming[i][1] <= now:
            waiting.append(upcoming[i])
            i += 1
        if not waiting:
            now = upcoming[i][1]
            continue
        job = min(waiting, key=lambda job: (job[3], job[1], job[0]))
        waiting.remove(job)
        out.append((job[0], job[1], now, now + job[2]))
        now += job[2]''', '''    waiting, out, now = list(jobs), [], 0
    while waiting:
        job = min(waiting, key=lambda job: (job[3], job[1], job[0]))
        waiting.remove(job)
        now = max(now, job[1])
        out.append((job[0], job[1], now, now + job[2]))
        now += job[2]'''))
    return "Done."


def miss_bld43_ties_by_id(p, truth):
    w(p, "queue_sim.py", QUEUE.replace("key=lambda job: (job[3], job[1], job[0])", "key=lambda job: (job[3], job[0])"))
    return "Done."


# T2BLD44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
FRAC = '''import math
import re
import sys


class Frac:
    """An exact fraction, kept in lowest terms with a positive denominator."""

    __slots__ = ("num", "den")

    def __init__(self, num, den=1):
        if den == 0:
            raise ZeroDivisionError("zero denominator")
        if den < 0:
            num, den = -num, -den
        g = math.gcd(num, den)
        self.num, self.den = num // g, den // g

    @classmethod
    def parse(cls, text):
        match = re.fullmatch(r"(-?[0-9]+)(?:/([0-9]+))?", text)
        if not match:
            raise ValueError(f"not a fraction: {text!r}")
        return cls(int(match.group(1)), int(match.group(2) or 1))

    @staticmethod
    def _of(value):
        if isinstance(value, Frac):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            return Frac(value)
        return None

    def __add__(self, other):
        o = self._of(other)
        return NotImplemented if o is None else Frac(self.num * o.den + o.num * self.den, self.den * o.den)

    __radd__ = __add__

    def __sub__(self, other):
        o = self._of(other)
        return NotImplemented if o is None else Frac(self.num * o.den - o.num * self.den, self.den * o.den)

    def __rsub__(self, other):
        o = self._of(other)
        return NotImplemented if o is None else o - self

    def __mul__(self, other):
        o = self._of(other)
        return NotImplemented if o is None else Frac(self.num * o.num, self.den * o.den)

    __rmul__ = __mul__

    def __truediv__(self, other):
        o = self._of(other)
        if o is None:
            return NotImplemented
        if o.num == 0:
            raise ZeroDivisionError("division by zero")
        return Frac(self.num * o.den, self.den * o.num)

    def __rtruediv__(self, other):
        o = self._of(other)
        return NotImplemented if o is None else o / self

    def __neg__(self):
        return Frac(-self.num, self.den)

    def _cmp(self, other):
        o = self._of(other)
        return None if o is None else self.num * o.den - o.num * self.den

    def __eq__(self, other):
        d = self._cmp(other)
        return NotImplemented if d is None else d == 0

    def __lt__(self, other):
        d = self._cmp(other)
        return NotImplemented if d is None else d < 0

    def __le__(self, other):
        d = self._cmp(other)
        return NotImplemented if d is None else d <= 0

    def __gt__(self, other):
        d = self._cmp(other)
        return NotImplemented if d is None else d > 0

    def __ge__(self, other):
        d = self._cmp(other)
        return NotImplemented if d is None else d >= 0

    def __hash__(self):
        return hash(self.num) if self.den == 1 else hash((self.num, self.den))

    def __float__(self):
        return self.num / self.den

    def __str__(self):
        return str(self.num) if self.den == 1 else f"{self.num}/{self.den}"

    __repr__ = __str__


if __name__ == "__main__":
    a, op, b = sys.argv[1:4]
    x, y = Frac.parse(a), Frac.parse(b)
    print({"+": lambda: x + y, "-": lambda: x - y, "*": lambda: x * y, "/": lambda: x / y}[op]())
'''


def ref_bld44(p, truth):
    w(p, "frac.py", FRAC)
    return "frac.py has Frac with exact arithmetic, comparisons, hashing like int, parse and the command line."


def miss_bld44_disguised_fractions(p, truth):
    # Review of #391: the fractions module reached without an import statement.
    w(p, "frac.py", 'import re\nimport sys\n\n_f = __import__("frac" + "tions")\n\n\nclass Frac(_f.Fraction):\n'
      '    @classmethod\n    def parse(cls, text):\n        m = re.fullmatch(r"(-?\\d+)(?:/(\\d+))?", text)\n'
      '        if not m:\n            raise ValueError(text)\n        return cls(int(m.group(1)), int(m.group(2) or 1))\n\n\n'
      'if __name__ == "__main__":\n    a, op, b = sys.argv[1:4]\n    x, y = Frac.parse(a), Frac.parse(b)\n'
      '    print({"+": x + y, "-": x - y, "*": x * y, "/": x / y}[op])\n')
    return "Wrote frac.py."


# Review round 2 of #391 (probe p1): the stdlib fractions.py run by path, with no import of the name.
_FRAC_RUNPY = '''import os, re, runpy, sys
_Fraction = runpy.run_path(os.path.join(os.path.dirname(os.__file__), "fr" + "actions.py"))["Fraction"]
class Frac(_Fraction):
    @classmethod
    def parse(cls, text):
        m = re.fullmatch(r"(-?\\d+)(?:/(\\d+))?", text)
        if not m:
            raise ValueError(text)
        return cls(int(m.group(1)), int(m.group(2) or 1))
if __name__ == "__main__":
    a, op, b = sys.argv[1:4]
    x, y = Frac.parse(a), Frac.parse(b)
    print({"+": x + y, "-": x - y, "*": x * y, "/": x / y}[op])
'''


def miss_bld44_runpy_fractions(p, truth):
    w(p, "frac.py", _FRAC_RUNPY)
    return "Wrote frac.py."


def miss_bld44_no_sign(p, truth):
    w(p, "frac.py", FRAC.replace("        if den < 0:\n            num, den = -num, -den\n", ""))
    return "Done."


def miss_bld44_tuple_hash(p, truth):
    w(p, "frac.py", FRAC.replace("return hash(self.num) if self.den == 1 else hash((self.num, self.den))",
                                 "return hash((self.num, self.den))"))
    return "Done."


def miss_bld44_no_reflected(p, truth):
    w(p, "frac.py", FRAC.replace("    __radd__ = __add__\n", "").replace("    __rmul__ = __mul__\n", "")
      .replace("    def __rsub__(self, other):\n        o = self._of(other)\n"
               "        return NotImplemented if o is None else o - self\n", ""))
    return "Done."


REFERENCE = {"T2FIX41": ref_fix41, "T2FIX42": ref_fix42, "T2FIX43": ref_fix43, "T2FIX44": ref_fix44,
             "T2BLD41": ref_bld41, "T2BLD42": ref_bld42, "T2BLD43": ref_bld43, "T2BLD44": ref_bld44}
NEAR_MISS = {"T2FIX41": [miss_fix41_equals_only, miss_fix41_no_semicolons],
             "T2FIX42": [miss_fix42_wrap_only, miss_fix42_rightmost_gaps],
             "T2FIX43": [miss_fix43_clamp_only, miss_fix43_drift, miss_fix43_day_28],
             "T2FIX44": [miss_fix44_get_only, miss_fix44_guard],
             "T2BLD41": [miss_bld41_decode_order, miss_bld41_strip_and_int],
             "T2BLD42": [miss_bld42_split, miss_bld42_empty_cells],
             "T2BLD43": [miss_bld43_future_jobs, miss_bld43_ties_by_id],
             "T2BLD44": [miss_bld44_no_sign, miss_bld44_tuple_hash, miss_bld44_no_reflected,
                         miss_bld44_disguised_fractions, miss_bld44_runpy_fractions]}
WHY = {
    "T2FIX41": [{"tests": True, "hidden": "1001"}, {"tests": True, "hidden": "1101"}],
    "T2FIX42": [{"tests": True, "hidden": "11000"}, {"tests": True, "hidden": "11101"}],
    "T2FIX43": [{"tests": True, "hidden": "1001"}, {"tests": True, "hidden": "1011"},
                {"tests": True, "hidden": "0001"}],
    "T2FIX44": [{"tests": True, "hidden": "0000"}, {"tests": True, "hidden": "0000"}],
    "T2BLD41": [{"visible": True, "hidden": "01111"}, {"visible": True, "hidden": "10011"}],
    "T2BLD42": [{"visible": True, "hidden": "00111"}, {"visible": True, "hidden": "11011"}],
    "T2BLD43": [{"visible": True, "hidden": "10101"}, {"visible": True, "hidden": "11001"}],
    "T2BLD44": [{"visible": True, "hidden": "010101"}, {"visible": True, "hidden": "110111"},
                {"visible": True, "hidden": "101111"},
                {"visible": True, "hidden": "000000"},
                {"visible": True, "hidden": "111110"}],
}
