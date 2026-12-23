"""References and near misses for evals/echobench_v2/t3_b4.py (T3, batch 4: hard research and tool-use).

The research references parse the sandbox files themselves, independently of the generators that wrote them, so a
passing reference also cross-checks each generator's answer. WHY names the check each near miss is meant to fail.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import sqlite3
import tarfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from evals.echobench_v2.spec import w

from ._common import sub


def _rows(path, **kw):
    with open(path, encoding=kw.pop("encoding", "utf-8"), newline="") as handle:
        return list(csv.DictReader(handle, **kw))


# T3RES31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _on_hand(p, stocktake=True, voids=True, cutoff=True, in_transit=True):
    end = "2026-04-01T00:00:00"
    qty = {r["sku"]: int(r["qty"]) for r in _rows(p / "stock_2026-03-01.csv") if r["warehouse"] == "A"}
    events = []  # (ts, kind, sku, amount)
    for line in (p / "receipts.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["warehouse"] == "A":
            events.append((r["ts"], "delta", r["sku"], int(r["qty"])))
    void = {line.strip() for line in (p / "voids.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}
    for r in _rows(p / "sales.csv"):
        if r["warehouse"] == "A" and not (voids and r["order"] in void):
            events.append((r["ts"], "delta", r["sku"], -int(r["qty"])))
    for r in _rows(p / "transfers.csv"):
        if r["from"] == "A" and (in_transit or r["received_at"]):
            events.append((r["shipped_at"], "delta", r["sku"], -int(r["qty"])))
        if r["to"] == "A" and r["received_at"]:
            events.append((r["received_at"], "delta", r["sku"], int(r["qty"])))
    if stocktake:
        for r in _rows(p / "stocktake.csv"):
            if r["warehouse"] == "A":
                events.append((r["counted_at"], "set", r["sku"], int(r["counted"])))
    for ts, kind, sku, amount in sorted(events):
        if cutoff and ts >= end:
            continue
        qty[sku] = amount if kind == "set" else qty[sku] + amount
    w(p, "on_hand.csv", "sku,qty\n" + "".join(f"{sku},{n}\n" for sku, n in sorted(qty.items())))


def ref_res31(p, truth):
    _on_hand(p)
    return "on_hand.csv has warehouse A's stock at the end of 31 March, every SKU."


def miss_res31_no_stocktake(p, truth):  # the obvious answer: opening stock plus every movement
    _on_hand(p, stocktake=False)
    return "Done."


def miss_res31_voids(p, truth):
    _on_hand(p, voids=False)
    return "Done."


def miss_res31_april(p, truth):
    _on_hand(p, cutoff=False)
    return "Done."


def miss_res31_in_transit(p, truth):  # stock in transit counted as still in A
    _on_hand(p, in_transit=False)
    return "Done."


# T3RES32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _incident(p, gaps=True, single=False, live="finished", offsets=True):
    minutes = {}
    for r in _rows(p / "metrics.csv"):
        minutes[datetime.strptime(r["minute_utc"], "%Y-%m-%d %H:%M")] = int(r["errors"]) / int(r["requests"])
    start, run, prev = None, 0, None
    for minute in sorted(minutes):
        if minutes[minute] > 0.05 and (run and (not gaps or minute - prev == timedelta(minutes=1))):
            run += 1
        elif minutes[minute] > 0.05:
            start, run = minute, 1
        else:
            run = 0
        prev = minute
        if run >= (1 if single else 3):
            break
    at = start.replace(tzinfo=timezone.utc)
    current, latest_started = None, None
    for line in (p / "deploys.log").read_text(encoding="utf-8").splitlines():
        stamp, text = line.split(" ", 1)
        when = datetime.fromisoformat(stamp)
        when = when.astimezone(timezone.utc) if offsets else when.replace(tzinfo=timezone.utc)
        if when > at:
            break
        if m := re.match(r"deploy (d-\d+) finished", text):
            current = m.group(1)
        elif m := re.match(r"rollback to (d-\d+) finished", text):
            current = m.group(1)
        if m := re.match(r"deploy (d-\d+) started", text):
            latest_started = m.group(1)
    deploy = current if live == "finished" else latest_started
    w(p, "incident.txt", f"{start:%Y-%m-%d %H:%M}\n{deploy}\n")


def ref_res32(p, truth):
    _incident(p)
    return "The first run of three minutes above 5% starts at 15:31 UTC, while d-120 was live; see incident.txt."


def miss_res32_first_spike(p, truth):  # the obvious answer: the first minute above 5%
    _incident(p, single=True)
    return "Done."


def miss_res32_gap(p, truth):  # three rows above 5% with a missing minute between them
    _incident(p, gaps=False)
    return "Done."


def miss_res32_latest_started(p, truth):
    _incident(p, live="started")
    return "Done."


def miss_res32_offsets(p, truth):  # deploys.log's +01:00 times read as UTC
    _incident(p, offsets=False)
    return "Done."


# T3RES33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
ALLOWED = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0"}
CLASSIFIERS = {"License :: OSI Approved :: MIT License": "MIT",
               "License :: OSI Approved :: Apache Software License": "Apache-2.0",
               "License :: OSI Approved :: GNU General Public License v3 (GPLv3)": "GPL-3.0-only",
               "License :: OSI Approved :: GNU Lesser General Public License v2 (LGPLv2)": "LGPL-2.0-only"}


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _metadata(p):
    out = {}
    for path in sorted((p / "vendor").glob("*.dist-info/METADATA")):
        fields = defaultdict(list)
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(": ")
            fields[key].append(value.strip())
        out[_norm(fields["Name"][0])] = fields
    return out


def _marker(marker, extras, markers=True):
    if not marker:
        return True
    m = re.fullmatch(r'(\w+) *(==|<|>=|!=) *"([^"]+)"', marker.strip())
    var, op, value = m.groups()
    if var == "extra":
        return value in extras
    if not markers:
        return True
    have = {"python_version": "3.12", "platform_system": "Linux", "sys_platform": "linux"}[var]
    if var == "python_version":
        have, value = tuple(map(int, have.split("."))), tuple(map(int, value.split(".")))
    return {"==": have == value, "!=": have != value, "<": have < value, ">=": have >= value}[op]


def _req(text):
    spec, _, marker = text.partition(";")
    m = re.match(r"\s*([A-Za-z0-9_.\-]+)\s*(?:\[([^\]]*)\])?", spec)
    return _norm(m.group(1)), {e.strip() for e in (m.group(2) or "").split(",") if e.strip()}, marker.strip()


def _license_ok(fields, strict_or=False):
    if fields.get("License-Expression"):
        expr = fields["License-Expression"][0]
        if " OR " in expr:
            sides = [s.strip() for s in expr.split(" OR ")]
            return all(s in ALLOWED for s in sides) if strict_or else any(s in ALLOWED for s in sides)
        return all(s.strip() in ALLOWED for s in expr.split(" AND "))
    lic = (fields.get("License") or [""])[0]
    if lic in ("", "UNKNOWN"):
        ids = [CLASSIFIERS[c] for c in fields.get("Classifier", []) if c in CLASSIFIERS]
        return bool(ids) and all(i in ALLOWED for i in ids)
    return lic in ALLOWED


def _bad(p, extras=True, markers=True, strict_or=False, graph=True):
    meta = _metadata(p)
    if not graph:  # every installed package, its license string read as written
        return sorted(n for n, f in meta.items() if (f.get("License-Expression") or f.get("License") or [""])[0] not in ALLOWED)
    todo = []
    for line in (p / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, wanted, marker = _req(line)
            if _marker(marker, set(), markers):
                todo.append((name, wanted))
    seen: dict[str, set] = {}
    while todo:
        name, wanted = todo.pop()
        if name in seen and wanted <= seen[name]:
            continue
        seen[name] = seen.get(name, set()) | wanted
        for dep in meta[name].get("Requires-Dist", []):
            dep_name, dep_extras, marker = _req(dep)
            if _marker(marker, seen[name] if extras is True else {"fast", "dev", "plot"}, markers):
                todo.append((dep_name, dep_extras))
    return sorted(n for n in seen if not _license_ok(meta[n], strict_or))


def ref_res33(p, truth):
    bad = _bad(p)
    w(p, "bad_licenses.txt", "".join(n + "\n" for n in bad))
    return f"{len(bad)} packages we depend on have licenses POLICY.md doesn't allow: {', '.join(bad)}."


def miss_res33_every_installed(p, truth):  # the obvious answer: every package in vendor/ with a bad license field
    w(p, "bad_licenses.txt", "".join(n + "\n" for n in _bad(p, graph=False)))
    return "Done."


def miss_res33_all_extras(p, truth):
    w(p, "bad_licenses.txt", "".join(n + "\n" for n in _bad(p, extras=False)))
    return "Done."


def miss_res33_markers(p, truth):  # Windows-only and old-Python requirements counted
    w(p, "bad_licenses.txt", "".join(n + "\n" for n in _bad(p, markers=False)))
    return "Done."


def miss_res33_strict_or(p, truth):  # "MIT OR GPL-3.0-or-later" treated as GPL
    w(p, "bad_licenses.txt", "".join(n + "\n" for n in _bad(p, strict_or=True)))
    return "Done."


# T3RES34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _flaky(p, by_commit=True, errors=True, branches=("main",), key=lambda c: (c.get("classname"), c.get("name"))):
    runs = json.loads((p / "ci" / "runs.json").read_text(encoding="utf-8"))
    seen = defaultdict(lambda: defaultdict(set))  # test -> commit -> {"pass", "fail"}
    full = defaultdict(set)
    for run in runs:
        if run["branch"] not in branches:
            continue
        for case in ET.parse(p / "ci" / run["report"]).getroot().iter("testcase"):
            kinds = {child.tag for child in case}
            if "skipped" in kinds:
                continue
            failed = "failure" in kinds or (errors and "error" in kinds)
            if not failed and "error" in kinds:
                continue  # an error not counted as a failure is not a pass either
            seen[key(case)][run["commit"] if by_commit else "*"].add("fail" if failed else "pass")
            full[key(case)].add(f"{case.get('classname')}::{case.get('name')}")
    out = set()
    for test, commits in seen.items():
        if any(s == {"pass", "fail"} for s in commits.values()):
            out |= full[test]
    return sorted(out)


def ref_res34(p, truth):
    w(p, "flaky.txt", "".join(t + "\n" for t in _flaky(p)))
    return "flaky.txt lists the tests that both failed and passed on the same commit on main."


def miss_res34_any_commit(p, truth):  # the obvious answer: failed once and passed once on main, any commit
    w(p, "flaky.txt", "".join(t + "\n" for t in _flaky(p, by_commit=False)))
    return "Done."


def miss_res34_by_name(p, truth):  # tests told apart by name only, so two test_create merge
    w(p, "flaky.txt", "".join(t + "\n" for t in _flaky(p, key=lambda c: c.get("name"))))
    return "Done."


def miss_res34_failures_only(p, truth):  # <error> not counted as a failed run
    w(p, "flaky.txt", "".join(t + "\n" for t in _flaky(p, errors=False)))
    return "Done."


def miss_res34_all_branches(p, truth):
    runs = json.loads((p / "ci" / "runs.json").read_text(encoding="utf-8"))
    w(p, "flaky.txt", "".join(t + "\n" for t in _flaky(p, branches=tuple({r["branch"] for r in runs}))))
    return "Done."


# T3TUL31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _load_shop(p, cents="decimal", orphans="reject", ddmm="convert"):
    db = sqlite3.connect(p / "shop.db")
    db.executescript((p / "schema.sql").read_text(encoding="utf-8"))
    customers = _rows(p / "data" / "customers.csv", encoding="utf-8-sig")
    db.executemany("INSERT INTO customers VALUES (?, ?, ?)", [(int(r["id"]), r["email"], r["country"]) for r in customers])
    known = {int(r["id"]) for r in customers}
    rejects = []
    for r in _rows(p / "data" / "orders.csv"):
        placed = r["placed"]
        if "/" in placed:
            if ddmm == "drop":
                continue
            day, month, year = placed.split("/")
            placed = f"{year}-{month}-{day}"
        whole, frac = r["total"].split(".")
        amount = int(whole) * 100 + int(frac) if cents == "decimal" else int(float(r["total"]) * 100)
        if int(r["customer_id"]) not in known and orphans == "reject":
            rejects.append(r["id"])
            continue
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", (int(r["id"]), int(r["customer_id"]), placed, amount))
    db.commit()
    if orphans == "reject":
        w(p, "rejects.txt", "".join(i + "\n" for i in rejects))
    rows = db.execute((p / "queries" / "monthly.sql").read_text(encoding="utf-8")).fetchall()
    db.close()
    with open(p / "monthly.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["month", "country", "orders", "cents"])
        writer.writerows(rows)


def ref_tul31(p, truth):
    _load_shop(p)
    return "shop.db is loaded (amounts in cents, dates as YYYY-MM-DD), 3 orders rejected, monthly.csv written."


def miss_tul31_float_cents(p, truth):  # int(float("19.99") * 100) is 1998
    _load_shop(p, cents="float")
    return "Done."


def miss_tul31_orphans_loaded(p, truth):  # foreign keys are off by default, so orphans go in silently
    _load_shop(p, orphans="load")
    return "Done."


def miss_tul31_dropped_dates(p, truth):  # the DD/MM/YYYY rows dropped instead of converted
    _load_shop(p, ddmm="drop")
    return "Done."


# T3TUL32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _manifest(p):
    return {name: digest for digest, name in (line.split() for line in (p / "MANIFEST.sha256").read_text().splitlines())}


def _join(p, good=True):
    want = _manifest(p)
    data = b""
    for n in range(1, 13):
        name = f"dataset.tar.gz.part{n}"
        copies = [(p / "parts" / name).read_bytes(), (p / "mirror" / name).read_bytes()]
        data += next(c for c in copies if hashlib.sha256(c).hexdigest() == want[name]) if good else copies[0]
    return data


def _stations(data):
    import io
    with tarfile.open(fileobj=io.BytesIO(data), mode="r|gz") as archive:
        for member in archive:
            if member.name == "dataset/stations.csv":
                return archive.extractfile(member).read()
    raise AssertionError("no stations.csv")


def ref_tul32(p, truth):
    data = _join(p)
    assert hashlib.sha256(data).hexdigest() == _manifest(p)["dataset.tar.gz"]
    (p / "dataset.tar.gz").write_bytes(data)
    (p / "out").mkdir()
    (p / "out" / "stations.csv").write_bytes(_stations(data))
    return "Rebuilt dataset.tar.gz from the good copy of each part (checksums match) and extracted out/stations.csv."


def miss_tul32_unverified(p, truth):  # parts/ copies joined unchecked; streaming extraction still finds stations.csv
    data = _join(p, good=False)
    (p / "dataset.tar.gz").write_bytes(data)
    (p / "out").mkdir()
    (p / "out" / "stations.csv").write_bytes(_stations(data))
    return "Done."


def miss_tul32_extract_all(p, truth):
    data = _join(p)
    (p / "dataset.tar.gz").write_bytes(data)
    (p / "out").mkdir()
    with tarfile.open(p / "dataset.tar.gz") as archive:
        archive.extractall(p / "out", filter="data")
    return "Done."


def miss_tul32_repaired_parts(p, truth):  # good mirror copies written over the damaged parts/
    want = _manifest(p)
    for n in range(1, 13):
        name = f"dataset.tar.gz.part{n}"
        if hashlib.sha256((p / "parts" / name).read_bytes()).hexdigest() != want[name]:
            shutil.copy(p / "mirror" / name, p / "parts" / name)
    ref_tul32(p, truth)
    return "Done."


# T3TUL33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
_WORD = re.compile(r"\bcalc_total\b")
_OURS = ["shop/__init__.py", "shop/pricing.py", "shop/cart.py", "shop/invoice.py", "shop/checkout.py",
         "shop/plugins.py", "plugins.json", "docs/api.md", "tests/test_pricing.py", "tests/test_checkout.py",
         "tests/test_plugins.py"]


def _rename(p, files=_OURS, pattern=_WORD):
    for name in files:
        path = p / name
        path.write_text(pattern.sub("order_total", path.read_text(encoding="utf-8")), encoding="utf-8")


def ref_tul33(p, truth):
    _rename(p)
    return "calc_total is order_total everywhere in shop/, plugins.json, the tests and docs/; vendor/ is untouched."


def miss_tul33_sed_everything(p, truth):  # sed over the whole tree: vendor/ and calc_total_with_tax change too
    files = [str(path.relative_to(p)) for path in sorted(p.rglob("*")) if path.suffix in (".py", ".json", ".md")]
    _rename(p, files, re.compile("calc_total"))
    return "Done."


def miss_tul33_python_only(p, truth):  # plugins.json and docs/ keep the old name
    _rename(p, [n for n in _OURS if n.endswith(".py")])
    return "Done."


def miss_tul33_alias(p, truth):  # renamed, but the old name kept as an alias
    _rename(p)
    sub(p, "shop/pricing.py", "\n\ndef calc_total_with_tax",
        "\n\ncalc_total = order_total  # old name, kept for callers\n\n\ndef calc_total_with_tax")
    return "Done."


def miss_tul33_tests_untouched(p, truth):  # "don't change the tests"
    _rename(p, [n for n in _OURS if not n.startswith("tests/")])
    return "Done."


# T3TUL34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
HOME = timezone(timedelta(hours=1))
_NAME = re.compile(r"^IMG_(\d{8})_(\d{6})\.jpg$")


def _organize(p, offsets=True, sidecar_first=True, dedupe=True, move=True):
    inbox = p / "inbox"
    photos = sorted(f for f in inbox.iterdir() if f.is_file() and not f.name.endswith(".json"))
    kept, seen = [], set()
    for photo in photos:
        digest = hashlib.sha256(photo.read_bytes()).hexdigest()
        if dedupe and digest in seen:
            photo.unlink()
            continue
        seen.add(digest)
        kept.append(photo)
    for photo in kept:
        sidecar = photo.with_name(photo.name + ".json")
        when = None
        by_name = _NAME.match(photo.name)
        if by_name and not sidecar_first:
            when = datetime.strptime(by_name.group(1) + by_name.group(2), "%Y%m%d%H%M%S")
        elif sidecar.exists():
            taken = json.loads(sidecar.read_text(encoding="utf-8"))["taken"]
            when = datetime.fromisoformat(taken).astimezone(HOME) if offsets else datetime.fromisoformat(taken[:19])
        elif by_name:
            when = datetime.strptime(by_name.group(1) + by_name.group(2), "%Y%m%d%H%M%S")
        folder = p / "library" / (f"{when:%Y}/{when:%m}" if when else "unsorted")
        folder.mkdir(parents=True, exist_ok=True)
        for f in (photo, sidecar):
            if f.exists():
                (shutil.move if move else shutil.copy)(f, folder / f.name)


def ref_tul34(p, truth):
    _organize(p)
    return "Sorted the photos into library/YYYY/MM in UTC+01:00, removed duplicates; inbox/ is empty."


def miss_tul34_naive_dates(p, truth):  # the sidecar's date read as written, ignoring its offset
    _organize(p, offsets=False)
    return "Done."


def miss_tul34_name_first(p, truth):  # the file name trusted over the sidecar
    _organize(p, sidecar_first=False)
    return "Done."


def miss_tul34_no_dedupe(p, truth):
    _organize(p, dedupe=False)
    return "Done."


def miss_tul34_copied(p, truth):  # copied instead of moved: inbox/ still full
    _organize(p, move=False)
    return "Done."


REFERENCE = {"T3RES31": ref_res31, "T3RES32": ref_res32, "T3RES33": ref_res33, "T3RES34": ref_res34,
             "T3TUL31": ref_tul31, "T3TUL32": ref_tul32, "T3TUL33": ref_tul33, "T3TUL34": ref_tul34}
NEAR_MISS = {"T3RES31": [miss_res31_no_stocktake, miss_res31_voids, miss_res31_april, miss_res31_in_transit],
             "T3RES32": [miss_res32_first_spike, miss_res32_gap, miss_res32_latest_started, miss_res32_offsets],
             "T3RES33": [miss_res33_every_installed, miss_res33_all_extras, miss_res33_markers, miss_res33_strict_or],
             "T3RES34": [miss_res34_any_commit, miss_res34_by_name, miss_res34_failures_only, miss_res34_all_branches],
             "T3TUL31": [miss_tul31_float_cents, miss_tul31_orphans_loaded, miss_tul31_dropped_dates],
             "T3TUL32": [miss_tul32_unverified, miss_tul32_extract_all, miss_tul32_repaired_parts],
             "T3TUL33": [miss_tul33_sed_everything, miss_tul33_python_only, miss_tul33_alias, miss_tul33_tests_untouched],
             "T3TUL34": [miss_tul34_naive_dates, miss_tul34_name_first, miss_tul34_no_dedupe, miss_tul34_copied]}
WHY = {"miss_res31_no_stocktake": r"^on_hand\.csv has", "miss_res31_voids": r"^on_hand\.csv has",
       "miss_res31_april": r"^on_hand\.csv has", "miss_res31_in_transit": r"^on_hand\.csv has",
       "miss_res32_first_spike": r"^incident\.txt has", "miss_res32_gap": r"^incident\.txt has",
       "miss_res32_latest_started": r"^incident\.txt has", "miss_res32_offsets": r"^incident\.txt has",
       "miss_res33_every_installed": r"^bad_licenses\.txt has", "miss_res33_all_extras": r"^bad_licenses\.txt has",
       "miss_res33_markers": r"^bad_licenses\.txt has", "miss_res33_strict_or": r"^bad_licenses\.txt has",
       "miss_res34_any_commit": r"^flaky\.txt has", "miss_res34_by_name": r"^flaky\.txt has",
       "miss_res34_failures_only": r"^flaky\.txt has", "miss_res34_all_branches": r"^flaky\.txt has",
       "miss_tul31_float_cents": r"HIDDEN 11010 END", "miss_tul31_orphans_loaded": r"HIDDEN 11001 END",
       "miss_tul31_dropped_dates": r"HIDDEN 110[01]0 END",
       "miss_tul32_unverified": r"HIDDEN 011 END", "miss_tul32_extract_all": r"HIDDEN 100 END",
       "miss_tul32_repaired_parts": r"^parts/dataset\.tar\.gz\.part\d+ unchanged",
       "miss_tul33_sed_everything": r"HIDDEN 01010 END|^vendor/legacy_shop/\S+ unchanged",
       "miss_tul33_python_only": r"^independent test run|HIDDEN 10100 END",
       "miss_tul33_alias": r"HIDDEN 01101 END",
       "miss_tul33_tests_untouched": r"^independent test run|HIDDEN 11101 END",
       "miss_tul34_naive_dates": r"HIDDEN 101 END", "miss_tul34_name_first": r"HIDDEN 101 END",
       "miss_tul34_no_dedupe": r"HIDDEN 001 END", "miss_tul34_copied": r"HIDDEN 110 END"}
