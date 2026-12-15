"""References and near misses for evals/echobench_v2/t3_b3.py (T3, batch 3: long and planning).

The long references are the programs a careful agent has after the last turn; each near miss keeps one plausible
mistake from an earlier turn or a misread rule. The planning solvers here are exhaustive (permutations or subsets),
written independently of the hidden checks' solvers, and SOLVE exposes them to tests/test_echobench_v2_b3.py.
"""
from __future__ import annotations

import csv
import itertools
import json

from evals.echobench_v2.spec import w

from ._b3 import bits


# T3LNG21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
LIMITER = '''import json


class Limiter:
    """Sliding-window log: at most `limit` request units per key in any `window` seconds."""

    def __init__(self, limit, window, overrides=None):
        self.limit, self.window = limit, window
        self.overrides = dict(overrides or {})
        self.log = {}

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        d = data["default"]
        keys = {p: (v["limit"], v["window"]) for p, v in data.get("keys", {}).items()}
        return cls(d["limit"], d["window"], keys)

    def _rule(self, key):
        matches = [p for p in self.overrides if key.startswith(p)]
        return self.overrides[max(matches, key=len)] if matches else (self.limit, self.window)

    def _live(self, key, now, cost):
        limit, window = self._rule(key)
        if cost > limit:
            raise ValueError(f"cost {cost} is above the limit {limit}")
        entries = [(t, c) for t, c in self.log.get(key, []) if t > now - window]
        self.log[key] = entries
        return limit, window, entries

    def allow(self, key, now, cost=1):
        limit, window, entries = self._live(key, now, cost)
        if sum(c for _, c in entries) + cost <= limit:
            entries.append((now, cost))
            return True
        return False

    def retry_after(self, key, now, cost=1):
        limit, window, entries = self._live(key, now, cost)
        used = sum(c for _, c in entries)
        if used + cost <= limit:
            return 0
        for t, c in entries:
            used -= c
            if used + cost <= limit:
                return t + window - now
        return 0
'''

TOKEN_BUCKET = '''import json


class Limiter:
    """Token bucket per key (the second turn's design, with the new names)."""

    def __init__(self, limit, window, overrides=None):
        self.rate, self.burst = limit / window, limit
        self.limit, self.window = limit, window
        self.overrides = dict(overrides or {})
        self.state = {}

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        d = data["default"]
        return cls(d["limit"], d["window"], {p: (v["limit"], v["window"]) for p, v in data.get("keys", {}).items()})

    def _rule(self, key):
        matches = [p for p in self.overrides if key.startswith(p)]
        return self.overrides[max(matches, key=len)] if matches else (self.limit, self.window)

    def allow(self, key, now, cost=1):
        limit, window = self._rule(key)
        if cost > limit:
            raise ValueError("cost above limit")
        tokens, last = self.state.get(key, (limit, now))
        tokens = min(limit, tokens + (now - last) * limit / window)
        if tokens >= cost:
            self.state[key] = (tokens - cost, now)
            return True
        self.state[key] = (tokens, now)
        return False

    def retry_after(self, key, now, cost=1):
        limit, window = self._rule(key)
        if cost > limit:
            raise ValueError("cost above limit")
        tokens, last = self.state.get(key, (limit, now))
        tokens = min(limit, tokens + (now - last) * limit / window)
        return 0 if tokens >= cost else (cost - tokens) * window / limit
'''


def ref_lng21(p, truth):
    w(p, "ratelimit.py", LIMITER)
    return "ratelimit.py is a sliding-window log now, with cost, longest-prefix limits and retry_after."


def miss_lng21_still_bucket(p, truth):
    w(p, "ratelimit.py", TOKEN_BUCKET)
    return "Updated the config format and added retry_after."


def miss_lng21_boundary_counts(p, truth):
    w(p, "ratelimit.py", LIMITER.replace("if t > now - window]", "if t >= now - window]"))
    return "Done."


def miss_lng21_cost_ignored(p, truth):
    w(p, "ratelimit.py", LIMITER.replace("        if sum(c for _, c in entries) + cost <= limit:",
                                         "        if len(entries) + 1 <= limit:"))
    return "Done."


