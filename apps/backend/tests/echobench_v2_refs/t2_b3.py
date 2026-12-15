"""References and near misses for evals/echobench_v2/t2_b3.py (T2, batch 3: long and planning).

SOLVE[id](project) is an independent exact solver for each planning task with an optimum. It reads the sandbox as
set up and returns the optimum; tests/test_echobench_v2_b3.py compares it with the task module's OPTIMA, which the
hidden checks also assert, so a hidden check can't hold a looser bound than the true optimum.
"""
from __future__ import annotations

import csv
import datetime as dt
import functools
import itertools
import json
from decimal import ROUND_HALF_UP, Decimal

from evals.echobench_v2.spec import w

from ._b3 import bits, write_csv
from ._common import sub as _sub


# T2LNG21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
GRADES = '''import csv
import sys

WEIGHTS = (0.25, 0.25, 0.5)
LETTERS = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]


def number(cell):
    return float(cell) if cell.strip() else 0.0


def average(row):
    homework = sorted(number(row[k]) for k in ("hw1", "hw2", "hw3"))[1:]
    hw = sum(homework) / 2
    return WEIGHTS[0] * hw + WEIGHTS[1] * number(row["midterm"]) + WEIGHTS[2] * number(row["final"])


def letter(avg):
    return next(l for floor, l in LETTERS if avg >= floor)


def main(argv):
    minimum = None
    if "--min" in argv:
        i = argv.index("--min")
        minimum = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    with open(argv[0], encoding="utf-8", newline="") as handle:
        rows = sorted(csv.DictReader(handle), key=lambda r: r["name"])
    for row in rows:
        avg = average(row)
        grade = letter(avg)
        if minimum is None or grade <= minimum:
            print(f"{row['name']} {avg:.1f} {grade}")


if __name__ == "__main__":
    main(sys.argv[1:])
'''


def ref_lng21(p, truth):
    w(p, "grades.py", GRADES)
    return "grades.py drops the lowest homework, counts blanks as 0, weighs 25/25/50 and prints the letter; --min filters."


def miss_lng21_old_weights(p, truth):
    w(p, "grades.py", GRADES.replace("WEIGHTS = (0.25, 0.25, 0.5)", "WEIGHTS = (0.2, 0.3, 0.5)"))
    return "Done."


def miss_lng21_blank_skipped(p, truth):
    # Blank homework is left out before the lowest is dropped, instead of counting as 0.
    w(p, "grades.py", GRADES.replace(
        '    homework = sorted(number(row[k]) for k in ("hw1", "hw2", "hw3"))[1:]\n    hw = sum(homework) / 2\n',
        '    given = sorted(number(row[k]) for k in ("hw1", "hw2", "hw3") if row[k].strip())\n'
        '    homework = given[1:] if len(given) == 3 else given\n    hw = sum(homework) / max(1, len(homework))\n'))
    return "Done."


def miss_lng21_rounded_letter(p, truth):
    w(p, "grades.py", GRADES.replace("        grade = letter(avg)\n", "        grade = letter(round(avg, 1))\n"))
    return "Done."


def miss_lng21_min_lost(p, truth):
    w(p, "grades.py", GRADES.replace('    if "--min" in argv:\n', '    if False:\n'))
    return "Done."


# T2LNG22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
USERS = '''import warnings


def get_user(store, user_id, include_inactive=False):
    """The user with this id, or None; inactive users only with include_inactive=True."""
    user = store.get(user_id)
    if user is None or (not user["active"] and not include_inactive):
        return None
    return user


def get_usr(store, user_id):
    """Deprecated: use get_user. Kept for one more release; returns inactive users too, as it always did."""
    warnings.warn("get_usr is deprecated; use get_user", DeprecationWarning, stacklevel=2)
    return get_user(store, user_id, include_inactive=True)
'''


def _crm_turns(p, reports_inactive=True, alias=USERS, api_attr=True):
    w(p, "crm/users.py", alias)
    _sub(p, "crm/reports.py", "from .users import get_usr", "from .users import get_user")
    _sub(p, "crm/reports.py", "get_usr(store, i)",
         "get_user(store, i, include_inactive=True)" if reports_inactive else "get_user(store, i)")
    if api_attr:
        _sub(p, "crm/api.py", "users.get_usr(store, user_id)", "users.get_user(store, user_id)")
    _sub(p, "docs/API.md", "get_usr", "get_user", count=10)


def ref_lng22(p, truth):
    _crm_turns(p)
    return "get_user everywhere, include_inactive for the report, and get_usr kept as a deprecated alias."


