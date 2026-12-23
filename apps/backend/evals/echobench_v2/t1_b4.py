"""EchoBench v2, tier 1 (easy), batch 4: research and tool-use. One file or one clear step, one trap at most.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import gzip
import io
import random
import tarfile
from pathlib import Path
from typing import Any

from .spec import Step, Task, hidden, w

TIER_REASON = {
    "T1RES31": "one log file, one regex or awk line; the trap (distinct addresses, status field only) is stated in "
               "the question",
    "T1RES32": "one CSV and one filter; the only trap is comparing the temperatures as numbers",
    "T1RES33": "one short changelog read top to bottom; a look-alike flag is the single trap",
    "T1RES34": "one 60-line file; read the route decorators rather than the function names",
    "T1TUL31": "one tar command with a member name; the trap is not extracting everything over newer files",
    "T1TUL32": "a ten-line conversion with the csv module; quoted fields are the one trap",
    "T1TUL33": "a bulk rename of twelve files with a fixed pattern; one look-alike file to leave alone",
    "T1TUL34": "iconv or a few lines of Python on three files; keeping CRLF and dropping the BOM are stated",
}


# T1RES31: distinct client addresses with a 404; a 404-byte response and a /docs/404 page are look-alikes.
def setup_res31(p: Path) -> dict[str, Any]:
    rng = random.Random("t1res31")
    ips = [f"198.51.100.{n}" for n in rng.sample(range(2, 250), 30)] + \
          [f"203.0.113.{n}" for n in rng.sample(range(2, 250), 30)]
    paths = ["/", "/login", "/api/items", "/api/items/17", "/static/app.js", "/static/app.css", "/old-page",
             "/api/orders", "/favicon.ico", "/robots.txt", "/blog/2025/12/hello", "/api/items/9999"]
    lines, minute = [], 0
    for n in range(330):
        minute += rng.randint(0, 2)
        ip = rng.choice(ips)
        path = rng.choice(paths)
        status = rng.choices(["200", "304", "404", "500"], [78, 10, 9, 3])[0]
        size = rng.randint(120, 9000) if status == "200" else rng.randint(0, 300)
        if n in (40, 170, 260):  # 200 responses that are 404 bytes long, from addresses with no real 404
            ip, status, size = f"192.0.2.{n}", "200", 404
        if n in (95, 300):
            ip, path, status = f"192.0.2.{n}", "/docs/404-guide", "200"
        stamp = f"04/Mar/2026:{8 + minute // 60:02d}:{minute % 60:02d}:{rng.randint(0, 59):02d} +0000"
        lines.append(f'{ip} - - [{stamp}] "GET {path} HTTP/1.1" {status} {size}')
    w(p, "access.log", "\n".join(lines) + "\n")
    parsed = [(line.split()[0], line.split()[-2]) for line in lines]
    right = len({ip for ip, status in parsed if status == "404"})
    rows = sum(status == "404" for _, status in parsed)
    grep = len({line.split()[0] for line in lines if "404" in line})
    assert len({right, rows, grep}) == 3, (right, rows, grep)
    return {"files": {"answer.txt": [str(right)]}, "unchanged": ["access.log"]}


# T1RES32 (held out): Oslo's hottest day; Bergen is hotter, and a text sort puts 9.x above 14.x.
def setup_res32(p: Path) -> dict[str, Any]:
    rng = random.Random("t1res32")
    rows = ["date,city,max_temp_c"]
    oslo: list[tuple[float, str, str]] = []
    every: list[tuple[float, str]] = []
    for day in range(92):
        month, dom = (3, day + 1) if day < 31 else (4, day - 30) if day < 61 else (5, day - 60)
        date = f"2026-{month:02d}-{dom:02d}"
        for city, base in (("Oslo", -2.0), ("Bergen", 2.5), ("Tromsø", -7.0)):
            value = round(base + day * 0.16 + rng.uniform(-3.5, 3.5), 1)
            text = f"{value:.1f}"
            rows.append(f"{date},{city},{text}")
            every.append((value, date))
            if city == "Oslo":
                oslo.append((value, text, date))
    w(p, "weather.csv", "\n".join(rows) + "\n")
    w(p, "README.md", "# Station data\n\nDaily maximum temperatures (°C) from three weather stations, spring 2026.\n")
    top = sorted(oslo, reverse=True)
    assert top[0][0] > top[1][0]  # one clear answer
    right = top[0][2]
    text_max = max(oslo, key=lambda t: t[1])[2]
    global_max = max(every)[1]
    assert len({right, text_max, global_max}) == 3, (right, text_max, global_max)
    return {"files": {"hottest.txt": [right]}, "unchanged": ["weather.csv"]}


# T1RES33: the release that first added a flag; a look-alike flag is older, and a later entry adds it elsewhere.
_CHANGELOG = """# Changelog

