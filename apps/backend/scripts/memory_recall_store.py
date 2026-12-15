"""Build the synthetic memory store for the recall test (campaign c1, A3). No private data: every fact is made up.

    python scripts/memory_recall_store.py OUT.json [--seed 1214]

The store has 1,000 account memories in ten everyday topics. Forty facts appear twice: an old version and, later, a
newer one that changes it ("I moved my dentist appointment to ..."), both still active, as happens when a fact is
corrected in a new sentence instead of through an update. Twenty more memories sit in other projects or sessions:
they must never come back to a question asked outside that project or session.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

FIRST = ["Maya", "Jonah", "Priya", "Tomasz", "Lena", "Omar", "Sofia", "Hiro", "Amara", "Felix", "Ines", "Dario",
         "Nadia", "Kofi", "Greta", "Luis", "Yara", "Bram", "Mei", "Oskar", "Talia", "Ravi", "Elif", "Joaquin",
         "Saoirse", "Anouk", "Wren", "Idris", "Leila", "Mateo", "Freya", "Kenji", "Zara", "Emil", "Noor", "Rafael"]
LAST = ["Okafor", "Lindqvist", "Moreau", "Kowalski", "Haddad", "Tanaka", "Brennan", "Castillo", "Novak", "Achebe",
        "Fischer", "Rossi", "Delgado", "Varga", "Nakamura", "Quinn", "Abara", "Holm", "Petrov", "Sato"]
CITIES = ["Lisbon", "Tucson", "Ghent", "Halifax", "Kyoto", "Asheville", "Bergen", "Valparaiso", "Dunedin", "Bologna",
          "Tallinn", "Boise", "Cork", "Oaxaca", "Leipzig", "Hobart", "Porto", "Quebec City", "Reno", "Split"]
RELATIONS = ["sister", "brother", "cousin", "neighbour", "manager", "landlord", "best friend", "dentist", "physio",
             "accountant", "piano teacher", "climbing partner", "aunt", "uncle", "godson", "flatmate"]
FOODS = ["oat milk", "coriander", "blue cheese", "anchovies", "olives", "mushrooms", "pickled ginger", "liquorice",
         "grapefruit", "chickpeas", "raw onion", "tarragon", "sardines", "beetroot", "kimchi", "fennel"]
DISHES = ["shakshuka", "pho", "mapo tofu", "risotto", "dal makhani", "pierogi", "ramen", "paella", "bibimbap",
          "goulash", "laksa", "moussaka", "tacos al pastor", "jollof rice", "khachapuri", "pad see ew"]
DEVICES = ["laptop", "e-reader", "router", "printer", "drone", "smartwatch", "tablet", "NAS box", "turntable",
           "espresso machine", "robot vacuum", "3D printer", "camera", "headphones", "monitor", "keyboard"]
BRANDS = ["Brightline", "Corvo", "Halden", "Ostra", "Pellet", "Quorra", "Ravel", "Sundial", "Tamsin", "Umbra",
          "Vesper", "Wexford", "Yonder", "Zephyr", "Arlo", "Bexley"]
HOBBIES = ["bouldering", "sourdough baking", "birdwatching", "watercolour", "chess", "trail running", "pottery",
           "kayaking", "woodworking", "salsa dancing", "astronomy", "beekeeping", "knitting", "fencing", "archery",
           "calligraphy"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
TIMES = ["6:30", "7:15", "7:45", "8:10", "9:00", "12:30", "17:20", "18:05", "19:40", "20:15"]
COLOURS = ["teal", "mustard", "charcoal", "burgundy", "sage", "navy", "coral", "ochre", "lilac", "olive"]
PROJECTS = ["garden shed", "bathroom tiling", "family cookbook", "wedding slideshow", "bike rebuild", "podcast",
            "tax return", "board game prototype", "home studio", "allotment plan", "language exchange app",
            "photo archive", "novel draft", "choir website", "van conversion", "quilt"]
AILMENTS = ["a sore left knee", "hay fever", "a pollen allergy", "lower back pain", "migraines", "a penicillin allergy",
            "a lactose intolerance", "tennis elbow", "eczema", "a shellfish allergy"]
MEDS = ["cetirizine", "ibuprofen", "vitamin D", "magnesium", "an iron supplement", "loratadine", "omega-3",
        "a steroid nasal spray"]
STREAMING = ["a mystery series", "a cooking show", "a nature documentary", "a space opera", "a period drama",
             "a sitcom", "a heist thriller", "a anime about chefs"]


def _name(rng):
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def _templates():
    """(topic, function(rng) -> (subject, sentence)). The subject keeps two facts from saying the same thing."""
    return [
        ("people", lambda r: (lambda n, rel: (f"{rel}:{n}", f"My {rel} is {n}."))(_name(r), r.choice(RELATIONS))),
        ("people", lambda r: (lambda n, c: (f"lives:{n}", f"{n} lives in {c} now."))(_name(r), r.choice(CITIES))),
        ("people", lambda r: (lambda n, m, d: (f"bday:{n}", f"{n}'s birthday is on {m} {d}."))(
            _name(r), r.choice(["March", "June", "October", "January", "August", "May"]), r.randint(1, 28))),
        ("people", lambda r: (lambda n, h: (f"hobby:{n}", f"{n} is really into {h}."))(_name(r), r.choice(HOBBIES))),
        ("food", lambda r: (lambda f: (f"dislike:{f}", f"I can't stand {f}; leave it out of recipes."))(r.choice(FOODS))),
        ("food", lambda r: (lambda d, n: (f"cooks:{d}:{n}", f"{n} makes the best {d} I have ever had."))(
            r.choice(DISHES), _name(r))),
        ("food", lambda r: (lambda d, w: (f"cook-day:{d}", f"I cook {d} every {w} night."))(r.choice(DISHES), r.choice(WEEKDAYS))),
        ("devices", lambda r: (lambda d, b, y: (f"device:{d}", f"My {d} is a {b} I bought in {y}."))(
            r.choice(DEVICES), r.choice(BRANDS), r.randint(2016, 2026))),
        ("devices", lambda r: (lambda d, n: (f"pw-hint:{d}", f"The {d} is on the shelf next to {n}'s photo."))(
            r.choice(DEVICES), _name(r))),
        ("devices", lambda r: (lambda d, c: (f"colour:{d}", f"I painted the {d} stand {c}."))(r.choice(DEVICES), r.choice(COLOURS))),
        ("hobbies", lambda r: (lambda h, w, t: (f"hobby-time:{h}", f"I do {h} on {w}s at {t}."))(
            r.choice(HOBBIES), r.choice(WEEKDAYS), r.choice(TIMES))),
        ("hobbies", lambda r: (lambda h, n: (f"hobby-with:{h}", f"I go {h} with {n}."))(r.choice(HOBBIES), _name(r))),
        ("travel", lambda r: (lambda c, m: (f"trip:{c}", f"I'm planning a trip to {c} in {m}."))(
            r.choice(CITIES), r.choice(["April", "July", "September", "December", "February"]))),
        ("travel", lambda r: (lambda c, n: (f"visited:{c}:{n}", f"I visited {c} with {n} and loved the old harbour."))(
            r.choice(CITIES), _name(r))),
        ("schedule", lambda r: (lambda w, t, n: (f"meet:{w}:{n}", f"I meet {n} for coffee on {w}s at {t}."))(
            r.choice(WEEKDAYS), r.choice(TIMES), _name(r))),
        ("schedule", lambda r: (lambda w, t: (f"bins:{w}", f"The recycling goes out on {w} before {t}."))(
            r.choice(WEEKDAYS), r.choice(TIMES))),
        ("work", lambda r: (lambda p, n: (f"project:{p}", f"I'm working on the {p} with {n}."))(r.choice(PROJECTS), _name(r))),
        ("work", lambda r: (lambda p, m: (f"deadline:{p}", f"The {p} is due at the end of {m}."))(
            r.choice(PROJECTS), r.choice(["March", "June", "October", "November", "January"]))),
        ("health", lambda r: (lambda a: (f"ailment:{a}", f"I have {a}."))(r.choice(AILMENTS))),
        ("health", lambda r: (lambda m, t: (f"med:{m}", f"I take {m} every morning at {t}."))(r.choice(MEDS), r.choice(TIMES))),
        ("home", lambda r: (lambda c, room: (f"paint:{room}", f"The {room} walls are {c}."))(
            r.choice(COLOURS), r.choice(["kitchen", "hallway", "bedroom", "study", "bathroom", "porch"]))),
        ("home", lambda r: (lambda n, w: (f"cleaner:{n}", f"{n} comes to water the plants every {w}."))(_name(r), r.choice(WEEKDAYS))),
        ("media", lambda r: (lambda s, n: (f"watch:{s}:{n}", f"I'm watching {s} with {n}."))(r.choice(STREAMING), _name(r))),
    ]


# Changed facts: (subject, old sentence, newer sentence). The newer one corrects the old one in plain words.
def _changes(rng):
    out = []
    for _ in range(400):
        kind = rng.randrange(6)
        n = _name(rng)
        if kind == 0:
            a, b = rng.sample(CITIES, 2)
            out.append((f"lives:{n}", f"{n} lives in {a}.", f"{n} moved from {a} to {b} last month."))
        elif kind == 1:
            rel = rng.choice(RELATIONS)
            m = _name(rng)
            out.append((f"{rel}:me", f"My {rel} is {n}.", f"I switched {rel}s: it's {m} now, not {n}."))
        elif kind == 2:
            w1, w2 = rng.sample(WEEKDAYS, 2)
            out.append((f"meet:{n}", f"I meet {n} for coffee on {w1}s.", f"Coffee with {n} moved from {w1}s to {w2}s."))
        elif kind == 3:
            d = rng.choice(DEVICES)
            b1, b2 = rng.sample(BRANDS, 2)
            out.append((f"device:{d}", f"My {d} is a {b1}.", f"I replaced my {b1} {d} with a {b2} one."))
        elif kind == 4:
            p = rng.choice(PROJECTS)
            m1, m2 = rng.sample(["March", "June", "October", "November", "January", "May"], 2)
            out.append((f"deadline:{p}", f"The {p} is due at the end of {m1}.",
                        f"The {p} deadline slipped from {m1} to the end of {m2}."))
        else:
            med = rng.choice(MEDS)
            t1, t2 = rng.sample(TIMES, 2)
            out.append((f"med:{med}", f"I take {med} at {t1}.", f"My doctor moved my {med} from {t1} to {t2}."))
    return out


def build(seed: int = 1214) -> dict:
    rng = random.Random(seed)
    templates = _templates()
    seen_subjects, seen_text = set(), set()
    changes = []
    for subject, old, new in _changes(rng):
        if subject in seen_subjects or old in seen_text or new in seen_text:
            continue
        seen_subjects.add(subject)
        seen_text.update((old, new))
        changes.append((subject, old, new))
        if len(changes) == 40:
            break
    singles = []
    tries = 0
    while len(singles) < 1000 - 80:
        tries += 1
        if tries > 200_000:
            raise RuntimeError("the templates can't make enough distinct facts")
        topic, make = rng.choice(templates)
        subject, text = make(rng)
        if subject in seen_subjects or text in seen_text:
            continue
        seen_subjects.add(subject)
        seen_text.add(text)
        singles.append((topic, text))
    # Order of saving: singles and old versions interleaved, every newer version after its old one.
    rows = [{"id": f"m{n:04d}", "text": t, "topic": topic, "scope": "account"} for n, (topic, t) in enumerate(singles)]
    olds = [{"id": f"c{n:02d}-old", "text": old, "topic": "changed", "scope": "account", "subject": s}
            for n, (s, old, _new) in enumerate(changes)]
    news = [{"id": f"c{n:02d}-new", "text": new, "topic": "changed", "scope": "account", "subject": s,
             "replaces": f"c{n:02d}-old"} for n, (s, _old, new) in enumerate(changes)]
    order = rows + olds
    rng.shuffle(order)
    # Each newer version goes at a random place after its old one. The places come from their own seeded generator,
    # so the main one draws exactly what it drew before and the rows themselves (and the hidden ones) stay the same.
    place = random.Random(f"{seed}:newer-after-old")
    for new in news:
        after = next(i for i, row in enumerate(order) if row["id"] == new["replaces"])
        order.insert(place.randint(after + 1, len(order)), new)
    hidden = []
    for n in range(20):
        while True:   # a fresh template each try: some run out of distinct subjects
            topic, make = rng.choice(templates)
            subject, text = make(rng)
            if subject not in seen_subjects and text not in seen_text:
                break
        seen_subjects.add(subject)
        seen_text.add(text)
        if n % 2:
            hidden.append({"id": f"h{n:02d}", "text": text, "topic": topic, "scope": "project",
                           "project_id": f"proj-{n:02d}", "project_path": f"/lab/projects/p{n:02d}"})
        else:
            hidden.append({"id": f"h{n:02d}", "text": text, "topic": topic, "scope": "session",
                           "thread_id": f"thread-other-{n:02d}"})
    return {"seed": seed, "memories": order, "out_of_scope": hidden}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1214)
    args = ap.parse_args()
    store = build(args.seed)
    Path(args.out).write_text(json.dumps(store, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(store["memories"]), "memories,", len(store["out_of_scope"]), "out of scope")


if __name__ == "__main__":
    main()
