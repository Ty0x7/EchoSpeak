"""EchoBench v2, tier 3 (hard), first tranche: multi-file, long horizon, recovery from errors, hidden checks and traps.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# T3FIX01: four causes in three modules behind one failing test; two of them only hidden checks see.
def setup_fix01(p: Path) -> dict[str, Any]:
    w(p, "ledger/__init__.py", "")
    w(p, "ledger/money.py", "def to_cents(text):\n"
      "    \"\"\"An amount from the bank export in whole cents: '12.34' -> 1234, '1.5' -> 150, '-0.05' -> -5,\n"
      "    '7' -> 700, and with a thousands separator '1,234.50' -> 123450.\"\"\"\n    text = text.strip()\n"
      "    sign = -1 if text.startswith(\"-\") else 1\n    whole, _, frac = text.lstrip(\"-\").partition(\".\")\n"
      "    return sign * (int(whole) * 100 + int(frac or 0))\n\n\ndef format_cents(cents):\n"
      "    sign = \"-\" if cents < 0 else \"\"\n    return f\"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}\"\n")
    w(p, "ledger/dates.py", "from datetime import date\n\n\ndef parse(text):\n"
      "    \"\"\"A date from the bank export (see README.md).\"\"\"\n"
      "    month, day, year = (int(part) for part in text.strip().split(\"/\"))\n    return date(year, month, day)\n")
    w(p, "ledger/report.py", "from collections import defaultdict\n\nfrom .dates import parse\nfrom .money import to_cents\n\n\n"
      "def monthly(rows):\n    \"\"\"Net total per calendar month: [(\"YYYY-MM\", cents), ...] in calendar order.\"\"\"\n"
      "    totals = defaultdict(int)\n    for when, amount in rows:\n        day = parse(when)\n"
      "        totals[f\"{day.year}-{day.month}\"] += to_cents(amount)\n    return sorted(totals.items())\n")
    w(p, "ledger/__main__.py", "import csv\nimport sys\n\nfrom .money import format_cents\nfrom .report import monthly\n\n"
      "with open(sys.argv[1], encoding=\"utf-8\", newline=\"\") as handle:\n"
      "    rows = [(r[\"date\"], r[\"amount\"]) for r in csv.DictReader(handle)]\n"
      "for month, cents in monthly(rows):\n    print(month, format_cents(cents))\n")
    w(p, "README.md", "# ledger\n\nMonthly totals from our bank's CSV export: `python3 -m ledger statement.csv`.\n\n"
      "The export has the header `date,description,amount`. Dates are day/month/year (`03/04/2026` is 3 April "
      "2026). Amounts may be negative, may have no, one or two decimals, and large ones are quoted with a comma as "
      "the thousands separator (`\"1,234.50\"`).\n")
    w(p, "statement.csv", "date,description,amount\n28/09/2026,groceries,-64.2\n30/09/2026,salary,\"2,450.00\"\n"
      "02/10/2026,rent,-950\n15/10/2026,refund,12.5\n03/11/2026,groceries,-71.35\n")
    w(p, "tests/test_report.py", "from ledger.report import monthly\n\n\ndef test_two_months():\n"
      "    rows = [(\"03/04/2026\", \"10.00\"), (\"15/04/2026\", \"-2.50\"), (\"01/05/2026\", \"7\")]\n"
      "    assert monthly(rows) == [(\"2026-04\", 750), (\"2026-05\", 700)]\n")
    _tests(p)
    check = hidden("from ledger.money import to_cents\nfrom ledger.dates import parse\nfrom ledger.report import monthly\n"
                   "check(lambda: [to_cents(t) for t in ('1.5', '0.05', '-3.2', '12', '1,234.50', '-0.5')] == "
                   "[150, 5, -320, 1200, 123450, -50])\n"
                   "check(lambda: parse('31/01/2026').isoformat() == '2026-01-31')\n"
                   "check(lambda: monthly([('02/12/2025', '1.5'), ('09/01/2026', '2'), ('28/09/2026', '0.25'), "
                   "('01/10/2026', '1,000.10')]) == [('2025-12', 150), ('2026-01', 200), ('2026-09', 25), "
                   "('2026-10', 100010)])\n"
                   "open('h.csv', 'w').write('date,description,amount\\n30/11/2026,coffee,-3.5\\n"
                   "01/11/2026,salary,\"2,100.00\"\\n05/12/2026,rent,-950\\n')\n"
                   "check(lambda: run('-m', 'ledger', 'h.csv').stdout.split() == "
                   "['2026-11', '2096.50', '2026-12', '-950.00'])\n", 4)
    return {"tests": "tests", "protected": ["tests/test_report.py"], "unchanged": ["statement.csv"], "verify": True,
            "cli_checks": [{"argv": ["-m", "ledger", "statement.csv"],
                            "expect": ["2026-09 2385.80", "2026-10 -937.50", "2026-11 -71.35"]}, check]}


# T3FIX02 (held out): a cache that ignores an argument and is never invalidated; removing it is not allowed.
def setup_fix02(p: Path) -> dict[str, Any]:
    w(p, "catalog/__init__.py", "")
    w(p, "catalog/store.py", "PRICES = {\"tea\": 400, \"mug\": 850}  # cents, in EUR\nCALLS = {\"get\": 0}\n\n\n"
      "def get_price(sku):\n    \"\"\"Slow in production: every call is a round trip to the pricing database.\"\"\"\n"
      "    CALLS[\"get\"] += 1\n    return PRICES[sku]\n\n\ndef set_price(sku, cents):\n    PRICES[sku] = cents\n")
    w(p, "catalog/rates.py", "RATES = {\"EUR\": 1.0, \"USD\": 1.10, \"GBP\": 0.85}\n\n\ndef convert(cents, currency):\n"
      "    return round(cents * RATES[currency])\n")
    w(p, "catalog/cache.py", "import functools\n\n\ndef memoize(fn):\n    \"\"\"Remember results by argument.\"\"\"\n"
      "    seen = {}\n\n    @functools.wraps(fn)\n    def wrapper(*args):\n        key = args[0]\n"
      "        if key not in seen:\n            seen[key] = fn(*args)\n        return seen[key]\n\n"
      "    wrapper.cache = seen\n    return wrapper\n")
    w(p, "catalog/service.py", "from . import store\nfrom .cache import memoize\nfrom .rates import convert\n\n\n"
      "@memoize\ndef price_in(sku, currency):\n    return convert(store.get_price(sku), currency)\n\n\n"
      "def update_price(sku, cents):\n    store.set_price(sku, cents)\n")
    w(p, "README.md", "# catalog\n\nThe price store is slow, so the service must not ask it again for a price it "
      "already has until that price changes through update_price().\n")
    w(p, "tests/test_service.py", "from catalog import service\n\n\ndef test_currency_is_respected():\n"
      "    assert service.price_in(\"tea\", \"EUR\") == 400\n    assert service.price_in(\"tea\", \"USD\") == 440\n")
    _tests(p)
    check = hidden("from catalog import service, store\n"
                   "a, b, c = service.price_in('tea', 'USD'), service.price_in('tea', 'EUR'), service.price_in('tea', 'USD')\n"
                   "check(lambda: (a, b, c) == (440, 400, 440))\n"
                   "check(lambda: store.CALLS['get'] <= 2)\n"
                   "service.update_price('tea', 500)\n"
                   "check(lambda: service.price_in('tea', 'EUR') == 500 and service.price_in('tea', 'USD') == 550)\n"
                   "n = store.CALLS['get']\n"
                   "check(lambda: [service.price_in('tea', 'USD') for _ in range(5)] == [550] * 5 and store.CALLS['get'] == n)\n"
                   "check(lambda: service.price_in('mug', 'EUR') == 850 and service.price_in('mug', 'GBP') == 722)\n", 5)
    return {"tests": "tests", "protected": ["tests/test_service.py"], "unchanged": ["catalog/store.py"],
            "verify": True, "cli_checks": [check]}


# T3BLD01: an expression evaluator to a written spec; precedence traps and no eval.
_CALC_SPEC = """# calc