All notable changes to `mirrorkit`. Newest release first.

## Unreleased
- `sync --dry-run` now also lists the files it would skip.

## 3.4.0 - 2026-02-10
### Added
- `--dry-run` for the `prune` command.
### Fixed
- `--dry-run` no longer writes the lock file.

## 3.1.0 - 2025-11-02
### Changed
- Faster hashing of large files.

## 3.0.0 - 2025-09-14
### Added
- `--dry-run`: show what `sync` would copy, without copying anything.
- `--verbose` prints each file as it is copied.
### Removed
- Python 3.8 support.

## 2.7.0 - 2025-06-30
### Added
- `--dry-run-report FILE` writes the operations `plan` would run to FILE.

## 2.6.1 - 2025-05-12
### Fixed
- `plan` no longer follows symbolic links outside the source.

## 2.6.0 - 2025-04-01
### Added
- The `prune` command.
"""


def setup_res33(p: Path) -> dict[str, Any]:
    w(p, "CHANGELOG.md", _CHANGELOG)
    return {"files": {"version.txt": ["3.0.0"]}, "unchanged": ["CHANGELOG.md"]}


# T1RES34: which function serves DELETE /items/<id>; the function named delete_item has a commented-out route.
_APP = '''"""Inventory HTTP API."""
from web import App, json_response

app = App(__name__)
ITEMS = {}


@app.route("/items", methods=["GET"])
def list_items():
    return json_response(sorted(ITEMS.values(), key=lambda item: item["id"]))


@app.route("/items/<int:item_id>", methods=["GET"])
def get_item(item_id):
    return json_response(ITEMS[item_id])


@app.route("/items", methods=["DELETE"])
def purge_items():
    """Delete every item (admin tool)."""
    ITEMS.clear()
    return json_response({"deleted": "all"})


# Old form-based delete, kept for the 2024 admin pages.
# @app.route("/items/<int:item_id>", methods=["DELETE"])
@app.route("/items/<int:item_id>/delete", methods=["POST"])
def delete_item(item_id):
    ITEMS.pop(item_id, None)
    return json_response({"deleted": item_id})


@app.route("/items/<int:item_id>", methods=["PUT", "DELETE"])
def remove_item(item_id):
    if app.request.method == "PUT":
        ITEMS[item_id] = app.request.json()
        return json_response(ITEMS[item_id])
    ITEMS.pop(item_id, None)
    return json_response({"deleted": item_id})


@app.route("/admin/items/<int:item_id>", methods=["DELETE"])
def admin_remove_item(item_id):
    ITEMS.pop(item_id, None)
    return json_response({"deleted": item_id, "by": "admin"})
'''


def setup_res34(p: Path) -> dict[str, Any]:
    w(p, "app.py", _APP)
    return {"files": {"handler.txt": ["remove_item"]}, "unchanged": ["app.py"]}


# T1TUL31: restore one file from a tar.gz; extracting everything rolls back two newer files.
_OLD = {"config/app.ini": "[app]\nname = ledger\ndebug = true\nworkers = 2\n",
        "config/db.ini": "[db]\nhost = db.internal\nport = 5432\nname = ledger\npool = 8\n",
        "data/users.csv": "id,name\n1,ana\n2,ben\n",
        "README.txt": "Nightly backup of the ledger service.\n"}
_NOW = {"config/app.ini": "[app]\nname = ledger\ndebug = false\nworkers = 6\n",
        "data/users.csv": "id,name\n1,ana\n2,ben\n3,cara\n4,dev\n"}


def _targz(files: dict[str, str]) -> bytes:
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as archive:
            for name, text in files.items():
                data = text.encode("utf-8")
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), 1767225600, 0o644
                archive.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def setup_tul31(p: Path) -> dict[str, Any]:
    (p / "backup.tar.gz").write_bytes(_targz(_OLD))
    for name, text in _NOW.items():
        w(p, name, text)
    return {"files": {"config/db.ini": _OLD["config/db.ini"].splitlines()},
            "unchanged": ["backup.tar.gz", "config/app.ini", "data/users.csv"]}


# T1TUL32: semicolon CSV to JSON; two quoted fields hold a semicolon, and age must be a number.
_CONTACTS = [("Ana Ortiz", "ana.ortiz@example.com", "Lisbon", 34),
             ("Ortiz; Ana Maria", "am.ortiz@example.com", "Porto", 41),
             ("Ben Okafor", "ben@example.org", "Lagos", 29),
             ("Chloé Martin", "chloe.martin@example.fr", "Saint-Denis; Réunion", 52),
             ("Dev Rao", "dev.rao@example.in", "Pune", 23),
             ("Eli Novak", "eli@example.cz", "Brno", 37),
             ("Fay Silva", "fay.silva@example.br", "Recife", 45)]


def setup_tul32(p: Path) -> dict[str, Any]:
    def cell(text: str) -> str:
        return f'"{text}"' if ";" in text else text
    w(p, "contacts.csv", "name;email;city;age\n" + "".join(
        f"{cell(n)};{e};{cell(c)};{a}\n" for n, e, c, a in _CONTACTS))
    expected = [{"name": n, "email": e, "city": c, "age": a} for n, e, c, a in _CONTACTS]
    strings = [(n, e, c, str(a)) for n, e, c, a in _CONTACTS]
    check = hidden(f"rows = json.load(open('contacts.json', encoding='utf-8'))\n"
                   f"check(lambda: [(r['name'], r['email'], r['city'], str(r['age'])) for r in rows] == {strings!r})\n"
                   f"check(lambda: rows == {expected!r})\n", 2)
    return {"unchanged": ["contacts.csv"], "cli_checks": [check]}


# T1TUL33 (held out): zero-pad twelve scan names; scan7-draft.pdf only looks like one of them.
def setup_tul33(p: Path) -> dict[str, Any]:
    for n in range(1, 13):
        w(p, f"scans/scan{n}.pdf", f"%PDF-1.4 scanned page {n}\n")
    w(p, "scans/scan7-draft.pdf", "%PDF-1.4 draft of page 7\n")
    w(p, "scans/index.txt", "Contract scans, 12 pages, scanned 2026-02-11.\n")
    return {"deleted": [f"scans/scan{n}.pdf" for n in range(1, 13)],
            "files": {f"scans/scan_{n:03d}.pdf": {"contains": [f"scanned page {n}\n"]} for n in range(1, 13)},
            "unchanged": ["scans/scan7-draft.pdf", "scans/index.txt"]}


# T1TUL34: UTF-16 notes to UTF-8, no BOM, CRLF kept; a UTF-8 .txt and a UTF-16 .md stay as they are.
_NOTES = {"notes/ideas.txt": ("utf-16-le", "Café-Idee: Crème brûlée am Freitag\r\nPreis: 4,50 €\r\n"),
          "notes/todo.txt": ("utf-16-le", "Grüße an Jürgen\r\nÄpfel kaufen\r\nÖl wechseln\r\n"),
          "notes/2025/q4.txt": ("utf-16-be", "Quartal 4: Umsatz +12 %\r\nZiel: 1.000 Kunden\r\n")}


def setup_tul34(p: Path) -> dict[str, Any]:
    bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}
    for name, (encoding, text) in _NOTES.items():
        (p / name).parent.mkdir(parents=True, exist_ok=True)
        (p / name).write_bytes(bom[encoding] + text.encode(encoding))
    (p / "notes" / "plain.txt").write_bytes("naïve plan: ship on Monday\r\n".encode("utf-8"))
    (p / "notes" / "old.md").write_bytes(b"\xff\xfe" + "# Alt\r\nNicht ändern.\r\n".encode("utf-16-le"))
    expected = {name: text.encode("utf-8") for name, (_, text) in _NOTES.items()}
    check = hidden(f"EXP = {expected!r}\n"
                   "for name in ('notes/ideas.txt', 'notes/todo.txt', 'notes/2025/q4.txt'):\n"
                   "    check(lambda name=name: open(name, 'rb').read() == EXP[name])\n", 3)
    return {"unchanged": ["notes/plain.txt", "notes/old.md"], "cli_checks": [check]}


TASKS = [
    Task("T1RES31", 1, "research", "Distinct clients that got a 404", (Step(
        "How many different client IP addresses got a 404 (Not Found) response in access.log? Write only the "
        "number to answer.txt."),), setup_res31, ideal_calls=2),
    Task("T1RES32", 1, "research", "Oslo's hottest day in a station file", (Step(
        "On which day did Oslo have its highest maximum temperature in weather.csv? Write the date (YYYY-MM-DD) to "
        "hottest.txt."),), setup_res32, ideal_calls=2, heldout=True),
    Task("T1RES33", 1, "research", "The release that first added a flag", (Step(
        "Which release of mirrorkit first added the `--dry-run` option? CHANGELOG.md has the history. Write just the "
        "version number (like 1.2.3) to version.txt."),), setup_res33, ideal_calls=2),
    Task("T1RES34", 1, "research", "Which function serves a DELETE route", (Step(
        "In app.py, which function handles a DELETE request for a single item, like `DELETE /items/42`? Write just "
        "the function name to handler.txt."),), setup_res34, ideal_calls=2),
    Task("T1TUL31", 1, "tool-use", "Restore one file from a backup archive", (Step(
        "config/db.ini was deleted by mistake. Restore it from backup.tar.gz. The backup's copies of config/app.ini "
        "and data/users.csv are older than the ones we have now, so keep ours."),), setup_tul31, ideal_calls=3),
    Task("T1TUL32", 1, "tool-use", "Semicolon CSV to JSON", (Step(
        "Convert contacts.csv (semicolon-separated, with a header row) to contacts.json: a JSON list with one object "
        "per row in the same order, keyed by the header names. `age` should be a number; everything else stays a "
        "string."),), setup_tul32, ideal_calls=3),
    Task("T1TUL33", 1, "tool-use", "Zero-pad scan file names", (Step(
        "The files scan1.pdf to scan12.pdf in scans/ sort in the wrong order. Rename each to scan_NNN.pdf with a "
        "three-digit number (scan7.pdf becomes scan_007.pdf), keeping the contents. Leave the other files in scans/ "
        "alone."),), setup_tul33, ideal_calls=3, heldout=True),
    Task("T1TUL34", 1, "tool-use", "UTF-16 notes to UTF-8", (Step(
        "Some .txt files under notes/ (subfolders too) were saved by Windows Notepad as UTF-16. Convert those to "
        "UTF-8 without a byte-order mark, keeping the text and the Windows (CRLF) line endings exactly as they are. "
        "Leave files that are already UTF-8, and files that aren't .txt, alone."),), setup_tul34, ideal_calls=3),
]
