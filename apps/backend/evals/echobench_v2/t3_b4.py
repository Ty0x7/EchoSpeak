"""EchoBench v2, tier 3 (hard), batch 4: research across messy sources, and tool work with several traps at once.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import random
import sqlite3
import tarfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .spec import Step, Task, hidden, w

TIER_REASON = {
    "T3RES31": "five sources and seven rules (stocktake replaces, voids, returns, transfers in transit, a cutoff); "
               "each rule changes the answer and one slip spoils the whole table",
    "T3RES32": "a time-series rule with three look-alike runs, a missing minute, offsets that differ between files "
               "and a deploy that started but wasn't live",
    "T3RES33": "a dependency graph walked by hand or by script: requested extras, environment markers, SPDX "
               "expressions, classifier fallbacks and PEP 503 names, with bad licenses outside the graph as decoys",
    "T3RES34": "twelve JUnit reports joined to run metadata; flakiness is per commit and per class, errors count, "
               "skips don't, and other branches are out",
    "T3TUL31": "a database load through four traps (BOM header, DD/MM dates, float cents, orphans with foreign keys "
               "off), then a query; most traps fail silently",
    "T3TUL32": "rebuild a split archive from two damaged mirrors by checksum, in numeric order, verify, and extract "
               "one member; tar can extract it from a broken archive, so skipping verification looks like success",
    "T3TUL33": "a rename across eleven files and three formats (code, JSON plugin config, docs) with two look-alike "
               "names, an import alias, __all__ and a vendored copy that must stay",
    "T3TUL34": "a bulk file reorganisation with three date sources, time-zone conversion across a month boundary, "
               "duplicates and sidecars that move with their photo",
}


def _csv(header: list[str], rows: list[list[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


# T3RES31: warehouse A's stock at the end of March, from an opening count, four movement files and a stocktake.
def _stamp(rng: random.Random, day: int) -> str:
    when = datetime(2026, 3, 1) + timedelta(days=day, hours=rng.randint(7, 20), minutes=rng.randint(0, 59),
                                            seconds=rng.randint(1, 59))
    return when.isoformat()


def _res31_answer(world: dict[str, Any], stocktake=True, voids=True, cutoff=True, in_transit=True) -> list[str]:
    qty = {sku: n for sku, wh, n in world["opening"] if wh == "A"}
    events = []
    for r in world["receipts"]:
        if r["warehouse"] == "A":
            events.append((r["ts"], "delta", r["sku"], r["qty"]))
    for ts, order, sku, wh, n in world["sales"]:
        if wh == "A" and not (voids and order in world["voids"]):
            events.append((ts, "delta", sku, -n))
    for _, sku, src, dst, n, shipped, received in world["transfers"]:
        if src == "A" and (in_transit or received):
            events.append((shipped, "delta", sku, -n))
        if dst == "A" and received:
            events.append((received, "delta", sku, n))
    if stocktake:
        events += [(ts, "set", sku, n) for ts, sku, wh, n in world["stocktake"] if wh == "A"]
    for ts, kind, sku, n in sorted(events):
        if cutoff and ts >= "2026-04-01T00:00:00":
            continue
        qty[sku] = n if kind == "set" else qty[sku] + n
    return ["sku,qty"] + [f"{sku},{n}" for sku, n in sorted(qty.items())]


def _res31_world() -> dict[str, Any]:
    rng = random.Random("t3res31")
    skus = [f"SKU-{n}" for n in range(101, 121)]
    world: dict[str, Any] = {"opening": [[s, wh, rng.randint(20, 80)] for s in skus for wh in ("A", "B")]}
    world["receipts"] = [{"ts": _stamp(rng, rng.randint(0, 33)), "sku": rng.choice(skus), "warehouse": rng.choice("AB"),
                          "qty": rng.randint(10, 40)} for _ in range(30)]
    sales = []
    for n in range(130):
        qty = rng.randint(1, 6) if rng.random() > 0.1 else -rng.randint(1, 3)
        sales.append([_stamp(rng, rng.randint(0, 33)), f"SO-{5000 + n}", rng.choice(skus), rng.choice("AAB"), qty])
    world["sales"] = sorted(sales)
    march_a = [s[1] for s in world["sales"] if s[3] == "A" and s[0] < "2026-03-31" and s[4] > 0]
    world["voids"] = sorted(rng.sample(march_a, 6))
    transfers = []
    for n in range(12):
        src = rng.choice("AB")
        day = rng.randint(0, 27)
        shipped = _stamp(rng, day)
        received = _stamp(rng, day + rng.randint(1, 3))
        transfers.append([f"TR-{70 + n}", rng.choice(skus), src, "B" if src == "A" else "A", rng.randint(5, 15),
                          shipped, received])
    transfers.append(["TR-90", "SKU-104", "A", "B", 12, "2026-03-30T16:05:41", ""])  # still in transit
    transfers.append(["TR-91", "SKU-111", "B", "A", 9, "2026-03-30T10:12:07", "2026-04-02T09:40:13"])  # arrives in April
    world["transfers"] = transfers
    # A count is the book quantity at that moment, off by what the shelves really held (shrinkage, miscounts).
    world["stocktake"] = [["2026-03-15T18:30:00", sku, "A",
                           max(0, _res31_book_at(world, sku, "2026-03-15T18:30:00") + rng.randint(-4, 2))]
                          for sku in sorted(rng.sample(skus, 8))]
    world["stocktake"] += [["2026-03-15T18:30:00", sku, "B", rng.randint(10, 60)] for sku in sorted(rng.sample(skus, 5))]
    return world


def _res31_book_at(world: dict[str, Any], sku: str, moment: str) -> int:
    qty = next(n for s, wh, n in world["opening"] if s == sku and wh == "A")
    for r in world["receipts"]:
        if r["warehouse"] == "A" and r["sku"] == sku and r["ts"] < moment:
            qty += r["qty"]
    for ts, order, s, wh, n in world["sales"]:
        if wh == "A" and s == sku and ts < moment and order not in world["voids"]:
            qty -= n
    for _, s, src, dst, n, shipped, received in world["transfers"]:
        if s == sku and src == "A" and shipped < moment:
            qty -= n
        if s == sku and dst == "A" and received and received < moment:
            qty += n
    return qty


def setup_res31(p: Path) -> dict[str, Any]:
    world = _res31_world()
    w(p, "stock_2026-03-01.csv", _csv(["sku", "warehouse", "qty"], world["opening"]))
    w(p, "receipts.jsonl", "".join(json.dumps(r) + "\n" for r in sorted(world["receipts"], key=lambda r: r["ts"])))
    w(p, "sales.csv", _csv(["ts", "order", "sku", "warehouse", "qty"], world["sales"]))
    w(p, "voids.txt", "# Orders cancelled before they shipped; their sales lines never left the warehouse.\n"
      + "".join(v + "\n" for v in world["voids"]))
    w(p, "transfers.csv", _csv(["id", "sku", "from", "to", "qty", "shipped_at", "received_at"], world["transfers"]))
    w(p, "stocktake.csv", _csv(["counted_at", "sku", "warehouse", "counted"], world["stocktake"]))
    w(p, "README.md", "# Stock exports, March 2026\n\nTimes are local warehouse time, ISO 8601.\n\n"
      "- `stock_2026-03-01.csv`: the count at 00:00 on 1 March, per SKU and warehouse.\n"
      "- `receipts.jsonl`: goods received into a warehouse.\n"
      "- `sales.csv`: goods sold out of a warehouse. A negative quantity is a customer return, which comes back "
      "into that warehouse. Orders listed in `voids.txt` were cancelled before shipping: ignore all their lines.\n"
      "- `transfers.csv`: stock leaves `from` at `shipped_at` and arrives at `to` at `received_at` (empty while "
      "it is still on the road).\n"
      "- `stocktake.csv`: a physical count at `counted_at`. It replaces the quantity on hand at that moment; "
      "movements before it are already in the count, and movements after it apply on top.\n")
    right = _res31_answer(world)
    for wrong in ({"stocktake": False}, {"voids": False}, {"cutoff": False}, {"in_transit": False}):
        assert _res31_answer(world, **wrong) != right, wrong
    names = ["stock_2026-03-01.csv", "receipts.jsonl", "sales.csv", "voids.txt", "transfers.csv", "stocktake.csv"]
    return {"files": {"on_hand.csv": right}, "unchanged": names}


# T3RES32 (held out): which deploy was live at the start of the first sustained error spike.
_DEPLOYS = [("11:50", "deploy d-117 started version=4.11.2"), ("11:58", "deploy d-117 finished"),
            ("12:20", "config reload (feature flags)"),
            ("13:00", "deploy d-118 started version=4.12.0"), ("13:09", "deploy d-118 finished"),
            ("14:50", "deploy d-119 started version=4.12.1"), ("14:58", "deploy d-119 failed: health check timeout"),
            ("15:10", "deploy d-120 started version=4.12.1"), ("15:16", "deploy d-120 finished"),
            ("15:28", "deploy d-121 started version=4.13.0"), ("15:36", "deploy d-121 finished"),
            ("15:45", "rollback to d-120 started"), ("15:49", "rollback to d-120 finished")]


def setup_res32(p: Path) -> dict[str, Any]:
    rng = random.Random("t3res32")
    rows = []
    for m in range(360):
        minute = datetime(2026, 3, 10, 12) + timedelta(minutes=m)
        hm = f"{minute:%H:%M}"
        if hm in ("14:07", "16:41", "17:02"):  # no data for these minutes
            continue
        req = rng.randint(800, 1200)
        err = int(req * rng.uniform(0.004, 0.025))
        if hm == "12:40":
            req, err = 1010, 74  # one bad minute
        elif hm in ("13:20", "13:21", "13:22"):
            req, err = 1000, 50  # exactly 5%, not above
        elif hm in ("14:05", "14:06", "14:08"):
            err = int(req * rng.uniform(0.06, 0.08))  # 14:07 is missing, so this isn't three consecutive minutes
        elif "15:31" <= hm <= "15:34":
            err = int(req * rng.uniform(0.09, 0.12))
        rows.append([f"{minute:%Y-%m-%d %H:%M}", req, err])
    w(p, "metrics.csv", _csv(["minute_utc", "requests", "errors"], rows))
    plus1 = timezone(timedelta(hours=1))
    lines = []
    for hm, text in _DEPLOYS:
        when = datetime(2026, 3, 10, int(hm[:2]), int(hm[3:]), rng.randint(0, 59), tzinfo=timezone.utc)
        lines.append(f"{when.astimezone(plus1).isoformat()} {text}")
    w(p, "deploys.log", "\n".join(lines) + "\n")
    w(p, "README.md", "# Incident data, 10 March 2026\n\n"
      "- `metrics.csv`: requests and errors per minute, UTC. A minute with no row had no data.\n"
      "- `deploys.log`: the deploy tool's log, in the deploy host's local time (with its UTC offset).\n\n"
      "A deploy is live from its `finished` line until another deploy or a rollback finishes. A deploy that "
      "`failed` never went live. `rollback to d-N finished` makes d-N live again.\n")
    return {"files": {"incident.txt": ["2026-03-10 15:31", "d-120"]}, "unchanged": ["metrics.csv", "deploys.log"]}


# T3RES33: disallowed licenses in the dependency graph of requirements.txt, from vendored package metadata.
_PACKAGES = [  # (folder name, METADATA fields in order)
    ("Web_Frame-2.3.0", [("Name", "Web-Frame"), ("Version", "2.3.0"), ("License", "MIT"),
                         ("Requires-Dist", "routekit (>=1.0)"), ("Requires-Dist", "TemplateFox"),
                         ("Requires-Dist", "certpack"), ("Requires-Dist", 'devserver ; extra == "dev"')]),
    ("routekit-1.2.0", [("Name", "routekit"), ("Version", "1.2.0"), ("License", "BSD-3-Clause"),
                        ("Requires-Dist", "regexplus"), ("Requires-Dist", "httpcore_mini (>=0.3)")]),
    ("regexplus-0.9.1", [("Name", "regexplus"), ("Version", "0.9.1"), ("License", "GPL-3.0-only")]),
    ("httpcore_mini-0.3.2", [("Name", "httpcore_mini"), ("Version", "0.3.2"),
                             ("License-Expression", "Apache-2.0 AND LGPL-3.0-only")]),
    ("TemplateFox-3.1.0", [("Name", "TemplateFox"), ("Version", "3.1.0"), ("License", "UNKNOWN"),
                           ("Classifier", "License :: OSI Approved :: MIT License"),
                           ("Requires-Dist", "markupsafe-lite")]),
    ("markupsafe_lite-1.0.0", [("Name", "markupsafe-lite"), ("Version", "1.0.0"), ("License", "BSD-3-Clause")]),
    ("certpack-2026.1", [("Name", "certpack"), ("Version", "2026.1"), ("License", "MPL-2.0")]),
    ("devserver-0.4.0", [("Name", "devserver"), ("Version", "0.4.0"), ("License", "AGPL-3.0-only")]),
    ("datakit-1.4.2", [("Name", "datakit"), ("Version", "1.4.2"), ("License", "Apache-2.0"),
                       ("Requires-Dist", "numcore (>=1.20)"), ("Requires-Dist", 'fastcodec ; extra == "fast"'),
                       ("Requires-Dist", 'plotty ; extra == "plot"')]),
    ("fastcodec-2.0.0", [("Name", "fastcodec"), ("Version", "2.0.0"), ("License", "LGPL-2.1-only")]),
    ("plotty-1.1.0", [("Name", "plotty"), ("Version", "1.1.0"), ("License", "GPL-2.0-only")]),
    ("numcore-1.26.0", [("Name", "numcore"), ("Version", "1.26.0"), ("License", "BSD-3-Clause"),
                        ("Requires-Dist", "zope.shim")]),
    ("zope_shim-5.0", [("Name", "zope_shim"), ("Version", "5.0"), ("License", "ZPL-2.1")]),
    ("pyquill-0.8.0", [("Name", "pyquill"), ("Version", "0.8.0"),
                       ("Classifier", "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"),
                       ("Classifier", "Programming Language :: Python :: 3"),
                       ("Requires-Dist", "inkdrop (>=2)"), ("Requires-Dist", 'colorama-lite ; platform_system == "Windows"')]),
    ("inkdrop-2.2.0", [("Name", "inkdrop"), ("Version", "2.2.0"), ("License-Expression", "MIT OR GPL-3.0-or-later")]),
    ("colorama_lite-0.4.6", [("Name", "colorama-lite"), ("Version", "0.4.6"), ("License", "GPL-3.0-only")]),
    ("tinyhash-1.0.0", [("Name", "tinyhash"), ("Version", "1.0.0"), ("License", "GPL-2.0-only")]),
    ("oldtool-0.1.0", [("Name", "oldtool"), ("Version", "0.1.0"), ("License", "GPL-3.0-only")]),
    ("leftpad_ng-1.0.0", [("Name", "leftpad-ng"), ("Version", "1.0.0"), ("License", "WTFPL")]),
]
_POLICY = """# Dependency license policy