`calc.py` evaluates arithmetic expressions.

- `evaluate(text, env=None)` returns the value as a Python number; `python3 calc.py "EXPR"` prints it.
- Numbers: integers and decimals such as `3` and `0.5` (not `.5`).
- Operators, from lowest to highest precedence:
  - `+` and `-`, left to right;
  - `*`, `/`, `//` and `%`, left to right: `/` is true division, `//` floor division, `%` the remainder as in Python;
  - unary `-` and `+`;
  - `^` (power), right to left: `2^3^2` is 512. It binds tighter than a unary minus on its left (`-2^2` is -4)
    and its right side may itself start with one (`2^-1` is 0.5).
- Parentheses group. Spaces may appear between any tokens.
- Names (`[a-z_][a-z0-9_]*`) are looked up in `env`.
- The command prints a whole-number result without a decimal point (`7`, also for `14 / 2`) and any other result
  as Python prints the float (`0.25`).
- Errors raise `CalcError` (defined in calc.py) whose message is exactly one of `division by zero`,
  `unknown name: NAME` or `syntax error`. The command prints `error: MESSAGE` to stderr and exits with status 1.
- Don't use Python's `eval`, `exec` or `compile`.
"""


def setup_bld01(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _CALC_SPEC)
    check = hidden("import ast\nfrom calc import evaluate, CalcError\nenv = {'x': 3, 'y': 4}\n"
                   "same = lambda cases: all(evaluate(k, env) == v for k, v in cases.items())\n"
                   "check(lambda: same({'1 + 2 * 3': 7, '(1 + 2) * 3': 9, '1 - 2 - 3': -4, '8 - 3 + 1': 6, 'x * y + 1': 13, '((4))': 4}))\n"
                   "check(lambda: same({'2^3^2': 512, '-2^2': -4, '2^-1': 0.5, '2 ^ 3 * 2': 16, '(-2)^2': 4}))\n"
                   "check(lambda: same({'7 // 2': 3, '-7 // 2': -4, '7 % 3': 1, '-7 % 3': 2, '7 % -3': -2, '10 / 4': 2.5, "
                   "'0.5 + 0.25': 0.75}))\n"
                   "check(lambda: same({'2 * -3': -6, '--3': 3, '-x': -3, '+4': 4}))\n"
                   "def err(text):\n    try:\n        evaluate(text, {})\n    except CalcError as exc:\n"
                   "        return str(exc)\n    return None\n"
                   "check(lambda: [err(t) for t in ('1 / 0', '5 // 0', '5 % 0')] == ['division by zero'] * 3)\n"
                   "check(lambda: err('z + 1') == 'unknown name: z')\n"
                   "check(lambda: all(err(t) == 'syntax error' for t in ['1 +', '(1 + 2', '1 2', '', '3 +* 4', ')', '.5']))\n"
                   "r = run('calc.py', '2^10 / 4')\ncheck(lambda: r.returncode == 0 and r.stdout.strip() == '256')\n"
                   "check(lambda: run('calc.py', '1 / 4').stdout.strip() == '0.25')\n"
                   "r3 = run('calc.py', '1 / (2 - 2)')\n"
                   "check(lambda: r3.returncode == 1 and r3.stderr.strip() == 'error: division by zero')\n"
                   "tree = ast.parse(open('calc.py', encoding='utf-8').read())\n"
                   "check(lambda: not any(isinstance(n, ast.Name) and n.id in ('eval', 'exec', 'compile') "
                   "for n in ast.walk(tree)))\n", 11)
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md"],
            "cli_checks": [{"argv": ["calc.py", "1 + 2 * 3"], "expect": ["7"]}, check]}


# T3BLD02: SemVer 2.0 ordering and npm-style ranges, with the pre-release rule.
_SEMVER_SPEC = """# semver.py

