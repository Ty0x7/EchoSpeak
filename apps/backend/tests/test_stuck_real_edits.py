"""Small repeated edits that each do something new are progress; going over its own lines, or counting, is not (stuck.py).

Before, quoted text and numbers were masked in code files, so translating 60 strings one edit at a time looked like the
same edit 60 times and was stopped as "going in circles" after 31. The same edits in a .md file finished.
"""
from __future__ import annotations

import pytest

from agent.lean import stuck
from agent.lean.provider import ModelTurn
from agent.lean.stuck import Progress
from tests.test_stuck_not_budget import Model, call, drive, step, tool, turn_for, word

ROWS = 60


def edit(progress, path, text):
    return step(progress, "file_edit", {"path": path}, True, "Edited", files={path: text})


def source(rows):
    return "export const strings = {\n" + "\n".join(rows) + "\n}\n"


def english(n):
    return f'  {word(n)}: "English sentence {word(n * 7)}",'


# ── long, repetitive and right: it finishes ─────────────────────────────
@pytest.mark.parametrize("path", ["strings.ts", "strings.md"])
def test_translating_every_string_one_edit_at_a_time_finishes(path):
    rows = [english(n) for n in range(ROWS)]

    def each(p, n):
        rows[n] = f'  {word(n)}: "frase traducida {word(n * 11 + 5)}",'
        return edit(p, path, source(rows))

    progress, verdicts = drive(ROWS, each)
    assert not any(verdicts) and progress.useful == ROWS


@pytest.mark.parametrize("comma", [",", ""])
def test_adding_rows_of_data_one_at_a_time_finishes(comma):
    """With no comma after the last row, each edit also touches the row before it."""
    rows = []

    def each(p, n):
        rows.append(f'  {{ q: "question {word(n * 13)}?", a: {n} }}')
        return edit(p, "quiz.ts", source([",\n".join(rows) + comma]))

    progress, verdicts = drive(ROWS, each)
    assert not any(verdicts) and progress.useful == ROWS


def test_changing_a_different_existing_number_each_time_finishes():
    rows = [f"  speed_{word(n)}: {n}," for n in range(ROWS)]

    def each(p, n):
        rows[n] = f"  speed_{word(n)}: {n + 1000},"
        return edit(p, "tuning.ts", source(rows))

    assert not any(drive(ROWS, each)[1])


def each_line(old, new):
    """Every line that was there, replaced one per step."""
    def edits():
        rows = [old(n) for n in range(ROWS)]
        for n in range(ROWS):
            rows[n] = new(n)
            yield source(rows)
    return edits


def each_row(new):
    """One more row per step."""
    def edits():
        rows = []
        for n in range(200):
            rows.append(new(n))
            yield source(rows)
    return edits


def above_each(line):
    """The same line put above another function per step."""
    def edits():
        rows = [f"function {word(n)}() {{\n  return {n};\n}}" for n in range(ROWS)]
        for n in range(ROWS):
            rows[n] = line + "\n" + rows[n]
            yield source(rows)
    return edits


REAL = {
    "the same line above every function": above_each("@logged"),
    "the same comment above every function": above_each("// checked"),
    "renumbering by one": each_line(lambda n: f"  id: {n},", lambda n: f"  id: {n + 1},"),
    "the same setting in many places": each_line(lambda n: "  timeout: 30,", lambda n: "  timeout: 60,"),
    "the same translation in many places": each_line(lambda n: '  "Yes",', lambda n: '  "Si",'),
    "lines that hold only text": each_line(lambda n: f'"Hello {word(n)}"', lambda n: f'"Hola {word(n)}"'),
    "the same call renamed everywhere": each_line(lambda n: "  self.flush();", lambda n: "  this.flush();"),
    "empty values filled in": each_line(lambda n: f'  {word(n)}: "",', lambda n: f'  {word(n)}: "v{n}",'),
    "rows that differ only in their numbers": each_row(lambda n: f"  {{ id: {n}, score: {n * 7 % 50} }},"),
    "rows made by a formula": each_row(lambda n: f"  {{ id: {n}, score: {n * 7} }},"),
    "records of several lines": each_row(lambda n: f"  {{\n    id: {n},\n    score: {n * n % 90},\n  }},"),
    "a column of measurements": each_row(lambda n: f"  {n * 37 % 211},"),
    "a list of words": each_row(lambda n: f'  "{word(n)}",'),
}


@pytest.mark.parametrize("path", ["a.ts", "a.md"])
@pytest.mark.parametrize("name", REAL)
def test_ordinary_repetitive_work_finishes(name, path):
    progress = Progress()
    assert not any([edit(progress, path, text) for text in REAL[name]()])


def test_a_whole_turn_that_translates_a_file_finishes(tmp_path, monkeypatch):
    from config import config

    for name in ("enable_system_actions", "allow_file_write"):
        monkeypatch.setattr(config, name, True)
    path = tmp_path / "strings.ts"
    rows = [english(n) for n in range(ROWS)]
    path.write_text(source(rows))

    def translate(args):
        rows[args["row"]] = f'  {word(args["row"])}: "frase {word(args["row"] * 11 + 5)}",'
        path.write_text(source(rows))
        return f"translated row {args['row']}"

    monkeypatch.setattr("agent.lean.evidence.observe", lambda name, args, output, meta: (
        [{"kind": "file", "path": str(path), "action": "wrote", "exists": True}], ""), raising=True)
    turn, events = turn_for(Model(lambda n: call(n, "work", row=n - 1) if n <= ROWS else ModelTurn(content="Translated.")),
                            [tool("work", translate, row=0)])
    result = turn.run("Translate every string")
    assert result.success and result.text == "Translated." and "English" not in path.read_text()
    assert not [e for e in events if e["type"] == "progress_check"]