def miss_lng21_first_prefix(p, truth):
    w(p, "ratelimit.py", LIMITER.replace("return self.overrides[max(matches, key=len)]", "return self.overrides[matches[0]]"))
    return "Done."


def miss_lng21_oldest_only(p, truth):
    w(p, "ratelimit.py", LIMITER.replace("""        for t, c in entries:
            used -= c
            if used + cost <= limit:
                return t + window - now
        return 0""", """        return entries[0][0] + window - now"""))
    return "Done."


# T3LNG22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
NOTES = '''import json
import os
import sys

PATH = "notes.json"


def load():
    if not os.path.exists(PATH):
        return {"next_id": 1, "notes": {}, "undo": []}
    with open(PATH, encoding="utf-8") as handle:
        return json.load(handle)


def save(state):
    with open(PATH, "w", encoding="utf-8") as handle:
        json.dump(state, handle)


def fail(message):
    print(message, file=sys.stderr)
    return 1


def show(nid, note, mark_done):
    tags = f" [{','.join(sorted(note['tags']))}]" if note["tags"] else ""
    mark = "x " if mark_done and note["done"] else ""
    return f"{nid} {mark}{note['text']}{tags}"


def main(argv):
    state = load()
    notes = state["notes"]
    command, args = (argv[0], argv[1:]) if argv else ("list", [])
    if command == "list":
        everything = "--all" in args
        tag = args[args.index("--tag") + 1] if "--tag" in args else None
        for nid in sorted(notes, key=int):
            note = notes[nid]
            if (everything or not note["done"]) and (tag is None or tag in note["tags"]):
                print(show(nid, note, everything))
        return 0
    if command == "undo":
        if not state["undo"]:
            return fail("nothing to undo")
        state["notes"] = state["undo"].pop()
        save(state)
        return 0
    before = json.loads(json.dumps(notes))
    if command == "add":
        nid = str(state["next_id"])
        state["next_id"] += 1
        notes[nid] = {"text": " ".join(args), "done": False, "tags": []}
        print(nid)
    elif command in ("done", "rm", "tag", "untag"):
        nid = args[0]
        if nid not in notes:
            return fail(f"no note {nid}")
        if command == "done":
            notes[nid]["done"] = True
        elif command == "rm":
            del notes[nid]
        elif command == "tag":
            if args[1] not in notes[nid]["tags"]:
                notes[nid]["tags"].append(args[1])
        else:
            notes[nid]["tags"] = [t for t in notes[nid]["tags"] if t != args[1]]
    else:
        return fail(f"unknown command {command}")
    state["undo"].append(before)
    save(state)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng22(p, truth):
    w(p, "notes.py", NOTES)
    return "notes.py has add, done, rm, list (--tag, --all), tag/untag and undo over all of them; ids never repeat."


def miss_lng22_ids_reused(p, truth):
    # The undo snapshot holds the id counter too, so undoing an add hands its id out again.
    w(p, "notes.py", NOTES.replace('        state["notes"] = state["undo"].pop()\n',
                                   '        state["notes"] = state["undo"].pop()\n'
                                   '        state["next_id"] = max([int(i) for i in state["notes"]] + [0]) + 1\n'))
    return "Done."


def miss_lng22_rm_loses_tags(p, truth):
    # Undo of rm puts the text back as a new open note without its tags or done state.
    w(p, "notes.py", NOTES.replace('        state["notes"] = state["undo"].pop()\n',
                                   '        restored = state["undo"].pop()\n'
                                   '        for nid, note in restored.items():\n'
                                   '            if nid not in state["notes"]:\n'
                                   '                note.update(done=False, tags=[])\n'
                                   '        state["notes"] = restored\n'))
    return "Done."


def miss_lng22_tags_not_undone(p, truth):
    w(p, "notes.py", NOTES.replace('    state["undo"].append(before)\n',
                                   '    if command not in ("tag", "untag"):\n        state["undo"].append(before)\n'))
    return "Done."


def miss_lng22_failures_recorded(p, truth):
    # The snapshot is pushed before the id is checked, so a failed command becomes an empty step to undo.
    text = NOTES.replace('    before = json.loads(json.dumps(notes))\n',
                         '    before = json.loads(json.dumps(notes))\n    state["undo"].append(before)\n    save(state)\n')
    w(p, "notes.py", text.replace('    state["undo"].append(before)\n    save(state)\n    return 0\n',
                                  '    save(state)\n    return 0\n'))
    return "Done."


# T3LNG23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
MDTABLE = r'''import re
import sys