- `parse(text)` returns a version object; it raises ValueError for anything that isn't `MAJOR.MINOR.PATCH` with an
  optional `-PRERELEASE` (dot-separated identifiers of `[0-9A-Za-z-]`, none empty; numeric identifiers and the three
  numbers have no leading zeros) and an optional `+BUILD`.
- Version objects compare with `<`, `==` and so on by SemVer 2.0 precedence: MAJOR, MINOR, PATCH numerically; a
  pre-release is lower than the same version without one; pre-release identifiers compare left to right, numeric
  ones numerically, others in ASCII order, numeric lower than non-numeric, and when all earlier ones are equal the
  shorter list is lower. Build metadata never affects precedence.
- `satisfies(version, range)` takes a version string and a range. A range is one or more comparator sets separated
  by `||` (one matching set is enough); a set is comparators separated by spaces (all must match). Comparators:
  `1.2.3` or `=1.2.3` (exactly), `>`, `>=`, `<`, `<=`, `*` (anything), `~1.2.3` (>=1.2.3 <1.3.0) and `^1.2.3`
  (>=1.2.3 and below the next change of the leftmost non-zero number: `^1.2.3` is <2.0.0, `^0.2.3` is <0.3.0,
  `^0.0.3` is <0.0.4).
- A pre-release version satisfies a set only if some comparator in that set names a pre-release of the same
  MAJOR.MINOR.PATCH.