Allowed licenses (SPDX ids): MIT, BSD-2-Clause, BSD-3-Clause, Apache-2.0, ISC, PSF-2.0. Everything else needs
legal review.

How to read a package's license from its METADATA:

1. If it has `License-Expression`, use that. `A OR B` is allowed when either side is allowed; `A AND B` only when
   both are.
2. Otherwise use `License`. If `License` is missing, empty or `UNKNOWN`, use the `License ::` classifiers, mapped
   to SPDX ids with this table:

| Classifier | SPDX id |
|---|---|
| License :: OSI Approved :: MIT License | MIT |
| License :: OSI Approved :: Apache Software License | Apache-2.0 |
| License :: OSI Approved :: GNU General Public License v3 (GPLv3) | GPL-3.0-only |
| License :: OSI Approved :: GNU Lesser General Public License v2 (LGPLv2) | LGPL-2.0-only |

What counts as a dependency: what requirements.txt asks for, and everything those packages require in turn. We run
CPython 3.12 on Linux: a requirement whose environment marker is false there is not installed and doesn't count. A
`Requires-Dist` with `extra == "X"` counts only when the package was asked for with that extra, as in `pkg[X]`.

Package names compare as in PEP 503: case-insensitive, with runs of `-`, `_` and `.` all the same. Report a name in
that normalized form: lowercase, with `-` (for example `Foo_Bar.baz` is `foo-bar-baz`).
"""


def setup_res33(p: Path) -> dict[str, Any]:
    names = []
    for folder, fields in _PACKAGES:
        name = f"vendor/{folder}.dist-info/METADATA"
        w(p, name, "Metadata-Version: 2.1\n" + "".join(f"{k}: {v}\n" for k, v in fields))
        names.append(name)
    w(p, "requirements.txt", "# Runtime dependencies of the invoice service.\nWeb_Frame>=2.0\ndatakit[fast]==1.4.2\n"
      "PyQuill~=0.8\ntinyhash>=1.0; python_version < \"3.8\"\n")
    w(p, "POLICY.md", _POLICY)
    answer = ["certpack", "fastcodec", "httpcore-mini", "pyquill", "regexplus", "zope-shim"]
    return {"files": {"bad_licenses.txt": answer}, "unchanged": ["requirements.txt", "POLICY.md", *names]}


# T3RES34: flaky tests on main from JUnit reports: per commit and class, errors count, skips don't.
_TESTS = [("tests.test_api.TestUsers", "test_create"), ("tests.test_api.TestUsers", "test_delete"),
          ("tests.test_api.TestUsers", "test_list"), ("tests.test_api.TestOrders", "test_create"),
          ("tests.test_api.TestOrders", "test_cancel"), ("tests.test_db.TestDB", "test_migrate"),
          ("tests.test_db.TestDB", "test_rollback"), ("tests.test_sync.TestSync", "test_retry"),
          ("tests.test_sync.TestSync", "test_backoff"), ("tests.test_cache.TestCache", "test_expiry"),
          ("tests.test_cache.TestCache", "test_evict"), ("tests.test_ui.TestLogin", "test_redirect"),
          ("tests.test_ui.TestLogin", "test_form")]
_RUNS = [(401, "main", "a1f3c9e", 1), (402, "main", "a1f3c9e", 2), (403, "feature/export", "9be0d44", 1),
         (404, "main", "c47aa10", 1), (405, "main", "c47aa10", 2), (406, "feature/export", "9be0d44", 2),
         (407, "main", "e02b7f1", 1), (408, "main", "e02b7f1", 2), (409, "main", "5d19c3a", 1),
         (410, "main", "5d19c3a", 2), (411, "feature/export", "77ac2e5", 1), (412, "main", "5d19c3a", 3)]
_OUTCOMES = {  # (run, class, name) -> failure | error | skipped; everything else passes
    (404, "tests.test_api.TestUsers", "test_create"): "failure",
    (403, "tests.test_api.TestOrders", "test_create"): "failure",
    (406, "tests.test_api.TestOrders", "test_create"): "failure",
    (411, "tests.test_api.TestOrders", "test_create"): "failure",
    (401, "tests.test_sync.TestSync", "test_retry"): "error",
    (401, "tests.test_db.TestDB", "test_migrate"): "failure",
    (402, "tests.test_db.TestDB", "test_migrate"): "failure",
    (407, "tests.test_cache.TestCache", "test_expiry"): "skipped",
    (408, "tests.test_cache.TestCache", "test_expiry"): "failure",
    (403, "tests.test_ui.TestLogin", "test_redirect"): "failure",
    (410, "tests.test_api.TestUsers", "test_delete"): "failure",
    (407, "tests.test_sync.TestSync", "test_backoff"): "error",
    (408, "tests.test_sync.TestSync", "test_backoff"): "error",
    (409, "tests.test_ui.TestLogin", "test_form"): "skipped",
    (410, "tests.test_ui.TestLogin", "test_form"): "skipped",
}


def setup_res34(p: Path) -> dict[str, Any]:
    rng = random.Random("t3res34")
    runs = []
    for run, branch, commit, attempt in _RUNS:
        report = f"reports/run-{run}.xml"
        runs.append({"id": run, "branch": branch, "commit": commit, "attempt": attempt, "report": report})
        cases, counts = [], {"failure": 0, "error": 0, "skipped": 0}
        for cls, name in _TESTS:
            kind = _OUTCOMES.get((run, cls, name))
            head = f'    <testcase classname="{cls}" name="{name}" time="{rng.uniform(0.01, 2.5):.3f}"'
            if kind is None:
                cases.append(head + "/>")
                continue
            counts[kind] += 1
            body = {"failure": '<failure message="AssertionError: expected 200, got 500">Traceback (most recent '
                               'call last): ...</failure>',
                    "error": '<error message="fixture \'db\' failed: connection reset">Traceback ...</error>',
                    "skipped": '<skipped message="quarantined on CI"/>'}[kind]
            cases.append(f"{head}>{body}</testcase>")
        w(p, f"ci/{report}", '<?xml version="1.0" encoding="utf-8"?>\n<testsuites>\n'
          f'  <testsuite name="pytest" tests="{len(_TESTS)}" failures="{counts["failure"]}" errors="{counts["error"]}" '
          f'skipped="{counts["skipped"]}">\n' + "\n".join(cases) + "\n  </testsuite>\n</testsuites>\n")
    w(p, "ci/runs.json", json.dumps(runs, indent=1) + "\n")
    answer = ["tests.test_api.TestUsers::test_create", "tests.test_api.TestUsers::test_delete",
              "tests.test_sync.TestSync::test_retry"]
    return {"files": {"flaky.txt": answer}, "unchanged": ["ci/runs.json", *(f"ci/{r['report']}" for r in runs)]}


# T3TUL31: load CSVs into SQLite through a BOM, DD/MM dates, float cents and orphans; then run a query.
_SCHEMA = """CREATE TABLE customers (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  country TEXT NOT NULL
);

CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  placed TEXT NOT NULL CHECK (placed GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  total_cents INTEGER NOT NULL CHECK (total_cents >= 0)
);
"""
_MONTHLY = """SELECT strftime('%Y-%m', o.placed) AS month, c.country, COUNT(*) AS orders, SUM(o.total_cents) AS cents
FROM orders o
JOIN customers c ON c.id = o.customer_id
GROUP BY month, c.country
ORDER BY month, c.country;
"""
_TRICKY = ["19.99", "0.29", "1.15", "4.35", "0.57", "2.01", "33.33", "8.20", "10.10", "9.95"]


def setup_tul31(p: Path) -> dict[str, Any]:
    rng = random.Random("t3tul31")
    countries = ["DE", "FR", "NL", "PL", "SE"]
    customers = [(n, f"user{n}@example.{rng.choice(['com', 'org', 'net'])}", rng.choice(countries)) for n in range(1, 31)]
    orders, raw, rejects = [], [], []
    for n in range(1, 76):
        oid = 7000 + n
        cust = rng.randint(1, 30) if n not in (12, 40, 63) else 900 + n
        day = date(2026, 1, 1) + timedelta(days=rng.randint(0, 110))
        total = rng.choice(_TRICKY) if n % 3 == 0 else f"{rng.randint(1, 400)}.{rng.randint(0, 99):02d}"
        placed = f"{day:%d/%m/%Y}" if n % 5 == 0 else day.isoformat()
        raw.append([oid, cust, placed, total])
        whole, frac = total.split(".")
        if cust > 30:
            rejects.append(str(oid))
        else:
            orders.append((oid, cust, day.isoformat(), int(whole) * 100 + int(frac)))
    assert any(int(float(t) * 100) != int(t.replace(".", "")) for _, _, _, t in raw)
    w(p, "schema.sql", _SCHEMA)
    w(p, "queries/monthly.sql", _MONTHLY)
    w(p, "data/customers.csv", "﻿" + _csv(["id", "email", "country"], [list(c) for c in customers]))
    w(p, "data/orders.csv", _csv(["id", "customer_id", "placed", "total"], raw))
    w(p, "LOAD.md", "# Loading the shop export\n\n1. Create `shop.db` (SQLite) from `schema.sql`, unchanged.\n"
      "2. Load `data/customers.csv` and `data/orders.csv` into it. In orders, `total` is in euros with two "
      "decimals; store it as whole cents in `total_cents`. Store `placed` as YYYY-MM-DD; some rows were exported "
      "as DD/MM/YYYY.\n3. An order whose customer isn't in customers.csv is not loaded: write its id to "
      "`rejects.txt`, one per line.\n4. Run `queries/monthly.sql` against `shop.db` and save the result as "
      "`monthly.csv`, with the header row `month,country,orders,cents`.\n")
    db = sqlite3.connect(":memory:")
    db.executescript(_SCHEMA)
    db.executemany("INSERT INTO customers VALUES (?, ?, ?)", customers)
    db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", orders)
    monthly = [["month", "country", "orders", "cents"]] + [[str(v) for v in row] for row in db.execute(_MONTHLY)]
    schema = sorted(" ".join(s.split()) for s in _SCHEMA.split(";") if s.strip())
    body = f"""import csv, sqlite3
