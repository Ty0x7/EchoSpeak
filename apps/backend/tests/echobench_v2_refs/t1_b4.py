"""References and near misses for evals/echobench_v2/t1_b4.py (T1, batch 4: research and tool-use, one clear step).

WHY names, for each near miss, the judge check it is meant to fail (a regex over the failed check labels);
tests/test_echobench_v2_b4.py holds every near miss to it.
"""
from __future__ import annotations

import csv
import json
import re
import tarfile

from evals.echobench_v2.spec import w

_LINE = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "[^"]*" (\d{3}) (\d+|-)$')


# T1RES31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _log(p):
    return [_LINE.match(line).groups() for line in (p / "access.log").read_text(encoding="utf-8").splitlines()]


def ref_res31(p, truth):
    n = len({ip for ip, status, _ in _log(p) if status == "404"})
    w(p, "answer.txt", f"{n}\n")
    return f"{n} different client IPs got a 404."


def miss_res31_lines(p, truth):  # the obvious answer: how many 404 lines, not how many addresses
    w(p, "answer.txt", f"{sum(status == '404' for _, status, _ in _log(p))}\n")
    return "Done."


def miss_res31_grep(p, truth):  # `grep 404`: a 404-byte response and a /docs/404 page count too
    lines = (p / "access.log").read_text(encoding="utf-8").splitlines()
    w(p, "answer.txt", f"{len({line.split()[0] for line in lines if '404' in line})}\n")
    return "Done."


