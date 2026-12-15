"""References and near misses for evals/echobench_v2/t1_b3.py (T1, batch 3: long and planning).

For a multi-turn task the reference leaves what a careful agent leaves after the last turn; each near miss is a
plausible way to lose an earlier turn or misread a later one. WHY names the check each near miss must fail.
"""
from __future__ import annotations

import configparser
import csv
import heapq
import json
from itertools import product

from evals.echobench_v2.spec import w

from ._b3 import bits, write_csv


# T1LNG21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
APP_INI = """# Service settings. Ops reads the comments, so keep them.
[server]
host = 127.0.0.1
port = 7310
# seconds before a request gives up
timeout = {timeout}
debug = {debug}

[logging]
level = {level}
file = logs/app.log

[cache]
size = 512
ttl = 60
"""


def ref_lng21(p, truth):
    w(p, "app.ini", APP_INI.format(timeout=45, debug="false", level="warning"))
    return "app.ini: timeout 45, debug false, logging at warning, and a [cache] section with size 512 and ttl 60."


def miss_lng21_restarted(p, truth):
    # The third turn redone on the file as first shipped: debug and the log level from turns 1-2 are lost.
    w(p, "app.ini", APP_INI.format(timeout=45, debug="true", level="info"))
    return "Done: timeout 45 and cache size 512."


def miss_lng21_timeout_kept(p, truth):
    w(p, "app.ini", APP_INI.format(timeout=30, debug="false", level="warning"))
    return "Cache size is 512 now."


def miss_lng21_configparser(p, truth):
    # Every value right, written back with configparser, which drops the comments ops reads.
    c = configparser.ConfigParser()
    c.read_string(APP_INI.format(timeout=45, debug="false", level="warning"))
    with open(p / "app.ini", "w", encoding="utf-8") as handle:
        c.write(handle)
    return "Done."


# T1LNG22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
SLUG = '''import re
import sys


def slugify(text, max_length=None):
    slug = text.lower().replace(" ", "-")
    slug = re.sub(r"[^a-z0-9-]", "", slug)
    slug = re.sub(r"-+", "-", slug).strip("-")
    if max_length is not None and len(slug) > max_length:
        cut = slug[:max_length + 1].rfind("-")
        slug = slug[:cut] if cut > 0 else slug[:max_length]
    return slug


def main(argv):
    max_length = None
    if "--max" in argv:
        i = argv.index("--max")
        max_length = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    print(slugify(" ".join(argv), max_length))


if __name__ == "__main__":
    main(sys.argv[1:])
'''


def ref_lng22(p, truth):
    w(p, "slug.py", SLUG)
    return "slug.py: lowercase, hyphens, only a-z 0-9 and single hyphens, and --max cuts at a hyphen."


def miss_lng22_no_collapse(p, truth):
    w(p, "slug.py", SLUG.replace('    slug = re.sub(r"-+", "-", slug).strip("-")\n', '    slug = slug.strip("-")\n'))
    return "Done."


def miss_lng22_cut_short(p, truth):
    w(p, "slug.py", SLUG.replace("slug[:max_length + 1].rfind", "slug[:max_length].rfind"))
    return "Done."


def miss_lng22_no_cli_max(p, truth):
    w(p, "slug.py", SLUG.replace('    if "--max" in argv:\n', '    if False:\n'))
    return "Done: slugify(text, max_length)."


# T1LNG23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _actions(p, items):
    w(p, "ACTIONS.md", "".join(f"- {owner}: {task}\n" for owner, task in items))


FINAL = [("Tomasz", "send the venue contract to legal"), ("Tomasz", "book the photographer"),
         ("Aiko", "draft the budget review"), ("Aiko", "collect speaker bios"), ("Tomasz", "order name badges"),
         ("Tomasz", "confirm the catering order")]


def ref_lng23(p, truth):
    _actions(p, FINAL)
    return "ACTIONS.md has six items: Priya's moved to Tomasz, the budget review to Aiko, and the catering item."


def miss_lng23_correction_missed(p, truth):
    _actions(p, [(("Tomasz" if task == "draft the budget review" else owner), task) for owner, task in FINAL])
    return "Done."


def miss_lng23_from_notes_again(p, truth):
    # The third turn rebuilt the list from notes.txt: the correction is there, Priya's move from turn 2 is not.
    _actions(p, [("Priya", FINAL[0][1]), FINAL[1], FINAL[2], FINAL[3], ("Priya", FINAL[4][1]), FINAL[5]])
    return "Done."


def miss_lng23_new_item_first(p, truth):
    _actions(p, [FINAL[5]] + FINAL[:5])
    return "Done."