# ── going over its own lines: it stops ──────────────────────────────────
def test_flipping_its_own_line_back_and_forth_is_stuck():
    assert drive(60, lambda p, n: edit(p, "a.ts", source([english(1), f"  mode: '{'dark' if n % 2 else 'light'}',"])))[1][-1] == "stuck"


def test_rewording_the_strings_it_already_translated_is_stuck():
    rows = [english(n) for n in range(5)]

    def each(p, n):
        rows[n % 5] = f'  {word(n % 5)}: "version {word(n)}",'
        return edit(p, "strings.ts", source(rows))

    assert drive(80, each)[1][-1] == "stuck"


def test_adding_a_line_and_taking_it_out_again_is_stuck():
    def each(p, n):
        return edit(p, "a.ts", source([english(1)] + ([f"  retries: {n},"] if n % 2 else [])))

    assert drive(80, each)[1][-1] == "stuck"


def test_the_same_line_put_in_the_same_places_again_is_stuck():
    """Above every line once, taken out, and all over again: a place counts once."""
    rows = [f"  {word(n)}();" for n in range(5)]

    def each(p, n):
        at = n // 2 % 5
        return edit(p, "a.ts", source(rows[:at] + (["  tick();"] if n % 2 == 0 else []) + rows[at:]))

    verdicts = drive(100, each)[1]
    assert verdicts[-1] == "stuck" and len(verdicts) < 50
    assert drive(60, lambda p, n: edit(p, "b.ts", source(["  tick();"] * (n + 1) + rows)))[1][-1] == "stuck"


def test_adding_the_same_line_or_only_comments_again_and_again_is_stuck():
    assert drive(60, lambda p, n: edit(p, "a.ts", source(['  tick(1);'] * (n + 1))))[1][-1] == "stuck"
    assert drive(60, lambda p, n: edit(p, "b.ts", source([f"// try {word(k)}" for k in range(n + 1)])))[1][-1] == "stuck"
    assert drive(60, lambda p, n: edit(p, "c.ts", source([f"  go('a // b');  // try {word(n)}"])))[1][-1] == "stuck"


COUNTING = {
    "debug lines": lambda n: f"  console.log('debug {n}');",
    "assignments": lambda n: f"  x = {n};",
    "the counter twice": lambda n: f"  x{n} = {n};",
    "python": lambda n: f"print('still checking {n}')",
    "notes": lambda n: f"- note {n}",
    "counting down in tens": lambda n: f"  left({9000 - 10 * n});",
    "a time of day": lambda n: f"  // x\n  log('checked at 10:{n // 60:02}:{n % 60:02}');",
    "a date and time": lambda n: f"  log('at 2026-01-01T10:{n * 7 // 60:02}:{n * 7 % 60:02}');",
    "a date and time with a space": lambda n: f"  log('at 2026-01-01 10:{n * 7 // 60:02}:{n * 7 % 60:02}.{n % 10}');",
    "two kinds in turn": lambda n: f"  a({n});" if n % 2 else f"  b({7 * n});",
    "three lines a step": lambda n: "\n".join(f"  tick({k});" for k in range(3 * n, 3 * n + 3)),
}


@pytest.mark.parametrize("path", ["a.ts", "a.md"])
@pytest.mark.parametrize("name", COUNTING)
def test_adding_lines_that_only_count_is_stuck(name, path):
    progress, rows = Progress(), []
    for n in range(80):
        rows.append(COUNTING[name](n))
        if edit(progress, path, source(rows)) == "stuck":
            break
    assert n < 40 and "put back or reword" in progress.reason()


def test_each_line_it_found_counts_once_and_no_more():
    """Also in a file it wrote itself a moment ago: filling in a skeleton is work, a second round over it is not."""
    rows = [english(n) for n in range(40)]
    progress = Progress()
    step(progress, "file_write", {"path": "new.ts"}, True, "Wrote", files={"new.ts": source(rows)})
    verdicts = []
    for n in range(120):
        rows[n % 40] = f'  {word(n % 40)}: "wording {word(n * 11 + 5)}",'
        verdicts.append(edit(progress, "new.ts", source(rows)))
    assert not any(verdicts[:40]) and verdicts.index("stuck") < 72


def test_counting_in_a_file_too_long_to_read_whole_is_stuck():
    """Each line added near the top pushes one out at the end of what is read: that is not a line it replaced."""
    body = [f"  {word(n)}_{n}: load({n})," for n in range(12_000)]
    rows, progress = [], Progress()
    for n in range(60):
        rows.append(f"  x = {n};")
        if edit(progress, "big.ts", source(rows + body)[:stuck.MAX_TEXT]) == "stuck":
            break
    assert n < 40


def test_new_rows_while_the_same_check_keeps_failing_are_still_stuck():
    rows = []

    def each(p, n):
        rows.append(f'  {{ q: "question {word(n)}" }},')
        edit(p, "quiz.ts", source(rows))
        return step(p, "terminal", {"command": "npm test"}, False, "1 failed: quiz is not defined", check=True)

    assert drive(60, each)[1][-1] == "stuck"