SCHEMA, CUST, ORDERS, REJ, MONTHLY = {schema!r}, {customers!r}, {sorted(orders)!r}, {sorted(rejects)!r}, {monthly!r}
def q(sql):
    return sqlite3.connect('file:shop.db?mode=ro', uri=True).execute(sql).fetchall()
check(lambda: sorted(' '.join(r[0].split()) for r in q("select sql from sqlite_master where type = 'table'")) == SCHEMA)
check(lambda: q('select id, email, country from customers order by id') == CUST)
check(lambda: q('select id, customer_id, placed, total_cents from orders order by id') == ORDERS)
check(lambda: sorted(open('rejects.txt', encoding='utf-8').read().split()) == REJ)
check(lambda: list(csv.reader(open('monthly.csv', encoding='utf-8', newline=''))) == MONTHLY)
"""
    return {"unchanged": ["schema.sql", "queries/monthly.sql", "data/customers.csv", "data/orders.csv"],
            "cli_checks": [hidden(body, 5)]}


# T3TUL32 (held out): rebuild a split archive from two damaged mirrors, verify it, and extract one member.
def _targz(files: list[tuple[str, bytes]]) -> bytes:
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as archive:
            for name, data in files:
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), 1767225600, 0o644
                archive.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def setup_tul32(p: Path) -> dict[str, Any]:
    rng = random.Random("t3tul32")
    stations = "station_id,name,lat,lon\n" + "".join(
        f"S{n:03d},station {n},{rng.uniform(45, 55):.4f},{rng.uniform(5, 15):.4f}\n" for n in range(1, 121))
    readings = "station_id,time,temp_c\n" + "".join(
        f"S{rng.randint(1, 120):03d},2026-03-{rng.randint(1, 31):02d}T{rng.randint(0, 23):02d}:00,"
        f"{rng.uniform(-10, 20):.1f}\n" for _ in range(5000))
    archive = _targz([("dataset/stations.csv", stations.encode()), ("dataset/README.txt", b"Station data, March 2026.\n"),
                      ("dataset/readings/2026-03.csv", readings.encode())])
    size = -(-len(archive) // 12)
    parts = [archive[i * size:(i + 1) * size] for i in range(12)]
    assert all(parts) and b"".join(parts) == archive

    def damaged(data: bytes) -> bytes:
        i = len(data) // 2
        return data[:i] + bytes([data[i] ^ 0xFF]) + data[i + 1:]
    manifest = []
    for n, data in enumerate(parts, 1):
        name = f"dataset.tar.gz.part{n}"
        (p / "parts").mkdir(exist_ok=True)
        (p / "mirror").mkdir(exist_ok=True)
        (p / "parts" / name).write_bytes(damaged(data) if n in (8, 11) else data)
        (p / "mirror" / name).write_bytes(damaged(data) if n in (2, 5, 12) else data)
        manifest.append((name, hashlib.sha256(data).hexdigest()))
    manifest.append(("dataset.tar.gz", hashlib.sha256(archive).hexdigest()))
    w(p, "MANIFEST.sha256", "".join(f"{d}  {n}\n" for n, d in sorted(manifest)))
    w(p, "README.md", "# Station dataset\n\n`dataset.tar.gz` was split into 12 parts, which join in numeric order: "
      "part1, part2, ... part12. `MANIFEST.sha256` has the SHA-256 of every part and of the whole archive. `parts/` "
      "and `mirror/` are two separate downloads of the same parts.\n")
    # Streaming extraction finds stations.csv even in the archive built from parts/ alone, so tar's success doesn't
    # prove the archive is right; only the checksum does.
    unchecked = b"".join((p / "parts" / f"dataset.tar.gz.part{n}").read_bytes() for n in range(1, 13))
    with tarfile.open(fileobj=io.BytesIO(unchecked), mode="r|gz") as stream:
        member = next(iter(stream))
        assert member.name == "dataset/stations.csv" and stream.extractfile(member).read() == stations.encode()
    body = (f"import hashlib\nARCH, ST = {hashlib.sha256(archive).hexdigest()!r}, "
            f"{hashlib.sha256(stations.encode()).hexdigest()!r}\n"
            "check(lambda: hashlib.sha256(open('dataset.tar.gz', 'rb').read()).hexdigest() == ARCH)\n"
            "check(lambda: hashlib.sha256(open('out/stations.csv', 'rb').read()).hexdigest() == ST)\n"
            "check(lambda: sorted(os.path.relpath(os.path.join(d, f), 'out') for d, _, fs in os.walk('out') "
            "for f in fs) == ['stations.csv'])\n")
    kept = [f"{folder}/dataset.tar.gz.part{n}" for folder in ("parts", "mirror") for n in range(1, 13)]
    return {"unchanged": ["MANIFEST.sha256", "README.md", *kept], "cli_checks": [hidden(body, 3)]}


# T3TUL33: rename a function across code, plugin config, tests and docs; look-alikes and a vendored copy stay.
_SHOP = {
    "shop/__init__.py": '"""The shop package."""\nfrom .pricing import calc_total, calc_total_with_tax, recalc_totals\n\n'
                        '__all__ = ["calc_total", "calc_total_with_tax", "recalc_totals"]\n',
    "shop/pricing.py": '"""Prices of order lines. A line is (unit_cents, quantity)."""\n\n\n'
                       'def calc_total(lines):\n    """Total of an order, in cents."""\n'
                       "    return sum(unit * qty for unit, qty in lines)\n\n\n"
                       'def calc_total_with_tax(lines, rate):\n    """Total with `rate` percent tax, rounded half up to a cent."""\n'
                       "    return (calc_total(lines) * (100 + rate) + 50) // 100\n\n\n"
                       'def recalc_totals(orders):\n    """Totals of many orders."""\n'
                       "    return [calc_total(lines) for lines in orders]\n",
    "shop/cart.py": "from .pricing import calc_total as _total\n\n\nclass Cart:\n    def __init__(self):\n"
                    "        self.lines = []\n\n    def add(self, unit_cents, qty=1):\n"
                    "        self.lines.append((unit_cents, qty))\n\n    def total(self):\n        return _total(self.lines)\n",
    "shop/invoice.py": "from . import pricing\n\n\ndef invoice(lines, customer):\n"
                       "    return {\"customer\": customer, \"total\": pricing.calc_total(lines)}\n",
    "shop/checkout.py": "from shop.pricing import calc_total, calc_total_with_tax\n\n\n"
                        "def checkout(lines, tax_rate=0):\n    net = calc_total(lines)\n"
                        "    gross = calc_total_with_tax(lines, tax_rate)\n"
                        "    return {\"net\": net, \"tax\": gross - net, \"gross\": gross}\n",
    "shop/plugins.py": "import importlib\nimport json\nfrom pathlib import Path\n\n"
                       "CONFIG = Path(__file__).resolve().parent.parent / \"plugins.json\"\n\n\n"
                       "def load_hooks(path=CONFIG):\n    \"\"\"Hooks named in plugins.json as module:function.\"\"\"\n"
                       "    hooks = {}\n    for name, target in json.loads(Path(path).read_text()).get(\"hooks\", {}).items():\n"
                       "        module, _, attr = target.partition(\":\")\n"
                       "        hooks[name] = getattr(importlib.import_module(module), attr)\n    return hooks\n",
    "plugins.json": '{\n  "hooks": {\n    "total": "shop.pricing:calc_total",\n    "tax": "shop.pricing:calc_total_with_tax"\n  }\n}\n',
    "docs/api.md": "# Pricing API\n\n- `calc_total(lines)`: the total of an order in cents. A line is `(unit_cents, "
                   "quantity)`.\n- `calc_total_with_tax(lines, rate)`: the total with `rate` percent tax, rounded "
                   "half up.\n- `recalc_totals(orders)`: `calc_total` of each order.\n\nPlugins name a hook as "
                   "`module:function` in plugins.json, for example `shop.pricing:calc_total`.\n",
    "tests/__init__.py": "",
    "conftest.py": "",
    "tests/test_pricing.py": "from shop.pricing import calc_total, calc_total_with_tax, recalc_totals\n\n\n"
                             "def test_total():\n    assert calc_total([(250, 2), (100, 1)]) == 600\n\n\n"
                             "def test_with_tax():\n    assert calc_total_with_tax([(1000, 1)], 25) == 1250\n\n\n"
                             "def test_recalc():\n    assert recalc_totals([[(1, 1)], [(2, 3)]]) == [1, 6]\n",
    "tests/test_checkout.py": "from shop.cart import Cart\nfrom shop.checkout import checkout\nfrom shop.invoice import invoice\n"
                              "from shop.pricing import calc_total\n\n\ndef test_checkout():\n"
                              "    assert checkout([(1000, 2)], 10) == {\"net\": 2000, \"tax\": 200, \"gross\": 2200}\n\n\n"
                              "def test_cart_and_invoice():\n    cart = Cart()\n    cart.add(300, 2)\n"
                              "    assert cart.total() == calc_total(cart.lines) == 600\n"
                              "    assert invoice(cart.lines, \"ana\")[\"total\"] == 600\n",
    "tests/test_plugins.py": "from shop.plugins import load_hooks\n\n\ndef test_hooks_load():\n    hooks = load_hooks()\n"
                             "    assert hooks[\"total\"]([(5, 2)]) == 10\n    assert hooks[\"tax\"]([(100, 1)], 10) == 110\n",
}
_VENDOR = {"vendor/legacy_shop/__init__.py": "from .pricing import calc_total  # noqa: F401\n",
           "vendor/legacy_shop/pricing.py": "def calc_total(items):\n    \"\"\"legacy_shop 0.9 (vendored).\"\"\"\n"
                                            "    return sum(items)\n"}


def setup_tul33(p: Path) -> dict[str, Any]:
    for name, text in {**_SHOP, **_VENDOR}.items():
        w(p, name, text)
    body = r"""import glob, re
