"""Small repeated edits that each do something new are progress; an agent going over its own lines is not (stuck.py).

Before, quoted text and numbers were masked in code files, so translating 60 strings one edit at a time looked like the
same edit 60 times and was stopped as "going in circles" after 31. The same edits in a .md file finished.
"""
from __future__ import annotations

import pytest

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


def test_adding_the_same_line_or_only_comments_again_and_again_is_stuck():
    assert drive(60, lambda p, n: edit(p, "a.ts", source(['  tick(1);'] * (n + 1))))[1][-1] == "stuck"
    assert drive(60, lambda p, n: edit(p, "b.ts", source([f"// try {word(k)}" for k in range(n + 1)])))[1][-1] == "stuck"
    assert drive(60, lambda p, n: edit(p, "c.ts", source([f"  go('a // b');  // try {word(n)}"])))[1][-1] == "stuck"


def test_rewording_a_file_it_wrote_itself_line_by_line_is_stuck():
    rows = [english(n) for n in range(ROWS)]
    progress = Progress()
    progress.made.add("new.ts")             # it was not there when the request began
    edit(progress, "new.ts", source(rows))
    verdicts = []
    for n in range(ROWS):
        rows[n] = f'  {word(n)}: "another wording {word(n * 11 + 5)}",'
        verdicts.append(edit(progress, "new.ts", source(rows)))
    assert "stuck" in verdicts


def test_new_rows_while_the_same_check_keeps_failing_are_still_stuck():
    rows = []

    def each(p, n):
        rows.append(f'  {{ q: "question {word(n)}" }},')
        edit(p, "quiz.ts", source(rows))
        return step(p, "terminal", {"command": "npm test"}, False, "1 failed: quiz is not defined", check=True)

    assert drive(60, each)[1][-1] == "stuck"