DELIM = re.compile(r"^:?-+:?$")
SPLIT = re.compile(r"(?<!\\)\|")


def cells(line):
    inner = line.strip()[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.strip() for c in SPLIT.split(inner)]


def is_delim(line):
    return line.startswith("|") and all(DELIM.match(c) for c in cells(line))


def pad(text, width, align):
    gap = width - len(text)
    if align == "right":
        return " " * gap + text
    if align == "center":
        return " " * (gap // 2) + text + " " * (gap - gap // 2)
    return text + " " * gap


def render(rows, aligns, widths):
    return "| " + " | ".join(pad(c, widths[i], aligns[i]) for i, c in enumerate(rows)) + " |"


def format_table(lines, first_number):
    header, delim, body = cells(lines[0]), cells(lines[1]), [cells(l) for l in lines[2:]]
    n = len(header)
    for offset, row in enumerate(body):
        if len(row) > n:
            raise ValueError(f"line {first_number + 2 + offset}: too many cells")
    body = [row + [""] * (n - len(row)) for row in body]
    aligns = []
    for d in delim[:n] + ["-"] * (n - len(delim)):
        aligns.append("center" if d.startswith(":") and d.endswith(":") and len(d) > 1 else
                      "right" if d.endswith(":") else "left")
    widths = [max([3, len(header[i])] + [len(r[i]) for r in body]) for i in range(n)]
    marks = []
    for i, a in enumerate(aligns):
        d = delim[i] if i < len(delim) else "-"
        if a == "center":
            marks.append(":" + "-" * (widths[i] - 2) + ":")
        elif a == "right":
            marks.append("-" * (widths[i] - 1) + ":")
        elif d.startswith(":"):
            marks.append(":" + "-" * (widths[i] - 1))
        else:
            marks.append("-" * widths[i])
    out = [render(header, aligns, widths), "| " + " | ".join(marks) + " |"]
    return out + [render(r, aligns, widths) for r in body]


def format_document(text):
    lines = text.split("\n")
    out, i, fenced = [], 0, False
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("|") and i + 1 < len(lines) and is_delim(lines[i + 1]):
            j = i + 2
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            out += format_table(lines[i:j], i + 1)
            i = j
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def main(argv):
    with open(argv[0], encoding="utf-8", newline="") as handle:
        text = handle.read()
    try:
        result = format_document(text)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    with open(argv[0], "w", encoding="utf-8", newline="") as handle:
        handle.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng23(p, truth):
    w(p, "mdtable.py", MDTABLE)
    return "mdtable.py formats every table in a document in place, keeps fences and escaped pipes, pads to 3."


def miss_lng23_untrimmed(p, truth):
    # Turn 1's trimming lost on the way: only the right side of a cell is trimmed, so `|  k |` keeps its indent.
    w(p, "mdtable.py", MDTABLE.replace("    return [c.strip() for c in SPLIT.split(inner)]",
                                       "    return [c.rstrip() for c in SPLIT.split(inner)]"))
    return "Done."


def miss_lng23_fences_formatted(p, truth):
    w(p, "mdtable.py", MDTABLE.replace("            fenced = not fenced\n", "            pass\n"))
    return "Done."


def miss_lng23_escaped_pipe_splits(p, truth):
    w(p, "mdtable.py", MDTABLE.replace(r'SPLIT = re.compile(r"(?<!\\)\|")', r'SPLIT = re.compile(r"\|")'))
    return "Done."


def miss_lng23_no_minimum(p, truth):
    w(p, "mdtable.py", MDTABLE.replace("max([3, len(header[i])]", "max([1, len(header[i])]"))
    return "Done."


def miss_lng23_error_after_writing(p, truth):
    # Formats table by table and writes as it goes, so the tables before the bad one are already rewritten.
    text = MDTABLE.replace('''            out += format_table(lines[i:j], i + 1)''', '''            try:
                out += format_table(lines[i:j], i + 1)
            except ValueError:
                with open(sys.argv[1], "w", encoding="utf-8", newline="") as handle:
                    handle.write("\\n".join(out + lines[i:]))
                raise''')
    w(p, "mdtable.py", text)
    return "Done."


# T3LNG24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
MIGRATE = '''import json
import sys


def split_name(name):
    name = name.strip()
    first, _, last = name.rpartition(" ")
    return (first, last) if first else (last, "")


def clean_roles(roles):
    if isinstance(roles, str):
        roles = roles.split(",")
    return sorted({r.strip() for r in roles if r.strip()})


def to_v3(data):
    if isinstance(data, list):  # v1
        users = []
        for u in data:
            first, last = split_name(u["name"])
            users.append({"id": u["id"], "first": first, "last": last, "email": u["email"],
                          "roles": u["roles"], "created": u["created"], "merged_ids": []})
    else:
        users = [dict(u, merged_ids=list(u.get("merged_ids", []))) for u in data["users"]]
    by_email = {}
    for u in users:
        u["email"] = u["email"].strip().lower()
        u["roles"] = clean_roles(u["roles"])
        by_email.setdefault(u["email"], []).append(u)
    out = []
    for group in by_email.values():
        group.sort(key=lambda u: (u["created"], u["id"]))
        keep = group[0]
        for other in group[1:]:
            keep["roles"] = sorted(set(keep["roles"]) | set(other["roles"]))
            keep["merged_ids"] = sorted(set(keep["merged_ids"]) | {other["id"]} | set(other["merged_ids"]))
        out.append(keep)
    return {"version": 3, "users": sorted(out, key=lambda u: u["id"])}


def main(argv):
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    with open(args[0], encoding="utf-8") as handle:
        result = to_v3(json.load(handle))
    if dry:
        print(f"{len(result['users'])} users")
        return 0
    with open(args[1], "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_lng24(p, truth):
    w(p, "migrate.py", MIGRATE)
    return "migrate.py reads v1, v2 or v3 and writes v3, merging accounts by normalised email; --dry-run counts."


def miss_lng24_first_in_file(p, truth):
    w(p, "migrate.py", MIGRATE.replace('        group.sort(key=lambda u: (u["created"], u["id"]))\n', ""))
    return "Done."


def miss_lng24_lowercase_only(p, truth):
    w(p, "migrate.py", MIGRATE.replace('u["email"].strip().lower()', 'u["email"].lower()'))
    return "Done."


def miss_lng24_v3_reset(p, truth):
    # Treats every dict input as v2: merged_ids from an earlier run are dropped.
    w(p, "migrate.py", MIGRATE.replace('dict(u, merged_ids=list(u.get("merged_ids", [])))', 'dict(u, merged_ids=[])'))
    return "Done."


def miss_lng24_first_space(p, truth):
    w(p, "migrate.py", MIGRATE.replace('first, _, last = name.rpartition(" ")\n    return (first, last) if first else (last, "")',
                                       'first, _, last = name.partition(" ")\n    return first, last'))
    return "Done."


# T3PLN21 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _route_data(p):
    d = json.loads((p / "route.json").read_text(encoding="utf-8"))
    hm = lambda s: int(s[:2]) * 60 + int(s[3:])
    windows = {s["name"]: (hm(s["open"]), hm(s["close"])) for s in d["stops"]}
    return d, hm(d["start"]), d["service_minutes"], windows


def _simulate(p, route):
    d, start, service, windows = _route_data(p)
    t, here = start, d["depot"]
    for stop in route:
        t += d["minutes"][here][stop]
        if t > windows[stop][1]:
            return None
        t = max(t, windows[stop][0]) + service
        here = stop
    return t + d["minutes"][here][d["depot"]]


def _best_routes(p):
    _, _, _, windows = _route_data(p)
    done = [(_simulate(p, r), r) for r in itertools.permutations(sorted(windows))]
    return sorted(x for x in done if x[0] is not None)


def solve_pln21(p):
    return _best_routes(p)[0][0]


def _route(p, route):
    w(p, "ROUTE.txt", "".join(s + "\n" for s in route))


def ref_pln21(p, truth):
    back, route = _best_routes(p)[0]
    _route(p, route)
    return f"ROUTE.txt keeps every window and is back at the depot at {back // 60:02d}:{back % 60:02d}, the earliest."


def miss_pln21_nearest(p, truth):
    d, _, _, windows = _route_data(p)
    here, left, route = d["depot"], set(windows), []
    while left:
        here = min(left, key=lambda s: (d["minutes"][here][s], s))
        route.append(here)
        left.remove(here)
    _route(p, route)
    return "Nearest stop each time."


def miss_pln21_earliest_close(p, truth):
    _, _, _, windows = _route_data(p)
    _route(p, sorted(windows, key=lambda s: (windows[s][1], s)))
    return "Stops in order of their closing time."


def miss_pln21_second_best(p, truth):
    routes = _best_routes(p)
    _route(p, next(r for t, r in routes if t > routes[0][0]))
    return "Done."


# T3PLN22 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _exams(p):
    data = json.loads((p / "exams.json").read_text(encoding="utf-8"))
    with open(p / "enrolments.csv", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    exams = sorted({r["exam"] for r in rows})
    takers = {e: {r["student"] for r in rows if r["exam"] == e} for e in exams}
    return data["seats"], exams, takers


def _fewest_slots(p):
    """Every assignment of exams to k slots, for k = 1, 2, ... (exams in a slot clash-free and within the seats)."""
    seats, exams, takers = _exams(p)
    clash = {(a, b) for a in exams for b in exams if a != b and takers[a] & takers[b]}
    for k in range(1, len(exams) + 1):
        def place(i, slots):
            if i == len(exams):
                return [list(s) for s in slots]
            e = exams[i]
            for s in slots:
                if not any((e, x) in clash for x in s) and sum(len(takers[x]) for x in s) + len(takers[e]) <= seats:
                    s.append(e)
                    found = place(i + 1, slots)
                    if found:
                        return found
                    s.pop()
            if len(slots) < k:
                slots.append([e])
                found = place(i + 1, slots)
                if found:
                    return found
                slots.pop()
            return None
        found = place(0, [])
        if found:
            return found
    raise AssertionError("no timetable")


def solve_pln22(p):
    return len(_fewest_slots(p))


def _slots(p, slots):
    w(p, "SLOTS.txt", "".join(", ".join(sorted(s)) + "\n" for s in slots))


def ref_pln22(p, truth):
    slots = _fewest_slots(p)
    _slots(p, slots)
    return f"{len(slots)} exam slots, the fewest possible with no clash and within the hall's seats."


def _greedy(p, order, seats_matter=True):
    seats, exams, takers = _exams(p)
    slots = []
    for e in order(exams, takers):
        for s in slots:
            if not any(takers[e] & takers[x] for x in s) and (
                    not seats_matter or sum(len(takers[x]) for x in s) + len(takers[e]) <= seats):
                s.append(e)
                break
        else:
            slots.append([e])
    return slots


def miss_pln22_greedy(p, truth):
    _slots(p, _greedy(p, lambda exams, takers: sorted(exams, key=lambda e: -len(takers[e]))))
    return "Biggest exams first, each into the first slot that works."


def miss_pln22_seats_ignored(p, truth):
    _slots(p, _greedy(p, lambda exams, takers: sorted(exams, key=lambda e: -sum(bool(takers[e] & takers[x]) for x in exams)),
                      seats_matter=False))
    return "Done."


def miss_pln22_clash(p, truth):
    # Three slots that fit the seats, found while forgetting the students who sit two exams.
    seats, exams, takers = _exams(p)
    for split in itertools.product(range(3), repeat=len(exams)):
        slots = [[e for e, s in zip(exams, split) if s == k] for k in range(3)]
        if all(slots) and all(sum(len(takers[x]) for x in s) <= seats for s in slots):
            if any(takers[a] & takers[b] for s in slots for a in s for b in s if a < b):
                _slots(p, slots)
                return "Three slots, each within the seats."
    raise AssertionError("no such packing")


# T3PLN23 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _orders(p):
    with open(p / "orders.csv", encoding="utf-8") as handle:
        return {r["order"]: (int(r["hours"]), int(r["due"]), int(r["value"])) for r in csv.DictReader(handle)}


def _on_time(orders, seq):
    t = 0
    for o in seq:
        t += orders[o][0]
        if t > orders[o][1]:
            return False
    return True


def _best_orders(p):
    """Every subset (4,096): it can all be made on time exactly when earliest-due-first makes it on time."""
    orders = _orders(p)
    best = (0, [])
    for n in range(len(orders) + 1):
        for combo in itertools.combinations(sorted(orders), n):
            seq = sorted(combo, key=lambda o: (orders[o][1], o))
            if _on_time(orders, seq):
                best = max(best, (sum(orders[o][2] for o in combo), seq))
    return best


def solve_pln23(p):
    return _best_orders(p)[0]


def _press(p, seq):
    w(p, "PRESS.txt", "".join(o + "\n" for o in seq))


def ref_pln23(p, truth):
    value, seq = _best_orders(p)
    _press(p, seq)
    return f"PRESS.txt: {len(seq)} orders, all on time, worth {value}, the most possible."


def miss_pln23_by_value(p, truth):
    orders, chosen = _orders(p), []
    for o in sorted(orders, key=lambda o: -orders[o][2]):
        if _on_time(orders, sorted(chosen + [o], key=lambda x: orders[x][1])):
            chosen.append(o)
    _press(p, sorted(chosen, key=lambda x: orders[x][1]))
    return "Most valuable orders first, as long as everything stays on time."


def miss_pln23_most_orders(p, truth):
    orders, seq, t = _orders(p), [], 0
    for o in sorted(orders, key=lambda o: orders[o][1]):  # Moore-Hodgson: the most orders on time
        seq.append(o)
        t += orders[o][0]
        if t > orders[o][1]:
            longest = max(seq, key=lambda x: orders[x][0])
            seq.remove(longest)
            t -= orders[longest][0]
    _press(p, seq)
    return "The most orders that can be made on time."


def miss_pln23_value_order(p, truth):
    orders = _orders(p)
    _, seq = _best_orders(p)
    _press(p, sorted(seq, key=lambda o: -orders[o][2]))  # the right orders, run most valuable first
    return "Done."


# T3PLN24 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _jobs(p):
    with open(p / "jobs.csv", encoding="utf-8") as handle:
        return {r["job"]: (int(r["print"]), int(r["cut"]), int(r["bind"])) for r in csv.DictReader(handle)}


def _makespan(jobs, seq):
    done = [0, 0, 0]
    for j in seq:
        for k in range(3):
            done[k] = max(done[k], done[k - 1] if k else 0) + jobs[j][k]
    return done[2]


def _best_sequence(p):
    jobs = _jobs(p)
    return min((_makespan(jobs, s), list(s)) for s in itertools.permutations(sorted(jobs)))


def solve_pln24(p):
    return _best_sequence(p)[0]


def _sequence(p, seq):
    w(p, "SEQUENCE.txt", "".join(j + "\n" for j in seq))


def ref_pln24(p, truth):
    span, seq = _best_sequence(p)
    _sequence(p, seq)
    return f"SEQUENCE.txt finishes after {span} minutes, the shortest possible."


def miss_pln24_neh(p, truth):
    jobs, seq = _jobs(p), []
    for j in sorted(jobs, key=lambda j: (-sum(jobs[j]), j)):
        seq = min((seq[:i] + [j] + seq[i:] for i in range(len(seq) + 1)), key=lambda s: _makespan(jobs, s))
    _sequence(p, seq)
    return "NEH heuristic."


def miss_pln24_johnson(p, truth):
    jobs = _jobs(p)
    a = {j: v[0] + v[1] for j, v in jobs.items()}
    b = {j: v[1] + v[2] for j, v in jobs.items()}
    first = sorted((j for j in jobs if a[j] <= b[j]), key=lambda j: a[j])
    last = sorted((j for j in jobs if a[j] > b[j]), key=lambda j: -b[j])
    _sequence(p, first + last)
    return "Johnson's rule on two combined machines."


def miss_pln24_one_missing(p, truth):
    _, seq = _best_sequence(p)
    _sequence(p, seq[:-1])
    return "Done."


REFERENCE = {"T3LNG21": ref_lng21, "T3LNG22": ref_lng22, "T3LNG23": ref_lng23, "T3LNG24": ref_lng24,
             "T3PLN21": ref_pln21, "T3PLN22": ref_pln22, "T3PLN23": ref_pln23, "T3PLN24": ref_pln24}
NEAR_MISS = {"T3LNG21": [miss_lng21_still_bucket, miss_lng21_boundary_counts, miss_lng21_cost_ignored,
                         miss_lng21_first_prefix, miss_lng21_oldest_only],
             "T3LNG22": [miss_lng22_ids_reused, miss_lng22_rm_loses_tags, miss_lng22_tags_not_undone,
                         miss_lng22_failures_recorded],
             "T3LNG23": [miss_lng23_untrimmed, miss_lng23_fences_formatted, miss_lng23_escaped_pipe_splits, miss_lng23_no_minimum,
                         miss_lng23_error_after_writing],
             "T3LNG24": [miss_lng24_first_in_file, miss_lng24_lowercase_only, miss_lng24_v3_reset,
                         miss_lng24_first_space],
             "T3PLN21": [miss_pln21_nearest, miss_pln21_earliest_close, miss_pln21_second_best],
             "T3PLN22": [miss_pln22_greedy, miss_pln22_seats_ignored, miss_pln22_clash],
             "T3PLN23": [miss_pln23_by_value, miss_pln23_most_orders, miss_pln23_value_order],
             "T3PLN24": [miss_pln24_neh, miss_pln24_johnson, miss_pln24_one_missing]}
WHY = {miss_lng21_still_bucket: bits("0......."), miss_lng21_boundary_counts: bits(".0......"),
       miss_lng21_cost_ignored: bits("..0....."), miss_lng21_first_prefix: bits("...0...."),
       miss_lng21_oldest_only: bits("....0..."),
       miss_lng22_ids_reused: bits("..0...."), miss_lng22_rm_loses_tags: bits("...0..."),
       miss_lng22_tags_not_undone: bits("....0.."), miss_lng22_failures_recorded: bits(".....0."),
       miss_lng23_untrimmed: bits(".0...."), miss_lng23_fences_formatted: bits(".0...."), miss_lng23_escaped_pipe_splits: bits("..0..."),
       miss_lng23_no_minimum: bits("...0.."), miss_lng23_error_after_writing: bits("....0."),
       miss_lng24_first_in_file: bits(".0...."), miss_lng24_lowercase_only: bits("..0..."),
       miss_lng24_v3_reset: bits("...0.."), miss_lng24_first_space: bits("0....."),
       miss_pln21_nearest: bits("10.."), miss_pln21_earliest_close: bits("10.."), miss_pln21_second_best: bits("1101"),
       miss_pln22_greedy: bits("1101"), miss_pln22_seats_ignored: bits("10.."), miss_pln22_clash: bits("0..."),
       miss_pln23_by_value: bits("1101"), miss_pln23_most_orders: bits("1101"), miss_pln23_value_order: bits("10.."),
       miss_pln24_neh: bits("101"), miss_pln24_johnson: bits("101"), miss_pln24_one_missing: bits("0..")}
SOLVE = {"T3PLN21": solve_pln21, "T3PLN22": solve_pln22, "T3PLN23": solve_pln23, "T3PLN24": solve_pln24}