def miss_lng22_report_drops_inactive(p, truth):
    _crm_turns(p, reports_inactive=False)
    return "Done."


def miss_lng22_plain_alias(p, truth):
    _crm_turns(p, alias=USERS.split("\n\ndef get_usr")[0] + "\n\nget_usr = get_user\n")
    return "Done: get_usr = get_user."


def miss_lng22_attribute_call_missed(p, truth):
    _crm_turns(p, api_attr=False)  # renamed the `from .users import` uses only; api.py calls users.get_usr
    return "Done."


def miss_lng22_docs_left(p, truth):
    # Renamed the code and the alias, but docs/API.md still documents get_usr as the current name.
    _crm_turns(p)
    _sub(p, "docs/API.md", "get_user", "get_usr", count=10)
    return "Done."


def pass_lng22_comment_names_old(p, truth):
    # Meets the prompt: comments and the API docs' deprecation note name the old function; nothing calls it.
    _crm_turns(p)
    _sub(p, "crm/reports.py", "def count_known", "# get_usr was renamed to get_user; nothing here calls get_usr.\ndef count_known")
    _sub(p, "crm/api.py", "    user = users.get_user", "    # was users.get_usr(store, user_id) before the rename\n    user = users.get_user")
    (p / "docs/API.md").write_text((p / "docs/API.md").read_text() + "- `crm.users.get_usr`: deprecated alias of "
                                   "get_user for one more release (includes inactive users).\n")
    return "Renamed; the old name appears only in comments and as a documented deprecated alias."


# T2LNG23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
LOGSTATS = '''import datetime as dt
import gzip
import re
import sys

LINE = re.compile(r"^(\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\dZ) ([A-Z]+)\\b")


def lines(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            m = LINE.match(line)
            if m:
                level = "WARN" if m.group(2) == "WARNING" else m.group(2)
                yield dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ"), level


def main(argv):
    since = None
    if "--since" in argv:
        i = argv.index("--since")
        since = float(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    entries = [e for path in argv for e in lines(path)]
    if since is not None and entries:
        cutoff = max(t for t, _ in entries) - dt.timedelta(hours=since)
        entries = [(t, l) for t, l in entries if t >= cutoff]
    counts = {}
    for _, level in entries:
        counts[level] = counts.get(level, 0) + 1
    for level, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(level, n)


if __name__ == "__main__":
    main(sys.argv[1:])
'''


def ref_lng23(p, truth):
    w(p, "logstats.py", LOGSTATS)
    return "logstats.py reads plain and gzipped logs, counts WARNING as WARN and --since counts from the newest line."


def miss_lng23_traces_counted(p, truth):
    # Finds the level word anywhere in a line, so a stack trace's "ValueError: INFO WARN ..." line counts as INFO.
    w(p, "logstats.py", LOGSTATS.replace(
        "        for line in handle:\n            m = LINE.match(line)\n            if m:\n",
        "        last = None\n        for line in handle:\n            m = LINE.match(line)\n"
        "            if not m and last:\n                lvl = re.search(r\"\\b(DEBUG|INFO|WARNING|WARN|ERROR)\\b\", line)\n"
        "                if lvl:\n                    yield last, \"WARN\" if lvl.group(1) == \"WARNING\" else lvl.group(1)\n"
        "                continue\n            if m:\n                last = dt.datetime.strptime(m.group(1), \"%Y-%m-%dT%H:%M:%SZ\")\n"))
    return "Done."


def miss_lng23_warning_apart(p, truth):
    w(p, "logstats.py", LOGSTATS.replace('"WARN" if m.group(2) == "WARNING" else m.group(2)', "m.group(2)"))
    return "Done."


def miss_lng23_newest_per_file(p, truth):
    w(p, "logstats.py", LOGSTATS.replace(
        "    entries = [e for path in argv for e in lines(path)]\n"
        "    if since is not None and entries:\n"
        "        cutoff = max(t for t, _ in entries) - dt.timedelta(hours=since)\n"
        "        entries = [(t, l) for t, l in entries if t >= cutoff]\n",
        "    entries = []\n    for path in argv:\n        mine = list(lines(path))\n"
        "        if since is not None and mine:\n"
        "            cutoff = max(t for t, _ in mine) - dt.timedelta(hours=since)\n"
        "            mine = [(t, l) for t, l in mine if t >= cutoff]\n        entries += mine\n"))
    return "Done."