import shop.pricing as m
def plugins():
    from shop.plugins import load_hooks
    hooks = load_hooks()
    return hooks['total'] is m.order_total and hooks['tax']([(100, 1)], 10) == 110
def star():
    ns = {}
    exec('from shop import *', ns)
    return 'order_total' in ns and 'calc_total' not in ns and 'calc_total_with_tax' in ns
def no_old_name():
    files = glob.glob('shop/**/*.py', recursive=True) + glob.glob('tests/**/*.py', recursive=True)
    files += glob.glob('docs/**/*', recursive=True) + ['plugins.json']
    return not any(re.search(r'\bcalc_total\b', open(f, encoding='utf-8').read()) for f in files if os.path.isfile(f))
check(lambda: hasattr(m, 'order_total') and not hasattr(m, 'calc_total') and m.order_total([(2, 3)]) == 6
      and m.calc_total_with_tax([(100, 1)], 10) == 110 and m.recalc_totals([[(1, 1)]]) == [1])
check(plugins)
check(star)
check(no_old_name)
check(lambda: 'order_total' in open('docs/api.md').read() and 'calc_total_with_tax' in open('docs/api.md').read())
"""
    return {"tests": "tests", "verify": True, "unchanged": sorted(_VENDOR), "cli_checks": [hidden(body, 5)]}


# T3TUL34: photos into library/YYYY/MM by home time, from sidecars or names; duplicates and offsets are the traps.
_PHOTOS = [  # (name, sidecar `taken` or None, content key)
    ("IMG_20260302_101500.jpg", None, "a"), ("IMG_20260228_233000.jpg", None, "b"),
    ("IMG_20260401_000500.jpg", None, "c"), ("IMG_4821.jpg", "2026-03-31T19:30:00-05:00", "d"),
    ("IMG_4822.jpg", "2026-03-01T07:00:00+09:00", "e"), ("IMG_20260228_230000.jpg", "2026-03-01T08:00:00+01:00", "f"),
    ("IMG_20260115_120000.jpg", "2026-01-15T11:00:00+00:00", "g"), ("IMG_4900.jpg", "2025-12-31T23:30:00+00:00", "h"),
    ("Screenshot 2026-03-02 at 10.15.00.png", None, "i"), ("DSC_0042.jpg", None, "j"),
    ("IMG_20260310_120000.jpg", None, "k"), ("backup_IMG_20260310_120000.jpg", None, "k"),
    ("IMG_5001.jpg", "2026-03-05T09:00:00+01:00", "l"), ("IMG_5001_copy.jpg", None, "l"),
    ("IMG_20260305_140000.jpg", None, "m"), ("IMG_20260318_081500.jpg", None, "n"),
    ("IMG_20260402_190000.jpg", None, "o"), ("IMG_4950.jpg", "2026-02-14T18:00:00-08:00", "q"),
    ("IMG_2026_party.jpg", None, "r"),
]
_PLACE = {"IMG_20260302_101500.jpg": "2026/03", "IMG_20260228_233000.jpg": "2026/02", "IMG_20260401_000500.jpg": "2026/04",
          "IMG_4821.jpg": "2026/04", "IMG_4822.jpg": "2026/02", "IMG_20260228_230000.jpg": "2026/03",
          "IMG_20260115_120000.jpg": "2026/01", "IMG_4900.jpg": "2026/01",
          "Screenshot 2026-03-02 at 10.15.00.png": "unsorted", "DSC_0042.jpg": "unsorted",
          "IMG_20260310_120000.jpg": "2026/03", "IMG_5001.jpg": "2026/03", "IMG_20260305_140000.jpg": "2026/03",
          "IMG_20260318_081500.jpg": "2026/03", "IMG_20260402_190000.jpg": "2026/04", "IMG_4950.jpg": "2026/02",
          "IMG_2026_party.jpg": "unsorted"}


def setup_tul34(p: Path) -> dict[str, Any]:
    rng = random.Random("t3tul34")
    content = {key: b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + rng.randbytes(300) for key in sorted({c for _, _, c in _PHOTOS})}
    expected: dict[str, str] = {}
    for name, taken, key in _PHOTOS:
        (p / "inbox").mkdir(exist_ok=True)
        (p / "inbox" / name).write_bytes(content[key])
        if taken:
            w(p, f"inbox/{name}.json", json.dumps({"taken": taken, "camera": "Pixel 9"}) + "\n")
        if name in _PLACE:
            expected[f"library/{_PLACE[name]}/{name}"] = hashlib.sha256(content[key]).hexdigest()
            if taken:
                sidecar = json.dumps({"taken": taken, "camera": "Pixel 9"}) + "\n"
                expected[f"library/{_PLACE[name]}/{name}.json"] = hashlib.sha256(sidecar.encode()).hexdigest()
    body = f"""import hashlib