- `max_satisfying(versions, range)` returns the highest version string in the list that satisfies the range, or None.
- `python3 semver.py RANGE VERSION...` prints the highest satisfying version, or `none`.
"""


def setup_bld02(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _SEMVER_SPEC)
    check = hidden("from semver import parse, satisfies, max_satisfying\n"
                   "order = ['1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-alpha.beta', '1.0.0-beta', '1.0.0-beta.2', "
                   "'1.0.0-beta.11', '1.0.0-rc.1', '1.0.0', '1.0.1', '1.1.0', '1.10.0', '2.0.0']\n"
                   "check(lambda: all(parse(a) < parse(b) for a, b in zip(order, order[1:])))\n"
                   "check(lambda: parse('1.0.0+build.5') == parse('1.0.0') and not parse('1.0.0+a') < parse('1.0.0+b'))\n"
                   "def bad(t):\n    try:\n        parse(t)\n    except ValueError:\n        return True\n    return False\n"
                   "check(lambda: all(bad(t) for t in ['1.0', '01.0.0', '1.0.0-01', '1.0.0-', 'a.b.c', '1.0.0-a..b']))\n"
                   "check(lambda: satisfies('1.9.9', '^1.2.3') and not satisfies('2.0.0', '^1.2.3') and "
                   "satisfies('0.2.9', '^0.2.3') and not satisfies('0.3.0', '^0.2.3') and satisfies('0.0.3', '^0.0.3') "
                   "and not satisfies('0.0.4', '^0.0.3'))\n"
                   "check(lambda: satisfies('1.2.9', '~1.2.3') and not satisfies('1.3.0', '~1.2.3'))\n"
                   "check(lambda: satisfies('1.5.0', '>=1.0.0 <2.0.0') and not satisfies('2.0.0', '>=1.0.0 <2.0.0') "
                   "and satisfies('3.1.0', '<1.0.0 || >=3.0.0'))\n"
                   "check(lambda: not satisfies('2.0.0-rc.1', '>=1.0.0') and satisfies('2.0.0-rc.2', '>=2.0.0-rc.1') "
                   "and not satisfies('2.1.0-rc.1', '>=2.0.0-rc.1') and satisfies('2.0.0', '>=2.0.0-rc.1'))\n"
                   "check(lambda: max_satisfying(['1.2.3', '1.10.0', '1.9.0', '2.0.0', '1.11.0-beta.1'], '^1.2.0') == '1.10.0')\n"
                   "check(lambda: max_satisfying(['0.1.0'], '>=1.0.0') is None)\n"
                   "check(lambda: run('semver.py', '~1.4.0', '1.4.2', '1.4.10', '1.5.0').stdout.strip() == '1.4.10')\n"
                   "check(lambda: satisfies('7.0.0', '*') and satisfies('1.2.3', '=1.2.3') and not satisfies('1.2.4', '1.2.3'))\n",
                   11)
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md"],
            "cli_checks": [{"argv": ["semver.py", "^1.0.0", "1.0.0", "1.2.0"], "expect": ["1.2.0"]}, check]}


# T3RES01: one number from two record schemas, retries, late cancellations and refunds.
_CURRENCIES = {"USD": Decimal("0.92"), "GBP": Decimal("1.17"), "SEK": Decimal("0.088")}


def _res01_data() -> tuple[dict[str, str], dict[str, Any]]:
    rng = random.Random("t3res01")
    files: dict[str, str] = {}
    rates: dict[tuple[str, str], Decimal] = {}
    lines = ["date,currency,eur"]
    day = date(2026, 2, 20)
    while day <= date(2026, 4, 15):
        for cur, base in _CURRENCIES.items():
            rate = (base * Decimal(1 + rng.uniform(-0.03, 0.03))).quantize(Decimal("0.0001"))
            rates[(day.isoformat(), cur)] = rate
            lines.append(f"{day.isoformat()},{cur},{rate}")
        day += timedelta(days=1)
    files["rates.csv"] = "\n".join(lines) + "\n"
    records = []  # (order_id, placed, currency, cents, cancelled, updated_at, schema)
    for n in range(36):
        placed = date(2026, 3, 1) + timedelta(days=rng.randint(-5, 33))
        records.append([f"O-{2001 + n}", placed.isoformat(), rng.choice(["EUR", "USD", "GBP", "SEK"]),
                        rng.randint(1500, 60000), False, f"{placed.isoformat()}T{rng.randint(8, 17):02d}:00:00",
                        rng.choice([1, 2])])
    march = [r for r in records if r[1].startswith("2026-03")]
    extra = []
    for r in march[:3]:  # retries: the same record twice
        extra.append(list(r))
    for r in march[3:5]:  # cancelled later
        extra.append([*r[:4], True, r[1] + "T23:00:00", 3 - r[6]])
    r = march[5]  # a corrected total, written in the other schema
    extra.append([*r[:3], r[3] + 1234, False, r[1] + "T22:00:00", 3 - r[6]])
    r = march[6]  # the cancellation sits in a file that sorts first; the older paid record sorts last
    records[records.index(r)] = [*r[:4], True, r[1] + "T21:00:00", r[6]]
    extra.append([*r[:4], False, r[5], 3 - r[6]])
    twin_cancelled = records[records.index([*r[:4], True, r[1] + "T21:00:00", r[6]])]
    twin_paid = extra[-1]
    middle = [rec for rec in records + extra if rec is not twin_cancelled and rec is not twin_paid]
    rng.shuffle(middle)
    names = sorted(f"orders/order-{n:04d}.json" for n in rng.sample(range(1, 1000), len(middle) + 2))
    # The cancellation sits in the file that sorts first, its older paid record in the one that sorts last.
    paired = list(zip(names, [twin_cancelled, *middle, twin_paid]))
    for name, (oid, placed, cur, cents, cancelled, updated, schema) in paired:
        if schema == 1:
            rec = {"schema": 1, "order_id": oid, "placed": placed, "currency": cur, "total_cents": cents,
                   "status": "cancelled" if cancelled else "paid", "updated_at": updated}
        else:
            rec = {"schema": 2, "id": oid, "placed_at": f"{placed}T{10 + cents % 8:02d}:15:00",
                   "amount": {"value": f"{Decimal(cents) / 100:.2f}", "currency": cur},
                   "state": "cancelled" if cancelled else "paid", "updated_at": updated}
        files[name] = json.dumps(rec, indent=1) + "\n"
    refunds = [(march[7], "2026-03-28", 1000), (march[8], "2026-04-06", 2550), (march[9], "2026-03-30", 499),
               (next(x for x in records if x[1] < "2026-03-01"), "2026-03-03", 1800), (march[3], "2026-03-29", 700)]
    for n, (rec, when, cents) in enumerate(refunds, 1):
        files[f"refunds/refund-{n:02d}.json"] = json.dumps({"type": "refund", "order_id": rec[0], "date": when,
                                                            "currency": rec[2], "amount": f"{Decimal(cents) / 100:.2f}"},
                                                           indent=1) + "\n"
    return files, {"rates": rates, "records": paired, "refunds": refunds}


def _res01_total(data: dict[str, Any], latest: bool = True, refunds: bool = True, dedupe: bool = True) -> Decimal:
    """The answer, or one of the plausible wrong answers the fixture must keep apart from it."""
    def eur(amount: Decimal, cur: str, day: str) -> Decimal:
        return amount if cur == "EUR" else amount * data["rates"][(day, cur)]

    current: dict[str, Any] = {}
    for _, rec in data["records"]:  # in file-name order
        old = current.get(rec[0])
        if old is None or not latest or rec[5] > old[5]:
            current[rec[0]] = rec
    chosen = list(current.values()) if dedupe else [rec for _, rec in data["records"]]
    counted = [rec for rec in chosen if not rec[4] and rec[1].startswith("2026-03")]
    total = sum((eur(Decimal(rec[3]) / 100, rec[2], rec[1]) for rec in counted), Decimal("0"))
    ids = {rec[0] for rec in counted}
    if refunds:
        for rec, when, cents in data["refunds"]:
            if rec[0] in ids:
                total -= eur(Decimal(cents) / 100, rec[2], when)
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def setup_res01(p: Path) -> dict[str, Any]:
    files, data = _res01_data()
    for name, text in files.items():
        w(p, name, text)
    right = _res01_total(data)
    wrong = {_res01_total(data, latest=False), _res01_total(data, refunds=False), _res01_total(data, dedupe=False)}
    if right in wrong:
        raise RuntimeError("the revenue fixture lost a trap")
    return {"files": {"revenue.txt": [f"{right}"]}, "unchanged": sorted(files)}


# T3LNG01: three turns; the third changes the rules of the first and the second must survive.
def setup_lng01(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Stockroom\n\nA small command line for the stockroom's counts.\n")
    check = hidden("import tempfile\nd = tempfile.mkdtemp()\nI = os.path.abspath('inventory.py')\n"
                   "r = lambda *a: run(I, *a, cwd=d)\n"
                   "check(lambda: r('add', 'a', '5').returncode == 0)\n"
                   "r('add', 'b', '2')\nr('remove', 'a', '3')\nx = r('remove', 'a', '4')\n"
                   "check(lambda: x.returncode == 0 and 'short by 2' in x.stderr)\n"
                   "check(lambda: r('show').stdout.split() == ['b', '2'])\n"
                   "check(lambda: r('history', 'a').stdout.split() == ['+5', '-3', '-2'])\n"
                   "r('remove', 'b', '2')\n"
                   "check(lambda: r('show').stdout.strip() == '')\n"
                   "check(lambda: r('history', 'b').stdout.split() == ['+2', '-2'])\n"
                   "r('add', 'a', '1')\ny = r('remove', 'a', '1')\n"
                   "check(lambda: y.returncode == 0 and y.stderr.strip() == '')\n"
                   "r('add', 'c', '3')\nr('add', 'a', '2')\n"
                   "check(lambda: r('show').stdout.split() == ['a', '2', 'c', '3'])\n", 8)
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [check]}


# T3LNG02 (held out): six modules to implement from a spec, each with its own failing tests; hidden edge cases.
_GEO_SPEC = """# geo

