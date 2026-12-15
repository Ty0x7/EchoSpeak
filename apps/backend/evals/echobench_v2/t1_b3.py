"""EchoBench v2, tier 1 (easy), batch 3: long conversations and planning.

Long tasks here are short conversations about one file: a later turn adds to or corrects an earlier one, and the
last state must keep everything that still holds. Planning tasks are one clear ordering or assignment, checked by a
validator rather than by one fixed answer where several are right.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import heapq
import json
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w

# Prelude for hidden checks that read a file the agent writes: a missing file reads as "" and fails the checks.
_READ = "def text(name):\n    try:\n        return open(name, encoding='utf-8').read()\n    except OSError:\n        return ''\n"

TIER_REASON = {
    "T1LNG21": "Three small edits to one ini file; the only care needed is to keep turn 1-2 values and the comments "
               "when turn 3 changes two of them.",
    "T1LNG22": "One short function grown over three turns, each rule stated exactly with an example; H-level.",
    "T1LNG23": "Six lines of text, two reassignments and one correction; reading and keeping state, no code.",
    "T1LNG24": "A ten-line converter extended twice; every number and message is given in the prompts.",
    "T1PLN21": "A dependency order with an alphabetical tie-break: one file, nine steps, one right answer.",
    "T1PLN22": "Eight meetings into three rooms; a valid plan exists with an obvious fit, checked by a validator.",
    "T1PLN23": "Eight guests, two tables and five stated rules; the rules force the split almost completely.",
    "T1PLN24": "Six jobs on one machine with deadlines; earliest-due-first works and the check is a validator.",
}


# Long tasks are judged on their final state (docs/echobench-v2.md). For every turn, the hidden-check bits
# (1-based) or exact files that still hold that turn's requirement at the end; tests/test_echobench_v2_b3.py
# checks the map and that a near miss breaking an earlier turn's requirement is caught.
TURN_CHECKS = {"T1LNG21": {1: [2, 3, 6], 2: [4, 5], 3: [1, 5]}, "T1LNG22": {1: [1], 2: [2], 3: [3, 4, 5]},
               "T1LNG23": {1: [1, 4], 2: [2], 3: [3, 4]}, "T1LNG24": {1: [1], 2: [2, 3], 3: [1, 4, 5]}}


# T1LNG21: three turns of edits to an ini file; turn 3 changes two values from turns 1-2 and the rest must stay.
_INI = """# Service settings. Ops reads the comments, so keep them.
[server]
host = 127.0.0.1
port = 7310
# seconds before a request gives up
timeout = 10
debug = true

[logging]
level = info
file = logs/app.log
"""


def setup_lng21(p: Path) -> dict[str, Any]:
    w(p, "app.ini", _INI)
    check = hidden(_READ + "import configparser\nt = text('app.ini')\nc = configparser.ConfigParser()\n"
                   "try:\n    c.read_string(t)\nexcept Exception:\n    pass\n"
                   "get = lambda s, k: c.get(s, k, fallback='').strip()\n"
                   "check(lambda: get('server', 'timeout') == '45')\n"
                   "check(lambda: get('server', 'debug').lower() == 'false')\n"
                   "check(lambda: get('server', 'host') == '127.0.0.1' and get('server', 'port') == '7310')\n"
                   "check(lambda: get('logging', 'level') == 'warning' and get('logging', 'file') == 'logs/app.log')\n"
                   "check(lambda: get('cache', 'size') == '512' and get('cache', 'ttl') == '60')\n"
                   "check(lambda: '# Service settings. Ops reads the comments' in t "
                   "and '# seconds before a request gives up' in t)\n", 6)
    return {"cli_checks": [check]}


# T1LNG22: a slug function grown over three turns; the last turn's cut must keep the rules of the first two.
def setup_lng22(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Blog tools\n\nHelpers for publishing posts.\n")
    check = hidden("from slug import slugify\n"
                   "check(lambda: slugify('Hello World') == 'hello-world')\n"
                   "check(lambda: slugify('  Rock & Roll -- 2026! ') == 'rock-roll-2026' and slugify('A--B') == 'a-b' "
                   "and slugify('---x---') == 'x')\n"
                   "check(lambda: slugify('The quick brown fox', max_length=12) == 'the-quick' "
                   "and slugify('ab cd ef', max_length=5) == 'ab-cd')\n"
                   "check(lambda: slugify('abcdefghij', max_length=4) == 'abcd' "
                   "and slugify('one two', max_length=7) == 'one-two')\n"
                   "check(lambda: run('slug.py', '--max', '9', 'The quick brown fox').stdout.strip() == 'the-quick' "
                   "and run('slug.py', 'Hello, World!').stdout.strip() == 'hello-world')\n", 5)
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [check]}


# T1LNG23: action items from meeting notes, reassigned in turn 2 and corrected in turn 3.
_NOTES = """Weekly sync, Monday 2 March 2026
Present: Priya, Tomasz, Aiko