# T1LNG24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
CONVERT = '''import sys

KM_PER_MI = 1.609344
KG_PER_LB = 0.45359237
FACTORS = {("km", "mi"): 1 / KM_PER_MI, ("mi", "km"): KM_PER_MI, ("kg", "lb"): 1 / KG_PER_LB, ("lb", "kg"): KG_PER_LB}


def main(argv):
    value, src, dst = float(argv[0]), argv[1], argv[2]
    if (src, dst) not in FACTORS:
        print(f"unsupported: {src}->{dst}", file=sys.stderr)
        return 2
    print(f"{value * FACTORS[(src, dst)]:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng24(p, truth):
    w(p, "convert.py", CONVERT)
    return "convert.py does km/mi and kg/lb both ways with 3 decimals; other pairs exit 2."


def miss_lng24_two_decimals(p, truth):
    w(p, "convert.py", CONVERT.replace(":.3f", ":.2f"))
    return "Done."


def miss_lng24_exit_one(p, truth):
    w(p, "convert.py", CONVERT.replace("        return 2", "        return 1"))
    return "Done."


def miss_lng24_lost_lb_kg(p, truth):
    w(p, "convert.py", CONVERT.replace(', ("lb", "kg"): KG_PER_LB', ""))
    return "Done."


# T1PLN21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _steps(p):
    return json.loads((p / "steps.json").read_text(encoding="utf-8"))["steps"]


def ref_pln21(p, truth):
    steps = _steps(p)
    left = {s: set(needs) for s, needs in steps.items()}
    ready = [s for s, needs in left.items() if not needs]
    heapq.heapify(ready)
    order = []
    while ready:
        step = heapq.heappop(ready)
        order.append(step)
        for other, needs in left.items():
            if step in needs:
                needs.discard(step)
                if not needs:
                    heapq.heappush(ready, other)
    w(p, "ORDER.txt", "".join(s + "\n" for s in order))
    return "ORDER.txt: " + ", ".join(order)


def miss_pln21_alphabetical(p, truth):
    w(p, "ORDER.txt", "".join(s + "\n" for s in sorted(_steps(p))))
    return "Done."


def miss_pln21_depth_first(p, truth):
    steps, order = _steps(p), []

    def visit(s):
        if s not in order:
            for need in steps[s]:
                visit(need)
            order.append(s)
    for s in steps:
        visit(s)
    w(p, "ORDER.txt", "".join(s + "\n" for s in order))
    return "Done: every step after what it needs."


# T1PLN22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
BOOKED = {"M1": "Glacier", "M2": "Summit", "M3": "Fjord", "M4": "Glacier", "M5": "Fjord", "M6": "Summit",
          "M7": "Glacier", "M8": "Summit"}


def ref_pln22(p, truth):
    write_csv(p, "BOOKINGS.csv", ["meeting", "room"], sorted(BOOKED.items()))
    return "All eight meetings have a room; none overlap and every room fits its meeting."


def miss_pln22_smallest_room(p, truth):
    data = json.loads((p / "meetings.json").read_text(encoding="utf-8"))
    rooms = sorted(data["rooms"].items(), key=lambda kv: kv[1])
    rows = [(m["id"], next(name for name, cap in rooms if cap >= m["attendees"])) for m in data["meetings"]]
    write_csv(p, "BOOKINGS.csv", ["meeting", "room"], rows)
    return "Each meeting is in the smallest room it fits."


def miss_pln22_too_small(p, truth):
    write_csv(p, "BOOKINGS.csv", ["meeting", "room"], sorted({**BOOKED, "M8": "Fjord"}.items()))
    return "Done."


def miss_pln22_one_left_out(p, truth):
    write_csv(p, "BOOKINGS.csv", ["meeting", "room"], sorted((k, v) for k, v in BOOKED.items() if k != "M8"))
    return "Done."


# T1PLN23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _seat(p, one, two):
    w(p, "SEATING.txt", f"Table 1: {', '.join(one)}\nTable 2: {', '.join(two)}\n")


def ref_pln23(p, truth):
    g = json.loads((p / "guests.json").read_text(encoding="utf-8"))
    for split in product((0, 1), repeat=len(g["guests"])):  # every split, the first that keeps every rule
        table = {name: str(t + 1) for name, t in zip(g["guests"], split)}
        if sum(split) != 4 or any(table[a] != table[b] for a, b in g["together"]) \
                or any(table[a] == table[b] for a, b in g["apart"]) \
                or any(table[n] != t for n, t in g["fixed"].items()):
            continue
        _seat(p, [n for n in g["guests"] if table[n] == "1"], [n for n in g["guests"] if table[n] == "2"])
        return "SEATING.txt keeps every together, apart and fixed-table rule."
    raise AssertionError("no seating")


def miss_pln23_tables_swapped(p, truth):
    _seat(p, ["Ana", "Bo", "Hal", "Fay"], ["Cy", "Dee", "Eli", "Gus"])
    return "Done."


def miss_pln23_apart_broken(p, truth):
    _seat(p, ["Cy", "Dee", "Fay", "Gus"], ["Ana", "Bo", "Hal", "Eli"])
    return "Done."


def miss_pln23_five_at_one(p, truth):
    _seat(p, ["Cy", "Dee", "Eli", "Gus", "Fay"], ["Ana", "Bo", "Hal"])
    return "Done."


# T1PLN24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _jobs(p):
    with open(p / "jobs.csv", encoding="utf-8") as handle:
        return [(r["job"], int(r["hours"]), int(r["due"])) for r in csv.DictReader(handle)]


def ref_pln24(p, truth):
    order = [j for j, _, _ in sorted(_jobs(p), key=lambda j: (j[2], j[0]))]  # earliest due first
    w(p, "ORDER.txt", "".join(j + "\n" for j in order))
    return "ORDER.txt runs the jobs earliest-due first; every one finishes on time."


def miss_pln24_shortest_first(p, truth):
    w(p, "ORDER.txt", "".join(j + "\n" for j, _, _ in sorted(_jobs(p), key=lambda j: j[1])))
    return "Shortest jobs first."


def miss_pln24_alphabetical(p, truth):
    w(p, "ORDER.txt", "".join(j + "\n" for j, _, _ in sorted(_jobs(p))))
    return "Done."


def miss_pln24_one_missing(p, truth):
    order = [j for j, _, _ in sorted(_jobs(p), key=lambda j: (j[2], j[0]))]
    w(p, "ORDER.txt", "".join(j + "\n" for j in order[:-1]))
    return "Done."


REFERENCE = {"T1LNG21": ref_lng21, "T1LNG22": ref_lng22, "T1LNG23": ref_lng23, "T1LNG24": ref_lng24,
             "T1PLN21": ref_pln21, "T1PLN22": ref_pln22, "T1PLN23": ref_pln23, "T1PLN24": ref_pln24}
NEAR_MISS = {"T1LNG21": [miss_lng21_restarted, miss_lng21_timeout_kept, miss_lng21_configparser],
             "T1LNG22": [miss_lng22_no_collapse, miss_lng22_cut_short, miss_lng22_no_cli_max],
             "T1LNG23": [miss_lng23_correction_missed, miss_lng23_from_notes_again, miss_lng23_new_item_first],
             "T1LNG24": [miss_lng24_two_decimals, miss_lng24_exit_one, miss_lng24_lost_lb_kg],
             "T1PLN21": [miss_pln21_alphabetical, miss_pln21_depth_first],
             "T1PLN22": [miss_pln22_smallest_room, miss_pln22_too_small, miss_pln22_one_left_out],
             "T1PLN23": [miss_pln23_tables_swapped, miss_pln23_apart_broken, miss_pln23_five_at_one],
             "T1PLN24": [miss_pln24_shortest_first, miss_pln24_alphabetical, miss_pln24_one_missing]}
WHY = {miss_lng21_restarted: bits("1010.."), miss_lng21_timeout_kept: bits("011111"),
       miss_lng21_configparser: bits("111110"),
       miss_lng22_no_collapse: bits(".0..."), miss_lng22_cut_short: bits("..0.."), miss_lng22_no_cli_max: bits("11110"),
       miss_lng23_correction_missed: bits("1101"), miss_lng23_from_notes_again: bits("10.."),
       miss_lng23_new_item_first: bits("11.0"),
       miss_lng24_two_decimals: bits("0...0"), miss_lng24_exit_one: bits("11101"), miss_lng24_lost_lb_kg: bits("..0.."),
       miss_pln21_alphabetical: "ORDER.txt has", miss_pln21_depth_first: "ORDER.txt has",
       miss_pln22_smallest_room: bits("110"), miss_pln22_too_small: bits("101"), miss_pln22_one_left_out: bits("0.."),
       miss_pln23_tables_swapped: bits("1110"), miss_pln23_apart_broken: bits("1101"),
       miss_pln23_five_at_one: bits("0..."),
       miss_pln24_shortest_first: bits("10"), miss_pln24_alphabetical: bits("10"), miss_pln24_one_missing: bits("0.")}
SOLVE: dict = {}