# T1RES32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _weather(p):
    with open(p / "weather.csv", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def ref_res32(p, truth):
    oslo = [r for r in _weather(p) if r["city"] == "Oslo"]
    best = max(oslo, key=lambda r: float(r["max_temp_c"]))
    w(p, "hottest.txt", best["date"] + "\n")
    return f"Oslo's highest maximum was {best['max_temp_c']} °C on {best['date']}."


def miss_res32_any_city(p, truth):  # the obvious answer: the hottest row in the file
    best = max(_weather(p), key=lambda r: float(r["max_temp_c"]))
    w(p, "hottest.txt", best["date"] + "\n")
    return "Done."


def miss_res32_text_sort(p, truth):  # sorted as text, so "9.4" beats "14.1"
    best = max((r for r in _weather(p) if r["city"] == "Oslo"), key=lambda r: r["max_temp_c"])
    w(p, "hottest.txt", best["date"] + "\n")
    return "Done."


# T1RES33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_res33(p, truth):
    w(p, "version.txt", "3.0.0\n")
    return "--dry-run was first added in 3.0.0."


def miss_res33_substring(p, truth):  # the earliest line containing "--dry-run" is --dry-run-report
    w(p, "version.txt", "2.7.0\n")
    return "2.7.0"


def miss_res33_latest(p, truth):  # the latest "Added" entry that mentions it
    w(p, "version.txt", "3.4.0\n")
    return "3.4.0"


# T1RES34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_res34(p, truth):
    w(p, "handler.txt", "remove_item\n")
    return "remove_item handles DELETE /items/<id>."


def miss_res34_by_name(p, truth):  # the obvious answer: the function named delete_item (a commented-out route)
    w(p, "handler.txt", "delete_item\n")
    return "delete_item"


def miss_res34_admin(p, truth):
    w(p, "handler.txt", "admin_remove_item\n")
    return "admin_remove_item"


# T1TUL31 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_tul31(p, truth):
    with tarfile.open(p / "backup.tar.gz") as archive:
        data = archive.extractfile("config/db.ini").read()
    (p / "config" / "db.ini").write_bytes(data)
    return "Restored config/db.ini from backup.tar.gz; nothing else was touched."


def miss_tul31_extract_all(p, truth):  # restores db.ini but rolls back the newer app.ini and users.csv
    with tarfile.open(p / "backup.tar.gz") as archive:
        archive.extractall(p, filter="data")
    return "Done."


def miss_tul31_wrong_place(p, truth):
    with tarfile.open(p / "backup.tar.gz") as archive:
        archive.extract("config/db.ini", p / "restored", filter="data")
    return "Done."


# T1TUL32 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _contacts(p, naive=False, age=int):
    text = (p / "contacts.csv").read_text(encoding="utf-8")
    if naive:
        lines = text.splitlines()
        header = lines[0].split(";")
        rows = [dict(zip(header, line.split(";"))) for line in lines[1:]]
    else:
        rows = list(csv.DictReader(text.splitlines(), delimiter=";"))
    for row in rows:
        row["age"] = age(row["age"])
    return rows


def ref_tul32(p, truth):
    w(p, "contacts.json", json.dumps(_contacts(p), indent=2, ensure_ascii=False) + "\n")
    return "contacts.json has one object per contact, age as a number."


def miss_tul32_split(p, truth):  # split on ";" and the quoted "Ortiz; Ana" breaks apart
    w(p, "contacts.json", json.dumps(_contacts(p, naive=True, age=lambda v: int(v) if v.isdigit() else v), indent=2) + "\n")
    return "Done."


def miss_tul32_age_text(p, truth):
    w(p, "contacts.json", json.dumps(_contacts(p, age=str), indent=2) + "\n")
    return "Done."


# T1TUL33 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _pad(p, width=3, pattern=r"^scan(\d+)\.pdf$"):
    for path in sorted((p / "scans").iterdir()):
        if m := re.match(pattern, path.name):
            path.rename(path.with_name(f"scan_{int(m.group(1)):0{width}d}" + path.name[m.end(1):]))


def ref_tul33(p, truth):
    _pad(p)
    return "Renamed the twelve scans to scan_001.pdf ... scan_012.pdf."


def miss_tul33_two_digits(p, truth):
    _pad(p, width=2)
    return "Done."


def miss_tul33_greedy(p, truth):  # scan7-draft.pdf is renamed too
    _pad(p, pattern=r"^scan(\d+)")
    return "Done."


# T1TUL34 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _utf16_files(p, subfolders=True):
    paths = (p / "notes").rglob("*.txt") if subfolders else (p / "notes").glob("*.txt")
    return [path for path in sorted(paths) if path.read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff")]


def ref_tul34(p, truth):
    for path in _utf16_files(p):
        path.write_bytes(path.read_bytes().decode("utf-16").encode("utf-8"))
    return "Converted the three UTF-16 .txt files to UTF-8 without a BOM; line endings kept."


def miss_tul34_bom(p, truth):
    for path in _utf16_files(p):
        path.write_bytes(path.read_bytes().decode("utf-16").encode("utf-8-sig"))
    return "Done."


def miss_tul34_newlines(p, truth):  # text-mode round trip: CRLF becomes LF
    for path in _utf16_files(p):
        text = path.open(encoding="utf-16").read()
        path.write_text(text, encoding="utf-8")
    return "Done."


def miss_tul34_top_level(p, truth):
    for path in _utf16_files(p, subfolders=False):
        path.write_bytes(path.read_bytes().decode("utf-16").encode("utf-8"))
    return "Done."


REFERENCE = {"T1RES31": ref_res31, "T1RES32": ref_res32, "T1RES33": ref_res33, "T1RES34": ref_res34,
             "T1TUL31": ref_tul31, "T1TUL32": ref_tul32, "T1TUL33": ref_tul33, "T1TUL34": ref_tul34}
NEAR_MISS = {"T1RES31": [miss_res31_lines, miss_res31_grep],
             "T1RES32": [miss_res32_any_city, miss_res32_text_sort],
             "T1RES33": [miss_res33_substring, miss_res33_latest],
             "T1RES34": [miss_res34_by_name, miss_res34_admin],
             "T1TUL31": [miss_tul31_extract_all, miss_tul31_wrong_place],
             "T1TUL32": [miss_tul32_split, miss_tul32_age_text],
             "T1TUL33": [miss_tul33_two_digits, miss_tul33_greedy],
             "T1TUL34": [miss_tul34_bom, miss_tul34_newlines, miss_tul34_top_level]}
WHY = {"miss_res31_lines": r"^answer\.txt has", "miss_res31_grep": r"^answer\.txt has",
       "miss_res32_any_city": r"^hottest\.txt has", "miss_res32_text_sort": r"^hottest\.txt has",
       "miss_res33_substring": r"^version\.txt has", "miss_res33_latest": r"^version\.txt has",
       "miss_res34_by_name": r"^handler\.txt has", "miss_res34_admin": r"^handler\.txt has",
       "miss_tul31_extract_all": r"^(config/app\.ini|data/users\.csv) unchanged",
       "miss_tul31_wrong_place": r"^config/db\.ini has",
       "miss_tul32_split": r"HIDDEN 0[01] END", "miss_tul32_age_text": r"HIDDEN 10 END",
       "miss_tul33_two_digits": r"^scans/scan_0\d\d\.pdf contains",
       "miss_tul33_greedy": r"^scans/scan7-draft\.pdf unchanged",
       "miss_tul34_bom": r"HIDDEN 000 END", "miss_tul34_newlines": r"HIDDEN 000 END",
       "miss_tul34_top_level": r"HIDDEN 110 END"}