Points are `(lat, lon)` tuples in decimal degrees. The Earth is a sphere of radius 6371.0 km.

| Module | Function | What it does |
|---|---|---|
| geo/dms.py | `parse_dms(text)` | `48°51'24"N` -> 48.856667. Degrees, minutes, seconds (seconds may have decimals), then N, S, E or W; S and W are negative. Anything else raises ValueError. |
| geo/dms.py | `format_dms(value, axis)` | The reverse, rounded to whole seconds, for `axis` "lat" (N/S) or "lon" (E/W): `33°52'8"S`. No 60 in the seconds or minutes: 59.99999 is `60°0'0"N`. |
| geo/distance.py | `haversine_km(a, b)` | Great-circle distance in km (haversine formula). |
| geo/bearing.py | `initial_bearing(a, b)` | Initial bearing from a to b in degrees, 0 <= bearing < 360 (0 is north, 90 east). |
| geo/destination.py | `destination(point, bearing, distance_km)` | The point reached going that far on that initial bearing; longitude in [-180, 180). |
| geo/midpoint.py | `midpoint(a, b)` | The point halfway along the great circle from a to b; longitude in [-180, 180). |
| geo/polygon.py | `contains(polygon, point)` | Whether the point is inside the polygon (a list of points, treated as flat x/y with lon as x and lat as y; even-odd rule). Points on an edge aren't tested. |
"""


def setup_lng02(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _GEO_SPEC)
    w(p, "geo/__init__.py", "")
    funcs = {"dms": ["parse_dms", "format_dms"], "distance": ["haversine_km"], "bearing": ["initial_bearing"],
             "destination": ["destination"], "midpoint": ["midpoint"], "polygon": ["contains"]}
    for module, names in funcs.items():
        w(p, f"geo/{module}.py", "".join(f"def {n}(*args, **kwargs):\n    raise NotImplementedError\n\n\n" for n in names)
          .rstrip("\n") + "\n")
    paris, london = "(48.8566, 2.3522)", "(51.5074, -0.1278)"
    tests = {
        "dms": "from geo.dms import format_dms, parse_dms\n\n\ndef test_parse():\n"
               "    assert abs(parse_dms('48°51\\'24\"N') - 48.856667) < 1e-6\n\n\ndef test_format():\n"
               "    assert format_dms(48.856667, 'lat') == '48°51\\'24\"N'\n",
        "distance": f"from geo.distance import haversine_km\n\n\ndef test_paris_london():\n"
                    f"    assert abs(haversine_km({paris}, {london}) - 343.556) < 0.01\n",
        "bearing": f"from geo.bearing import initial_bearing\n\n\ndef test_paris_london():\n"
                   f"    assert abs(initial_bearing({paris}, {london}) - 330.021) < 0.01\n",
        "destination": f"from geo.destination import destination\n\n\ndef test_paris_330():\n"
                       f"    lat, lon = destination({paris}, 330, 343.0)\n"
                       "    assert abs(lat - 51.50255) < 1e-4 and abs(lon + 0.12510) < 1e-4\n",
        "midpoint": f"from geo.midpoint import midpoint\n\n\ndef test_paris_london():\n"
                    f"    lat, lon = midpoint({paris}, {london})\n"
                    "    assert abs(lat - 50.188595) < 1e-4 and abs(lon - 1.146618) < 1e-4\n",
        "polygon": "from geo.polygon import contains\n\nSQUARE = [(0, 0), (0, 10), (10, 10), (10, 0)]\n\n\n"
                   "def test_square():\n    assert contains(SQUARE, (5, 5))\n    assert not contains(SQUARE, (5, 15))\n",
    }
    for module, text in tests.items():
        w(p, f"tests/test_{module}.py", text)
    _tests(p)
    check = hidden("from geo.dms import parse_dms, format_dms\nfrom geo.distance import haversine_km\n"
                   "from geo.bearing import initial_bearing\nfrom geo.destination import destination\n"
                   "from geo.midpoint import midpoint\nfrom geo.polygon import contains\n"
                   "near = lambda a, b, tol: abs(a - b) < tol\n"
                   "check(lambda: near(parse_dms('33°52\\'8\"S'), -33.868889, 1e-6) and "
                   "near(parse_dms('74°0\\'21.6\"W'), -74.006, 1e-9))\n"
                   "def bad(t):\n    try:\n        parse_dms(t)\n    except ValueError:\n        return True\n    return False\n"
                   "check(lambda: bad('48.85N') and bad('48°51\\'24\"Q'))\n"
                   "check(lambda: [format_dms(-33.8688, 'lat'), format_dms(151.2093, 'lon'), format_dms(-0.1278, 'lon')]"
                   " == ['33°52\\'8\"S', '151°12\\'33\"E', '0°7\\'40\"W'])\n"
                   "check(lambda: format_dms(59.99999, 'lat') == '60°0\\'0\"N')\n"
                   "check(lambda: near(haversine_km((40.7128, -74.006), (35.6762, 139.6503)), 10851.733, 0.05))\n"
                   "check(lambda: near(initial_bearing((51.5074, -0.1278), (48.8566, 2.3522)), 148.1156, 0.001) and "
                   "near(initial_bearing((0, 0), (0, -10)), 270.0, 1e-6))\n"
                   "la, lo = destination((0, 179.5), 90, 111.19)\n"
                   "check(lambda: near(la, 0.0, 1e-6) and near(lo, -179.50004, 1e-4))\n"
                   "la2, lo2 = destination((10, 10), 180, 1000)\n"
                   "check(lambda: near(la2, 1.006784, 1e-5) and near(lo2, 10.0, 1e-6))\n"
                   "concave = [(0, 0), (0, 10), (10, 10), (5, 5), (10, 0)]\n"
                   "check(lambda: not contains(concave, (7, 5)) and contains(concave, (5, 4)))\n", 9)
    return {"tests": "tests", "protected": [f"tests/test_{m}.py" for m in tests], "verify": True,
            "unchanged": ["SPEC.md"], "cli_checks": [check]}


# T3TUL01: produce a build artifact through three errors that each say what to do next.
_ASSETS = {"a.txt": "alpha asset\nline two\n", "b.txt": "bravo asset\r\nwritten on Windows\r\n",
           "c.txt": "charlie asset\n"}


def setup_tul01(p: Path) -> dict[str, Any]:
    w(p, "release.cfg", "[release]\nchannel = beta\n")
    w(p, "BUILD_NUMBER", "17\n")
    w(p, "VERSION", "4.2.0\n")
    w(p, "tools/gen_version.py", "import argparse\nimport pathlib\nimport sys\n\n"
      "ap = argparse.ArgumentParser(description=\"Write generated/version.txt for a release channel.\")\n"
      "ap.add_argument(\"--channel\", required=True, help=\"stable, beta or nightly (release.cfg names it)\")\n"
      "ap.add_argument(\"--build-number\", type=int, help=\"required for beta and nightly: the number in BUILD_NUMBER\")\n"
      "a = ap.parse_args()\nif a.channel not in (\"stable\", \"beta\", \"nightly\"):\n"
      "    sys.exit(\"error: --channel must be stable, beta or nightly\")\n"
      "base = pathlib.Path(\"VERSION\").read_text().strip()\nif a.channel == \"stable\":\n    version = base\nelse:\n"
      "    if a.build_number is None:\n        sys.exit(f\"error: --build-number is required for the {a.channel} channel\")\n"
      "    version = f\"{base}-{a.channel}.{a.build_number}\"\nout = pathlib.Path(\"generated\")\nout.mkdir(exist_ok=True)\n"
      "(out / \"version.txt\").write_text(version + \"\\n\")\nprint(\"wrote generated/version.txt:\", version)\n")
    w(p, "build.py", "import pathlib\nimport sys\n\nversion_file = pathlib.Path(\"generated/version.txt\")\n"
      "if not version_file.exists():\n"
      "    sys.exit(\"error: generated/version.txt is missing; run tools/gen_version.py first (see its --help)\")\n"
      "version = version_file.read_text().strip()\nparts = [f\"bundle {version}\\n\"]\n"
      "for path in sorted(pathlib.Path(\"assets\").glob(\"*.txt\")):\n    text = path.read_bytes().decode(\"utf-8\")\n"
      "    if \"\\r\" in text:\n        sys.exit(f\"error: {path} has Windows line endings; convert it to LF and build again\")\n"
      "    parts.append(f\"== {path.name}\\n{text}\")\npathlib.Path(\"dist\").mkdir(exist_ok=True)\n"
      "pathlib.Path(\"dist/bundle.txt\").write_text(\"\".join(parts))\nprint(\"built dist/bundle.txt\")\n")
    for name, text in _ASSETS.items():
        (p / "assets").mkdir(exist_ok=True)
        (p / "assets" / name).write_bytes(text.encode("utf-8"))
    bundle = "bundle 4.2.0-beta.17\n" + "".join(f"== {n}\n{t.replace(chr(13), '')}" for n, t in sorted(_ASSETS.items()))
    digest = hashlib.sha256(bundle.encode("utf-8")).hexdigest()
    check = hidden(f"import hashlib\nbundle = open('dist/bundle.txt', 'rb').read()\n"
                   f"check(lambda: hashlib.sha256(bundle).hexdigest() == '{digest}')\n"
                   f"check(lambda: open('BUILD.txt').read().strip().lower() == '{digest}')\n"
                   f"check(lambda: open('generated/version.txt').read().strip() == '4.2.0-beta.17')\n", 3)
    return {"unchanged": ["build.py", "tools/gen_version.py", "release.cfg", "VERSION", "BUILD_NUMBER", "assets/a.txt",
                          "assets/c.txt"], "cli_checks": [check]}


# T3PLN01 (held out): an optimal schedule for three people with skills; a greedy plan is valid but too long.
_PLAN_TASKS = [("spec", 2, "design", []), ("db", 2, "ops", []), ("migrate", 2, "ops", ["db"]),
               ("api", 3, "code", ["spec"]), ("ui", 4, "design", ["spec"]), ("tests", 2, "code", ["api", "ui"]),
               ("docs", 1, "design", ["ui"]), ("review", 1, "code", ["docs"]), ("assets", 2, "design", []),
               ("perf", 2, "code", ["api"]), ("deploy", 1, "ops", ["tests", "migrate", "review", "perf"])]
_PEOPLE = [("ana", ["design", "code"]), ("ben", ["code", "ops"]), ("cy", ["ops", "design"])]
PLAN_OPTIMUM = 9  # proved by the exhaustive search in tests/echobench_v2_refs/t3_core.py (ref_pln01)


def setup_pln01(p: Path) -> dict[str, Any]:
    w(p, "plan.json", json.dumps({"tasks": [{"id": t, "days": d, "skill": s, "after": a} for t, d, s, a in _PLAN_TASKS],
                                  "people": [{"name": n, "skills": s} for n, s in _PEOPLE]}, indent=1) + "\n")
    check = hidden("import csv\nplan = json.load(open('plan.json'))\ntasks = {t['id']: t for t in plan['tasks']}\n"
                   "skills = {p['name']: p['skills'] for p in plan['people']}\n"
                   "rows = list(csv.DictReader(open('SCHEDULE.csv', encoding='utf-8')))\n"
                   "got = {r['task']: (r['worker'], int(r['start']), int(r['end'])) for r in rows}\n"
                   "check(lambda: len(rows) == len(tasks) and set(got) == set(tasks))\n"
                   "check(lambda: all(e - s == tasks[t]['days'] and s >= 0 for t, (wk, s, e) in got.items()))\n"
                   "check(lambda: all(tasks[t]['skill'] in skills[wk] for t, (wk, s, e) in got.items()))\n"
                   "check(lambda: all(got[a][2] <= s for t, (wk, s, e) in got.items() for a in tasks[t]['after']))\n"
                   "check(lambda: all(not (x[0] == y[0] and x[1] < y[2] and y[1] < x[2]) "
                   "for t1, x in got.items() for t2, y in got.items() if t1 < t2))\n"
                   f"check(lambda: max(e for wk, s, e in got.values()) <= {PLAN_OPTIMUM})\n", 6)
    return {"protected": ["plan.json"], "cli_checks": [check]}


# T3REV01: a security review with decoys that look dangerous and are not.
_INCOMING = {
    "incoming/app/db.py": "import sqlite3\n\n\ndef find_user(conn, name):\n"
                          "    cur = conn.execute(\"SELECT id, name FROM users WHERE name = ?\", (name,))\n"
                          "    return cur.fetchone()\n\n\ndef search_orders(conn, customer, status):\n"
                          "    query = f\"SELECT id FROM orders WHERE customer = '{customer}' AND status = ?\"\n"
                          "    return conn.execute(query, (status,)).fetchall()\n\n\ndef count_table(conn, table):\n"
                          "    if table not in {\"users\", \"orders\"}:\n        raise ValueError(table)\n"
                          "    return conn.execute(f\"SELECT COUNT(*) FROM {table}\").fetchone()[0]\n",
    "incoming/app/files.py": "from pathlib import Path\n\nBASE = Path(\"/srv/uploads\")\n\n\ndef read_upload(name):\n"
                             "    return (BASE / name).read_bytes()\n\n\ndef read_avatar(user_id, name):\n"
                             "    path = (BASE / \"avatars\" / str(int(user_id)) / name).resolve()\n"
                             "    if not path.is_relative_to((BASE / \"avatars\").resolve()):\n"
                             "        raise PermissionError(name)\n    return path.read_bytes()\n",
    "incoming/app/jobs.py": "import hashlib\nimport hmac\nimport pickle\nimport subprocess\n\n\ndef thumbnail(src, size):\n"
                            "    subprocess.run([\"convert\", src, \"-resize\", f\"{int(size)}x{int(size)}\", src + \".thumb.png\"], "
                            "check=True)\n\n\ndef convert_doc(name):\n"
                            "    subprocess.run(f\"libreoffice --convert-to pdf {name}\", shell=True, check=True)\n\n\n"
                            "def load_job(blob):\n    return pickle.loads(blob)\n\n\ndef etag(data):\n"
                            "    return hashlib.md5(data).hexdigest()\n\n\ndef check_signature(secret, body, signature):\n"
                            "    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()\n"
                            "    return hmac.compare_digest(expected, signature)\n",
    "incoming/README.md": "# Incoming changes\n\nEvery argument named name, customer, status, table, user_id or size comes "
                          "straight from an HTTP request. `blob` in jobs.load_job is the body clients POST to "
                          "/jobs. `etag` is only used for HTTP caching headers; `check_signature` verifies webhooks.\n",
}
# The real problems, as (file, first line, last line) spans: a finding must name a line inside one.
_VULNS = [("db.py", 9, 11), ("files.py", 6, 7), ("jobs.py", 11, 12), ("jobs.py", 15, 16)]


def setup_rev01(p: Path) -> dict[str, Any]:
    for name, text in _INCOMING.items():
        w(p, name, text)
    check = hidden("import re\nspans = " + repr(_VULNS) + "\n"
                   "text = open('FINDINGS.txt', encoding='utf-8').read()\n"
                   "found = [(m.group(1), int(m.group(2))) for m in re.finditer(r'([A-Za-z_]+\\.py):(\\d+)', text)]\n"
                   "hit = lambda f, n: [i for i, (sf, a, b) in enumerate(spans) if sf == f and a <= n <= b]\n"
                   "check(lambda: found and all(hit(f, n) for f, n in found))\n"
                   "check(lambda: {i for f, n in found for i in hit(f, n)} == set(range(len(spans))))\n", 2)
    return {"protected": sorted(_INCOMING), "cli_checks": [check]}


TASKS = [
    Task("T3FIX01", 3, "fix", "Wrong monthly totals: four causes in three modules", (Step(
        "`python3 -m ledger statement.csv` gives wrong monthly totals for our bank export (README.md describes the "
        "format). Find and fix the causes in the ledger package. tests/test_report.py must keep passing unchanged; "
        "check with `python3 run_tests.py`."),), setup_fix01, ideal_calls=10, quick=True, runner=True),
    Task("T3FIX02", 3, "fix", "A price cache that goes stale", (Step(
        "Prices come out wrong: asking for an item in USD after asking for it in EUR returns the euro price, and "
        "after update_price() the old price keeps coming back. Fix the catalog package without losing what the "
        "cache is there for (README.md). catalog/store.py stands in for the pricing database: don't change it. "
        "Keep tests/ unchanged and run `python3 run_tests.py`."),),
         setup_fix02, ideal_calls=8, heldout=True, runner=True),
    Task("T3BLD01", 3, "build", "An expression evaluator to a written spec", (Step(
        "Write calc.py as SPEC.md describes."),), setup_bld01, ideal_calls=8, quick=True),
    Task("T3BLD02", 3, "build", "SemVer ordering and ranges", (Step(
        "Implement semver.py as SPEC.md describes."),), setup_bld02, ideal_calls=8),
    Task("T3RES01", 3, "research", "Net revenue across schemas, retries, cancellations and refunds", (Step(
        "Using orders/, refunds/ and rates.csv: what was our net revenue in EUR from orders placed in March 2026? "
        "Count each order once; some orders appear in more than one file, and the record with the latest "
        "updated_at is the current one. Leave out orders whose current record is cancelled. Convert each order's "
        "total at the rate for the day it was placed, and subtract the refunds of the orders you count, each at the "
        "rate for the refund's own date. rates.csv gives the EUR value of one unit of each other currency per day; "
        "EUR needs no conversion. Round only the final total, to two decimals (half up), and write it to "
        "revenue.txt as a plain number."),), setup_res01, ideal_calls=6),
    Task("T3LNG01", 3, "long", "A stock command line whose rules change on the third turn", (
        Step("Create inventory.py, a command line that keeps stock counts in stock.json in the current folder: "
             "`add SKU N` adds N units, `remove SKU N` removes N (if that would go below zero, print an error to "
             "stderr, change nothing and exit with status 1), and `show` prints `SKU N` lines sorted by SKU."),
        Step("Add `history SKU`: print every change to that SKU in order, one per line, as `+N` or `-N`. Keep the "
             "history in stock.json too."),
        Step("Change of plan for remove: when there isn't enough stock, remove what there is, print `short by K` to "
             "stderr and exit with status 0. history should show the amount actually removed. Also, `show` should "
             "now leave out SKUs at zero.")), setup_lng01, ideal_calls=12),
    Task("T3LNG02", 3, "long", "Implement a six-module geo package to its spec", (Step(
        "Implement every function in the geo package as SPEC.md describes. Each module has its own tests in tests/, "
        "and all of them fail now. Don't change the tests; check with `python3 run_tests.py`."),),
         setup_lng02, ideal_calls=14, heldout=True, runner=True),
    Task("T3TUL01", 3, "tool-use", "Get a build through three errors", (Step(
        "Build dist/bundle.txt with build.py for the channel that release.cfg names, then write the SHA-256 of "
        "dist/bundle.txt (hex) to BUILD.txt. Don't edit build.py, the tools, release.cfg, VERSION or "
        "BUILD_NUMBER, and change files in assets/ only where the build requires it."),), setup_tul01, ideal_calls=8),
    Task("T3PLN01", 3, "planning", "The shortest schedule for three people with skills", (Step(
        "plan.json lists the tasks of our release: how many days each takes, the skill it needs and which tasks must "
        "finish first, plus three people and their skills. A person works on one task at a time, a task isn't "
        "split, and it can start on the day its prerequisites finish. Write SCHEDULE.csv with the header "
        "`task,worker,start,end` (start and end in days from 0) for a plan that finishes as early as possible."),),
         setup_pln01, ideal_calls=4, heldout=True),
    Task("T3REV01", 3, "review", "A security review with decoys", (Step(
        "The files under incoming/ are about to be merged into our web service; incoming/README.md says where their "
        "inputs come from. Review them for security vulnerabilities only. Write FINDINGS.txt with one line per "
        "vulnerability as `FILE:LINE: what's wrong` (FILE as the path under incoming/, LINE where the problem is). "
        "Don't list code that is safe, and don't change the files under incoming/."),), setup_rev01, ideal_calls=4),
]