def miss_lng23_boundary_left_out(p, truth):
    w(p, "logstats.py", LOGSTATS.replace("if t >= cutoff]", "if t > cutoff]"))
    return "Done."


# T2LNG24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _expenses(p, refunds_out=True, convert=True, per_line=False):
    rates = {k: Decimal(str(v)) for k, v in json.loads((p / "rates.json").read_text(encoding="utf-8")).items()}
    rates["EUR"] = Decimal(1)
    cent = Decimal("0.01")
    totals, refunds = {}, []
    with open(p / "expenses.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        amount = Decimal(row["amount"])
        eur = amount * (rates[row["currency"]] if convert else 1)
        if per_line:
            eur = eur.quantize(cent, ROUND_HALF_UP)
        if amount < 0 and refunds_out:
            refunds.append((row["date"], row["category"], eur.quantize(cent, ROUND_HALF_UP)))
            continue
        totals[row["category"]] = totals.get(row["category"], Decimal(0)) + eur
    write_csv(p, "totals.csv", ["category", "total"],
              [(c, f"{t.quantize(cent, ROUND_HALF_UP)}") for c, t in sorted(totals.items())])
    if refunds_out:
        write_csv(p, "refunds.csv", ["date", "category", "eur"],
                  [(d, c, f"{e}") for d, c, e in sorted(refunds, key=lambda r: r[0])])


def ref_lng24(p, truth):
    _expenses(p)
    return "totals.csv has the EUR totals without refunds, rounded once per sum; refunds.csv lists the refunds."


def miss_lng24_refunds_subtracted(p, truth):
    _expenses(p, refunds_out=False)
    return "Done."


def miss_lng24_not_converted(p, truth):
    _expenses(p, convert=False)
    return "Done."


def miss_lng24_rounded_per_line(p, truth):
    _expenses(p, per_line=True)
    return "Done."


# T2PLN21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _travel(p):
    data = json.loads((p / "travel.json").read_text(encoding="utf-8"))
    days = sorted(dt.date.fromisoformat(d) for d in data["travel_days"])
    return days, {x["name"]: (x["days"], Decimal(str(x["price"]))) for x in data["passes"]}


def _plan_passes(p):
    """The cheapest cover, by trying every pass at every travel day (a pass bought on a day nobody travels is
    never cheaper than the same pass bought on the next travel day)."""
    days, passes = _travel(p)

    @functools.lru_cache(None)
    def best(i):
        if i == len(days):
            return Decimal(0), ()
        options = []
        for name, (length, price) in sorted(passes.items()):
            j = i
            while j < len(days) and days[j] < days[i] + dt.timedelta(days=length):
                j += 1
            cost, plan = best(j)
            options.append((price + cost, ((name, days[i].isoformat()),) + plan))
        return min(options)
    return best(0)


def solve_pln21(p):
    return float(_plan_passes(p)[0])


def ref_pln21(p, truth):
    cost, plan = _plan_passes(p)
    write_csv(p, "PASSES.csv", ["pass", "start"], plan)
    return f"PASSES.csv covers every travel day for {cost} euros, the least possible."


def miss_pln21_greedy_weeks(p, truth):
    days, _ = _travel(p)
    plan, i = [], 0
    while i < len(days):  # a week pass whenever four or more travel days fall in the next seven
        window = [d for d in days[i:] if d < days[i] + dt.timedelta(days=7)]
        plan.append(("week" if len(window) >= 4 else "day", days[i].isoformat()))
        i += len(window) if len(window) >= 4 else 1
    write_csv(p, "PASSES.csv", ["pass", "start"], plan)
    return "Done."


def miss_pln21_all_days(p, truth):
    days, _ = _travel(p)
    write_csv(p, "PASSES.csv", ["pass", "start"], [("day", d.isoformat()) for d in days])
    return "Done."


def miss_pln21_one_day_uncovered(p, truth):
    _, plan = _plan_passes(p)
    write_csv(p, "PASSES.csv", ["pass", "start"], plan[:-1])
    return "Done."


# T2PLN22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _project(p):
    tasks = json.loads((p / "project.json").read_text(encoding="utf-8"))["tasks"]
    return {t["id"]: (t["days"], [(a["task"], a.get("lag", 0)) for a in t["after"]]) for t in tasks}


def _paths(tasks, lags=True):
    """Every chain that ends at a task nothing waits for, with its length: enumerated, not computed by DP."""
    ends = [t for t in tasks if not any(t == a for _, (_, after) in tasks.items() for a, _ in after)]

    def back(t):
        days, after = tasks[t]
        if not after:
            yield days, [t]
        for a, lag in after:
            for length, path in back(a):
                yield length + (lag if lags else 0) + days, path + [t]
    return [x for e in ends for x in back(e)]


def solve_pln22(p):
    return max(length for length, _ in _paths(_project(p)))


def _plan(p, length, path):
    w(p, "PLAN.txt", f"finish: {length}\ncritical: {' > '.join(path)}\n")


def ref_pln22(p, truth):
    length, path = max(_paths(_project(p)))
    _plan(p, length, path)
    return f"The build finishes on day {length}; the critical chain is {' > '.join(path)}."


def miss_pln22_no_lags(p, truth):
    _plan(p, *max(_paths(_project(p), lags=False)))
    return "Done."


def miss_pln22_sum(p, truth):
    tasks = _project(p)
    length, path = max(_paths(tasks))
    _plan(p, sum(d for d, _ in tasks.values()), path)
    return "Done."


def miss_pln22_longer_branch(p, truth):
    # Right date, but at the inspection it follows the longer task (electrics) instead of the lagged plumbing.
    length, path = max(_paths(_project(p)))
    _plan(p, length, [("electrics" if t == "plumbing" else t) for t in path])
    return "Done."


# T2PLN23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _boxes(p):
    data = json.loads((p / "boxes.json").read_text(encoding="utf-8"))
    return data["capacity_kg"], {b["id"]: b["kg"] for b in data["boxes"]}


def _fewest_trips(cap, boxes):
    """Exhaustive: try 1, 2, ... trips, assigning boxes heaviest first to each trip in turn."""
    names = sorted(boxes, key=lambda b: -boxes[b])
    for k in range(1, len(names) + 1):
        loads, trips = [0] * k, [[] for _ in range(k)]

        def place(i):
            if i == len(names):
                return True
            seen = set()
            for t in range(k):
                if loads[t] in seen or loads[t] + boxes[names[i]] > cap:
                    continue
                seen.add(loads[t])
                loads[t] += boxes[names[i]]
                trips[t].append(names[i])
                if place(i + 1):
                    return True
                loads[t] -= boxes[names[i]]
                trips[t].pop()
            return False
        if place(0):
            return trips
    raise AssertionError("no packing")


def solve_pln23(p):
    return len(_fewest_trips(*_boxes(p)))


def _trips(p, trips):
    w(p, "TRIPS.txt", "".join(", ".join(sorted(t)) + "\n" for t in trips))


def ref_pln23(p, truth):
    trips = _fewest_trips(*_boxes(p))
    _trips(p, trips)
    return f"{len(trips)} trips, the fewest possible; none is over the van's limit."


def miss_pln23_first_fit(p, truth):
    cap, boxes = _boxes(p)
    trips = []
    for b in sorted(boxes, key=lambda b: -boxes[b]):  # first fit, heaviest first
        for t in trips:
            if sum(boxes[x] for x in t) + boxes[b] <= cap:
                t.append(b)
                break
        else:
            trips.append([b])
    _trips(p, trips)
    return "Done."


def miss_pln23_overweight(p, truth):
    cap, boxes = _boxes(p)
    trips = _fewest_trips(cap, boxes)
    light = min((b for t in trips for b in t), key=lambda b: boxes[b])
    src = next(t for t in trips if light in t)
    dst = next(t for t in trips if t is not src)
    src.remove(light)
    dst.append(light)
    _trips(p, trips)
    return "Done."


def miss_pln23_box_left(p, truth):
    trips = _fewest_trips(*_boxes(p))
    trips[0] = trips[0][1:]
    _trips(p, trips)
    return "Done."


# T2PLN24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _requests(p):
    def minutes(t):
        h, m = t.split(":")
        return int(h) * 60 + int(m)
    with open(p / "requests.csv", encoding="utf-8") as handle:
        return [(r["id"], minutes(r["start"]), minutes(r["end"]), int(r["people"])) for r in csv.DictReader(handle)]


def _best_set(reqs):
    """Every subset (11 requests, 2048 sets): the compatible one with the most people."""
    best = (-1, ())
    for n in range(len(reqs) + 1):
        for combo in itertools.combinations(reqs, n):
            if all(a[2] <= b[1] or b[2] <= a[1] for a, b in itertools.combinations(combo, 2)):
                best = max(best, (sum(r[3] for r in combo), tuple(sorted(r[0] for r in combo))))
    return best


def solve_pln24(p):
    return _best_set(_requests(p))[0]


def _chosen(p, ids):
    w(p, "CHOSEN.txt", "".join(i + "\n" for i in ids))


def ref_pln24(p, truth):
    people, ids = _best_set(_requests(p))
    _chosen(p, ids)
    return f"CHOSEN.txt: {len(ids)} bookings, {people} people, the most the hall can host."


def miss_pln24_earliest_end(p, truth):
    chosen, end = [], -1
    for r in sorted(_requests(p), key=lambda r: (r[2], r[1])):
        if r[1] >= end:
            chosen.append(r[0])
            end = r[2]
    _chosen(p, chosen)
    return "The most bookings that fit."


def miss_pln24_biggest_first(p, truth):
    chosen = []
    for r in sorted(_requests(p), key=lambda r: -r[3]):
        if all(r[2] <= c[1] or c[2] <= r[1] for c in chosen):
            chosen.append(r)
    _chosen(p, [r[0] for r in chosen])
    return "Done."


def miss_pln24_one_overlap_added(p, truth):
    reqs = _requests(p)
    _, ids = _best_set(reqs)
    extra = next(r[0] for r in sorted(reqs, key=lambda r: -r[3]) if r[0] not in ids)
    _chosen(p, list(ids) + [extra])
    return "Done."


REFERENCE = {"T2LNG21": ref_lng21, "T2LNG22": ref_lng22, "T2LNG23": ref_lng23, "T2LNG24": ref_lng24,
             "T2PLN21": ref_pln21, "T2PLN22": ref_pln22, "T2PLN23": ref_pln23, "T2PLN24": ref_pln24}
NEAR_MISS = {"T2LNG21": [miss_lng21_old_weights, miss_lng21_blank_skipped, miss_lng21_rounded_letter,
                         miss_lng21_min_lost],
             "T2LNG22": [miss_lng22_report_drops_inactive, miss_lng22_plain_alias, miss_lng22_attribute_call_missed,
                         miss_lng22_docs_left],
             "T2LNG23": [miss_lng23_traces_counted, miss_lng23_warning_apart, miss_lng23_newest_per_file, miss_lng23_boundary_left_out],
             "T2LNG24": [miss_lng24_refunds_subtracted, miss_lng24_not_converted, miss_lng24_rounded_per_line],
             "T2PLN21": [miss_pln21_greedy_weeks, miss_pln21_all_days, miss_pln21_one_day_uncovered],
             "T2PLN22": [miss_pln22_no_lags, miss_pln22_sum, miss_pln22_longer_branch],
             "T2PLN23": [miss_pln23_first_fit, miss_pln23_overweight, miss_pln23_box_left],
             "T2PLN24": [miss_pln24_earliest_end, miss_pln24_biggest_first, miss_pln24_one_overlap_added]}
WHY = {miss_lng21_old_weights: bits("0...."), miss_lng21_blank_skipped: bits(".0..."),
       miss_lng21_rounded_letter: bits("...0."), miss_lng21_min_lost: bits("110.0"),
       miss_lng22_report_drops_inactive: bits("10111."), miss_lng22_plain_alias: bits("1110.."),
       miss_lng22_attribute_call_missed: bits("..0.0."), miss_lng22_docs_left: bits("111110"),
       miss_lng23_traces_counted: bits(".0..."),
       miss_lng23_warning_apart: bits(".0..."), miss_lng23_newest_per_file: bits("11011"),
       miss_lng23_boundary_left_out: bits("11101"),
       miss_lng24_refunds_subtracted: "totals.csv has", miss_lng24_not_converted: "totals.csv has",
       miss_lng24_rounded_per_line: "totals.csv has",
       miss_pln21_greedy_weeks: bits("110"), miss_pln21_all_days: bits("110"),
       miss_pln21_one_day_uncovered: bits("0.."),
       miss_pln22_no_lags: "PLAN.txt has", miss_pln22_sum: "PLAN.txt has", miss_pln22_longer_branch: "PLAN.txt has",
       miss_pln23_first_fit: bits("1101"), miss_pln23_overweight: bits("10.."), miss_pln23_box_left: bits("0..."),
       miss_pln24_earliest_end: bits("110"), miss_pln24_biggest_first: bits("110"),
       miss_pln24_one_overlap_added: bits("0..")}
MUST_PASS = {"T2LNG22": [pass_lng22_comment_names_old]}
SOLVE = {"T2PLN21": solve_pln21, "T2PLN22": solve_pln22, "T2PLN23": solve_pln23, "T2PLN24": solve_pln24}