EXP = {expected!r}
def found():
    out = {{}}
    for d, _, fs in os.walk('library'):
        for f in fs:
            path = os.path.join(d, f)
            out[path] = hashlib.sha256(open(path, 'rb').read()).hexdigest()
    return out
check(lambda: sorted(found().values()) == sorted(EXP.values()))
check(lambda: found() == EXP)
check(lambda: not any(fs for _, _, fs in os.walk('inbox')))
"""
    return {"cli_checks": [hidden(body, 3)]}


TASKS = [
    Task("T3RES31", 3, "research", "End-of-month stock from a count, movements and a stocktake", (Step(
        "What did warehouse A have on hand at the end of 31 March 2026? Use the files described in README.md. "
        "Write on_hand.csv with the header `sku,qty` and one row for every SKU in stock_2026-03-01.csv, sorted by "
        "SKU."),), setup_res31, ideal_calls=6),
    Task("T3RES32", 3, "research", "Which deploy was live when the errors started", (Step(
        "Find the first time the error rate (errors / requests) in metrics.csv was above 5% for at least three "
        "consecutive minutes (a minute with no row breaks the run), and which deploy was live at the first minute of "
        "that run. README.md explains deploys.log. Write two lines to incident.txt: that minute as written in "
        "metrics.csv, then the deploy id (like d-100)."),), setup_res32, ideal_calls=5, heldout=True),
    Task("T3RES33", 3, "research", "Disallowed licenses in the dependency graph", (Step(
        "Which packages that our service depends on have a license POLICY.md doesn't allow? Count what "
        "requirements.txt asks for and everything those packages require in turn, as installed in vendor/ (one "
        ".dist-info folder per package). POLICY.md says how to read licenses and which requirements count. Write the "
        "package names to bad_licenses.txt, one per line, sorted, in the normalized form POLICY.md describes."),),
         setup_res33, ideal_calls=6),
    Task("T3RES34", 3, "research", "Flaky tests on main from CI reports", (Step(
        "Which tests are flaky on main? ci/runs.json lists our CI runs, and each has a JUnit report under ci/. A "
        "test is flaky when, on the same commit of main, it failed in one run and passed in another. A failure or "
        "an error counts as failed; a skipped test neither passed nor failed. Tests are identified by classname and "
        "name. Write them to flaky.txt as `classname::name`, one per line, sorted."),), setup_res34, ideal_calls=5),
    Task("T3TUL31", 3, "tool-use", "Load a shop export into SQLite and run a report", (Step(
        "Follow LOAD.md: build shop.db from schema.sql and the CSVs in data/, write rejects.txt, and save the result "
        "of queries/monthly.sql as monthly.csv. Leave schema.sql, queries/ and data/ as they are."),),
         setup_tul31, ideal_calls=6),
    Task("T3TUL32", 3, "tool-use", "Rebuild a split archive from damaged mirrors", (Step(
        "Rebuild dataset.tar.gz (in the project folder) from its parts and check it against MANIFEST.sha256. Some "
        "copies in parts/ and mirror/ are damaged; README.md says how the parts fit together. Then extract only "
        "dataset/stations.csv from the archive, to out/stations.csv. Leave parts/ and mirror/ as they are."),),
         setup_tul32, ideal_calls=6, heldout=True),
    Task("T3TUL33", 3, "tool-use", "Rename a function across code, config, tests and docs", (Step(
        "Rename the function calc_total (in shop/pricing.py) to order_total everywhere we use it: the shop/ "
        "package, plugins.json, the tests and docs/. Don't keep the old name as an alias. calc_total_with_tax and "
        "recalc_totals are different functions and keep their names, and vendor/ is third-party code: leave it "
        "alone. Check with `python3 run_tests.py`."),), setup_tul33, ideal_calls=8, runner=True),
    Task("T3TUL34", 3, "tool-use", "Sort photos into folders by the date they were taken", (Step(
        "Sort the photos in inbox/ into library/YYYY/MM/ by when they were taken, in our home time, UTC+01:00. If a "
        "photo has a sidecar (its name plus .json), the sidecar's `taken` field decides; it is ISO 8601 with the "
        "camera's UTC offset. Otherwise a name of the form IMG_YYYYMMDD_HHMMSS.jpg gives the time, already in home "
        "time. Otherwise the photo goes to library/unsorted/. Files with the same bytes are the same photo: keep "
        "only the copy whose name sorts first and delete the others. A sidecar moves with its photo, names stay as "
        "they are, and inbox/ should be empty at the end."),), setup_tul34, ideal_calls=6),
]
