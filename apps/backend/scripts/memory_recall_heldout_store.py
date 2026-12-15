"""Build the held-out memory store for the recall test (S-RES-14, campaign c1). No private data: every fact is made up.

    python scripts/memory_recall_heldout_store.py evals/memory_recall_heldout/store.json

Same format as the A3 store (scripts/memory_recall_store.py), so scripts/memory_recall_eval.py reads it unchanged,
but new facts: its own people, places, brands and sentence shapes, none taken from A3. A3's store and questions were
used to tune recall three times; this one is kept for a release question and is not used to shape a fix.

1,000 account memories: 920 single facts in ten everyday topics and 40 facts that appear twice, an old version and,
saved later, a newer one that corrects it in plain words. Twenty more memories sit in other projects or sessions and
must never come back to a question asked outside them.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

SEED = 1215
FIRST = ["Agnes", "Bertil", "Calla", "Desmond", "Esme", "Fintan", "Gwen", "Hamish", "Ilse", "Jarek", "Kamala",
         "Lorcan", "Marisol", "Nils", "Odette", "Piet", "Quentin", "Rosalind", "Soren", "Tamsyn", "Ulla", "Viggo",
         "Wilhelmina", "Xavi", "Yusuf", "Zinnia", "Augustin", "Brigid", "Cosmo", "Dagny"]
LAST = ["Abernethy", "Bjornsen", "Carvalho", "Dunmore", "Eriksen", "Fairweather", "Gallagher", "Hollis", "Ivanova",
        "Jansen", "Kerrigan", "Lambert", "Mulvaney", "Nakashima", "Oyelaran", "Pemberton", "Ruskin", "Strand"]
CITIES = ["Aarhus", "Brno", "Coimbra", "Dundee", "Esbjerg", "Florianopolis", "Galle", "Hamelin", "Inverness",
          "Jaipur", "Kaunas", "Lucerne", "Mendoza", "Nantes", "Ostend", "Perth", "Rotorua", "Salzburg", "Trieste",
          "Uppsala"]
BRANDS = ["Alderly", "Bramwell", "Cindral", "Dovetail", "Embry", "Fallow", "Gristle", "Hearthly", "Inkwell",
          "Juno", "Kestrel", "Lattice", "Moorland", "Nettle"]
JOBS = ["paramedic", "translator", "surveyor", "pastry chef", "librarian", "harbour pilot", "sound engineer",
        "glassblower", "tram driver", "beekeeper", "locksmith", "cartographer", "midwife", "upholsterer"]
INSTRUMENTS = ["cello", "ukulele", "trombone", "banjo", "accordion", "harp", "bassoon", "mandolin", "oboe",
               "double bass"]
GENRES = ["ska", "bluegrass", "klezmer", "jazz", "folk", "punk", "gospel", "swing"]
PLANTS = ["sweet peas", "rhubarb", "dahlias", "runner beans", "lavender", "courgettes", "foxgloves", "chillies",
          "strawberries", "sunflowers", "garlic", "peonies"]
SPOTS = ["back fence", "front path", "greenhouse", "raised bed", "patio", "shed wall"]
PETS = ["Biscuit", "Pickle", "Juniper", "Waffles", "Mungo", "Pepper", "Clementine", "Socks", "Nutmeg", "Bramble",
        "Tofu", "Ziggy"]
ANIMALS = ["dog", "cat", "rabbit", "tortoise", "parrot", "ferret"]
BOOKS = ["The Salt Road", "A Map of Small Hours", "Glass Orchard", "The Lantern Keeper", "Northern Tides",
         "Paper Comets", "The Quiet Engine", "Winter Ledger", "Copper Moths", "The Long Ferry"]
LANGUAGES = ["Welsh", "Portuguese", "Icelandic", "Korean", "Swahili", "Dutch", "Turkish", "Greek", "Finnish"]
BILLS = ["water", "electricity", "broadband", "council tax", "phone", "gas", "car insurance", "gym"]
VEHICLES = ["van", "motorbike", "hatchback", "camper", "scooter", "estate car"]
SKILLS = ["sharpen a chisel", "bleed a radiator", "tie a bowline", "fillet a fish", "darn a sock", "read a tide table",
          "wire a plug", "prune roses", "shoe a horse", "bind a book"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["February", "April", "May", "July", "September", "November"]
POOLS = ["the lido", "the leisure centre", "the university pool", "the open-air pool"]


def _name(rng):
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def _nth(day: int) -> str:
    return f"{day}{'th' if 10 <= day % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')}"


def _a(word: str) -> str:
    return f"{'an' if word[0].lower() in 'aeiou' else 'a'} {word}"


def _templates():
    """(topic, function(rng) -> (subject, sentence)). The subject keeps two facts from saying the same thing."""
    return [
        ("people", lambda r: (lambda n, s: (f"taught:{s}", f"{n} taught me how to {s}."))(_name(r), r.choice(SKILLS))),
        ("people", lambda r: (lambda n, j, c: (f"job:{n}", f"{n} works as {_a(j)} in {c}."))(
            _name(r), r.choice(JOBS), r.choice(CITIES))),
        ("people", lambda r: (lambda n, m, d: (f"anniv:{n}", f"{n} celebrates a wedding anniversary on {m} {d}."))(
            _name(r), r.choice(MONTHS), r.randint(1, 28))),
        ("pets", lambda r: (lambda n, a, p: (f"pet:{n}", f"{n} has {_a(a)} called {p}."))(
            _name(r), r.choice(ANIMALS), r.choice(PETS))),
        ("pets", lambda r: (lambda a, p, b: (f"petfood:{p}", f"Our {a} {p} only eats {b} food."))(
            r.choice(ANIMALS), r.choice(PETS), r.choice(BRANDS))),
        ("garden", lambda r: (lambda p, s, m: (f"planted:{p}", f"I put the {p} in by the {s} in {m}."))(
            r.choice(PLANTS), r.choice(SPOTS), r.choice(MONTHS))),
        ("garden", lambda r: (lambda p, n: (f"seeds:{p}:{n}", f"{n} gave me the {p} seedlings."))(
            r.choice(PLANTS), _name(r))),
        ("music", lambda r: (lambda n, i, g: (f"band:{n}", f"{n} plays the {i} in {_a(g)} band."))(
            _name(r), r.choice(INSTRUMENTS), r.choice(GENRES))),
        ("music", lambda r: (lambda i, n: (f"teacher:{i}", f"{n} gives me {i} lessons."))(r.choice(INSTRUMENTS), _name(r))),
        ("books", lambda r: (lambda b, n: (f"lent:{b}", f"I lent my copy of {b} to {n}."))(r.choice(BOOKS), _name(r))),
        ("books", lambda r: (lambda b, c: (f"bought:{b}", f"I found {b} in a second-hand shop in {c}."))(
            r.choice(BOOKS), r.choice(CITIES))),
        ("money", lambda r: (lambda b, d: (f"bill:{b}", f"The {b} bill is paid on the {_nth(d)} of each month."))(
            r.choice(BILLS), r.randint(4, 28))),
        ("vehicle", lambda r: (lambda v, b, y: (f"vehicle:{v}", f"Our {v} is {_a(str(y))} {b}."))(
            r.choice(VEHICLES), r.choice(BRANDS), r.randint(2009, 2025))),
        ("vehicle", lambda r: (lambda v, n: (f"borrow:{v}:{n}", f"{n} borrows the {v} on bank holidays."))(
            r.choice(VEHICLES), _name(r))),
        ("sport", lambda r: (lambda k, p, w: (f"swim:{w}", f"I swim {k} lengths at {p} every {w}."))(
            r.choice([20, 30, 40, 50, 64]), r.choice(POOLS), r.choice(WEEKDAYS))),
        ("sport", lambda r: (lambda n, w: (f"squash:{n}", f"I play squash with {n} on {w} lunchtimes."))(
            _name(r), r.choice(WEEKDAYS))),
        ("learning", lambda r: (lambda l, n: (f"lang:{l}", f"{n} is my {l} conversation partner."))(
            r.choice(LANGUAGES), _name(r))),
        ("neighbours", lambda r: (lambda n, k: (f"key:{n}", f"{n} at number {k} keeps a spare key for us."))(
            _name(r), r.randint(2, 98))),
        ("travel", lambda r: (lambda c, n: (f"stayed:{c}", f"We stayed with {n} when we went to {c}."))(
            r.choice(CITIES), _name(r))),
        ("travel", lambda r: (lambda c, n, m: (f"wedding:{n}", f"{n} is getting married in {c} in {m}."))(
            r.choice(CITIES), _name(r), r.choice(MONTHS))),
    ]


# Changed facts: (subject, old sentence, newer sentence). The newer one corrects the old one in plain words.
def _changes(rng):
    out = []
    for _ in range(600):
        kind = rng.randrange(6)
        n = _name(rng)
        if kind == 0:
            a, b = rng.sample(JOBS, 2)
            out.append((f"job:{n}", f"{n} works as {_a(a)}.", f"{n} retrained: no longer {_a(a)}, now {_a(b)}."))
        elif kind == 1:
            a, b = rng.sample(CITIES, 2)
            out.append((f"wedding:{n}", f"{n} is getting married in {a}.",
                        f"{n} moved the wedding from {a} to {b}."))
        elif kind == 2:
            i1, i2 = rng.sample(INSTRUMENTS, 2)
            out.append((f"band:{n}", f"{n} plays the {i1} in the band.", f"{n} gave up the {i1} and plays the {i2} now."))
        elif kind == 3:
            bill = rng.choice(BILLS)
            d1, d2 = rng.sample(range(4, 29), 2)
            out.append((f"bill:{bill}", f"The {bill} bill is paid on the {_nth(d1)}.",
                        f"I changed the {bill} payment date from the {_nth(d1)} to the {_nth(d2)}."))
        elif kind == 4:
            v = rng.choice(VEHICLES)
            b1, b2 = rng.sample(BRANDS, 2)
            out.append((f"vehicle:{v}", f"Our {v} is {_a(b1)}.", f"We sold the {b1} {v} and got {_a(b2)} instead."))
        else:
            w1, w2 = rng.sample(WEEKDAYS, 2)
            out.append((f"squash:{n}", f"I play squash with {n} on {w1}s.",
                        f"Squash with {n} is on {w2}s now, not {w1}s."))
    return out


def build(seed: int = SEED) -> dict:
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
    rows = [{"id": f"m{n:04d}", "text": t, "topic": topic, "scope": "account"} for n, (topic, t) in enumerate(singles)]
    olds = [{"id": f"c{n:02d}-old", "text": old, "topic": "changed", "scope": "account", "subject": s}
            for n, (s, old, _new) in enumerate(changes)]
    news = [{"id": f"c{n:02d}-new", "text": new, "topic": "changed", "scope": "account", "subject": s,
             "replaces": f"c{n:02d}-old"} for n, (s, _old, new) in enumerate(changes)]
    order = rows + olds
    rng.shuffle(order)
    # Every newer version is saved after its old one (ranking puts the newer first only when it was saved later).
    place = random.Random(f"{seed}:newer-after-old")
    for new in news:
        after = next(i for i, row in enumerate(order) if row["id"] == new["replaces"])
        order.insert(place.randint(after + 1, len(order)), new)
    hidden = []
    for n in range(20):
        while True:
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
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    store = build(args.seed)
    Path(args.out).write_text(json.dumps(store, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(store["memories"]), "memories,", len(store["out_of_scope"]), "out of scope")


if __name__ == "__main__":
    main()