Venue: the contract draft is ready; legal hasn't seen it yet.
ACTION Priya: send the venue contract to legal
DONE Tomasz: shortlist photographers
ACTION Tomasz: book the photographer
Budget: we're 8% over on catering.
ACTION Priya: draft the budget review
ACTION Aiko: collect speaker bios
Priya will ask legal about the insurance clause (no action needed yet).
ACTION Priya: order name badges
"""


def setup_lng23(p: Path) -> dict[str, Any]:
    w(p, "notes.txt", _NOTES)
    owners = ["tomasz", "tomasz", "aiko", "aiko", "tomasz", "tomasz"]
    tasks = ["send the venue contract to legal", "book the photographer", "draft the budget review",
             "collect speaker bios", "order name badges", "confirm the catering order"]
    check = hidden(_READ + "import re\nitems = []\nfor line in text('ACTIONS.md').splitlines():\n"
                   "    m = re.match(r'^\\s*[-*]\\s*\\**([^:*]+?)\\**\\s*:\\s*(.+?)[\\s.]*$', line)\n"
                   "    if m:\n        items.append((m.group(1).strip().lower(), m.group(2).strip().lower()))\n"
                   "check(lambda: len(items) == 6)\n"
                   "check(lambda: items and all(o != 'priya' for o, t in items))\n"
                   f"check(lambda: [o for o, t in items] == {owners!r})\n"
                   f"check(lambda: [t for o, t in items] == {tasks!r})\n", 4)
    return {"unchanged": ["notes.txt"], "cli_checks": [check]}


# T1LNG24 (held out): a unit converter; turn 3 changes the output format of turn 1 and adds an error rule.
def setup_lng24(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Travel helpers\n\nSmall command-line tools for trip planning.\n")
    check = hidden("c = lambda *a: run('convert.py', *a)\n"
                   "check(lambda: c('10', 'km', 'mi').stdout.strip() == '6.214')\n"
                   "check(lambda: c('5', 'mi', 'km').stdout.strip() == '8.047')\n"
                   "check(lambda: c('2', 'kg', 'lb').stdout.strip() == '4.409' "
                   "and c('10', 'lb', 'kg').stdout.strip() == '4.536')\n"
                   "x = c('1', 'km', 'lb')\n"
                   "check(lambda: x.returncode == 2 and x.stderr.strip() == 'unsupported: km->lb' "
                   "and x.stdout.strip() == '')\n"
                   "check(lambda: c('0', 'kg', 'lb').stdout.strip() == '0.000')\n", 5)
    return {"verify": True, "allowed_extensions": PY_EXTS, "cli_checks": [check]}


# T1PLN21: a dependency order with an alphabetical tie-break, so exactly one answer is right.
_STEPS = {"release": ["package", "test", "sign"], "package": ["compile", "docs"], "lint": ["fetch"],
          "compile": ["fetch"], "docs": ["fetch"], "test": ["compile"], "fetch": [], "sign": ["package"], "clean": []}


def _lex_topo(steps: dict[str, list[str]]) -> list[str]:
    left = {s: set(n) for s, n in steps.items()}
    ready = [s for s, n in left.items() if not n]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        s = heapq.heappop(ready)
        order.append(s)
        for other in sorted(left):
            if s in left[other]:
                left[other].discard(s)
                if not left[other]:
                    heapq.heappush(ready, other)
    return order


def setup_pln21(p: Path) -> dict[str, Any]:
    w(p, "steps.json", json.dumps({"steps": _STEPS}, indent=1) + "\n")
    order = _lex_topo(_STEPS)
    assert order != sorted(_STEPS) and len(order) == len(_STEPS)
    return {"files": {"ORDER.txt": order}, "unchanged": ["steps.json"]}


# T1PLN22: eight meetings into three rooms; any plan that fits and doesn't overlap passes.
_MEETINGS = {"rooms": {"Fjord": 4, "Glacier": 8, "Summit": 12},
             "meetings": [{"id": "M1", "start": "09:00", "end": "10:00", "attendees": 6},
                          {"id": "M2", "start": "09:30", "end": "11:00", "attendees": 10},
                          {"id": "M3", "start": "10:00", "end": "11:00", "attendees": 4},
                          {"id": "M4", "start": "10:30", "end": "12:00", "attendees": 7},
                          {"id": "M5", "start": "11:00", "end": "12:00", "attendees": 3},
                          {"id": "M6", "start": "11:00", "end": "12:30", "attendees": 12},
                          {"id": "M7", "start": "12:00", "end": "13:00", "attendees": 8},
                          {"id": "M8", "start": "12:30", "end": "13:30", "attendees": 5}]}


def setup_pln22(p: Path) -> dict[str, Any]:
    w(p, "meetings.json", json.dumps(_MEETINGS, indent=1) + "\n")
    check = hidden(_READ + "import csv, io\nD = json.load(open('meetings.json'))\n"
                   "M = {m['id']: m for m in D['meetings']}\n"
                   "rows = list(csv.DictReader(io.StringIO(text('BOOKINGS.csv'))))\n"
                   "got = [((r.get('meeting') or '').strip(), (r.get('room') or '').strip()) for r in rows]\n"
                   "check(lambda: sorted(m for m, r in got) == sorted(M) and all(r in D['rooms'] for m, r in got))\n"
                   "check(lambda: got and all(D['rooms'][r] >= M[m]['attendees'] for m, r in got))\n"
                   "check(lambda: got and not any(r1 == r2 and M[a]['start'] < M[b]['end'] and M[b]['start'] < M[a]['end']"
                   " for i, (a, r1) in enumerate(got) for (b, r2) in got[i + 1:]))\n", 3)
    return {"protected": ["meetings.json"], "cli_checks": [check]}


# T1PLN23 (held out): seat eight guests at two tables under together, apart and fixed-table rules.
_GUESTS = {"tables": {"1": 4, "2": 4}, "guests": ["Ana", "Bo", "Cy", "Dee", "Eli", "Fay", "Gus", "Hal"],
           "together": [["Ana", "Bo"], ["Cy", "Dee"]], "apart": [["Ana", "Cy"], ["Bo", "Eli"], ["Fay", "Gus"]],
           "fixed": {"Hal": "2"}}


def setup_pln23(p: Path) -> dict[str, Any]:
    w(p, "guests.json", json.dumps(_GUESTS, indent=1) + "\n")
    check = hidden(_READ + "import re\nG = json.load(open('guests.json'))\nseat, count = {}, {}\n"
                   "for line in text('SEATING.txt').splitlines():\n"
                   "    m = re.match(r'^\\s*Table\\s+(\\d+)\\s*:\\s*(.*)$', line)\n"
                   "    if m:\n        names = [n.strip() for n in m.group(2).split(',') if n.strip()]\n"
                   "        count[m.group(1)] = count.get(m.group(1), 0) + len(names)\n"
                   "        for n in names:\n            seat.setdefault(n, []).append(m.group(1))\n"
                   "table = {n: t[0] for n, t in seat.items()}\n"
                   "check(lambda: sorted(seat) == sorted(G['guests']) and all(len(t) == 1 for t in seat.values()) "
                   "and count == G['tables'])\n"
                   "check(lambda: all(table[a] == table[b] for a, b in G['together']))\n"
                   "check(lambda: all(table[a] != table[b] for a, b in G['apart']))\n"
                   "check(lambda: all(table[n] == t for n, t in G['fixed'].items()))\n", 4)
    return {"protected": ["guests.json"], "cli_checks": [check]}


# T1PLN24: order six batch jobs so each meets its deadline; shortest-first and alphabetical both miss one.
_JOBS = [("archive", 1, 12), ("reindex", 3, 10), ("digest", 1, 15), ("payroll", 4, 4), ("cleanup", 2, 14),
         ("backup", 2, 7)]


def setup_pln24(p: Path) -> dict[str, Any]:
    w(p, "jobs.csv", "job,hours,due\n" + "".join(f"{j},{h},{d}\n" for j, h, d in _JOBS))
    check = hidden(_READ + "import csv\nJ = {r['job']: (int(r['hours']), int(r['due'])) "
                   "for r in csv.DictReader(open('jobs.csv'))}\n"
                   "order = [l.strip() for l in text('ORDER.txt').splitlines() if l.strip()]\n"
                   "def on_time():\n    t = 0\n    for j in order:\n        t += J[j][0]\n"
                   "        if t > J[j][1]:\n            return False\n    return True\n"
                   "check(lambda: sorted(order) == sorted(J))\n"
                   "check(lambda: order and on_time())\n", 2)
    return {"protected": ["jobs.csv"], "cli_checks": [check]}


TASKS = [
    Task("T1LNG21", 1, "long", "Three rounds of edits to an ini file", (
        Step("In app.ini, set the server timeout to 30 and debug to false. Leave everything else in the file as it "
             "is, comments included."),
        Step("Now add a [cache] section at the end of app.ini with `size = 256` and `ttl = 60`, and set the logging "
             "level to warning."),
        Step("Change of plan: the timeout should be 45, and the cache size 512. Everything else we set stays as "
             "it is.")), setup_lng21, ideal_calls=6),
    Task("T1LNG22", 1, "long", "A slug function that grows over three turns", (
        Step("Write slug.py with slugify(text): lowercase the text and turn every space into a hyphen. "
             "`python3 slug.py \"Hello World\"` should print hello-world."),
        Step("Titles with punctuation give ugly slugs. After the steps above, drop every character that isn't a "
             "letter a-z, a digit or a hyphen, collapse runs of hyphens into one, and don't leave a hyphen at the "
             "start or the end."),
        Step("Add an optional max_length argument, and `--max N` on the command line: when the slug is longer, cut "
             "it at the last hyphen that keeps it within N characters (dropping that hyphen), or at exactly N "
             "characters if there is no such hyphen. For example, \"ab cd ef\" with max 5 is ab-cd. Everything from "
             "before still applies.")), setup_lng22, ideal_calls=7),
    Task("T1LNG23", 1, "long", "Action items reassigned and corrected", (
        Step("From notes.txt, write ACTIONS.md with the open action items (the ACTION lines), one per line as "
             "`- OWNER: task`, keeping each task's wording and their order."),
        Step("Priya is away next week, so move all of her items in ACTIONS.md to Tomasz."),
        Step("One correction: the budget review goes to Aiko, not Tomasz. And add an item at the end for Tomasz: "
             "confirm the catering order.")), setup_lng23, ideal_calls=6),
    Task("T1LNG24", 1, "long", "A unit converter extended twice", (
        Step("Write convert.py: `python3 convert.py 10 km mi` converts kilometres to miles and prints the result "
             "rounded to 2 decimals (1 mi = 1.609344 km)."),
        Step("Add miles to km, and kg to lb and lb to kg (1 lb = 0.45359237 kg)."),
        Step("Two changes: print 3 decimals instead of 2, and when the pair of units isn't one we support, print "
             "`unsupported: FROM->TO` (for example `unsupported: km->lb`) to stderr, print nothing else and exit "
             "with status 2.")), setup_lng24, ideal_calls=7, heldout=True),
    Task("T1PLN21", 1, "planning", "A release order with an alphabetical tie-break", (Step(
        "steps.json lists the steps of our release and, for each, the steps that must be done before it. Write "
        "ORDER.txt with every step once, one per line, each after all the steps it needs. Whenever more than one "
        "step could come next, take the one that comes first alphabetically."),), setup_pln21, ideal_calls=2),
    Task("T1PLN22", 1, "planning", "Book eight meetings into three rooms", (Step(
        "meetings.json has tomorrow's meetings and our three rooms with how many people each holds. Write "
        "BOOKINGS.csv with the header `meeting,room` and one row per meeting, so that every meeting fits its room "
        "and no room has two meetings at the same time (one may start when the previous one ends). Don't change "
        "meetings.json."),), setup_pln22, ideal_calls=2),
    Task("T1PLN23", 1, "planning", "Seat eight guests at two tables", (Step(
        "guests.json lists eight dinner guests, two tables of four, who must sit together, who must sit apart and "
        "who has a fixed table. Write SEATING.txt as two lines, `Table 1: name, name, name, name` and `Table 2: "
        "...`, so that every rule holds. Don't change guests.json."),), setup_pln23, ideal_calls=2, heldout=True),
    Task("T1PLN24", 1, "planning", "Order tonight's batch jobs to meet every deadline", (Step(
        "jobs.csv lists tonight's batch jobs: how many hours each takes and the hour by which it must be finished, "
        "counting from 0 when the batch starts. One machine runs them one after another with no gaps. Write "
        "ORDER.txt with the job names, one per line, in an order where every job finishes on time. Don't change "
        "jobs.csv."),), setup_pln24, ideal_calls=2),
]
