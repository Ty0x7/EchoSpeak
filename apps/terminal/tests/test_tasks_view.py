"""The Tasks checklist in the TUI (card L3, tasks-design-1215 SPEC 3.9): wording shared with the app, the window,
the live section, Ctrl+T, /tasks and the end line. The words are held to one fixture the app's test reads too
(apps/web/src/lean/tasks.fixtures.json)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from echospeak_cli.render import Renderer  # noqa: E402
from echospeak_cli.tui import tasks as TK  # noqa: E402
from echospeak_cli.tui.state import Run  # noqa: E402
from echospeak_cli.tui.theme import Glyphs  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[2] / "web" / "src" / "lean" / "tasks.fixtures.json"
CASES = json.loads(FIXTURE.read_text())["cases"]


def _item(n, status, text=None, **more):
    return {"n": n, "text": text or f"Step {n}", "status": status, **more}


def test_the_shared_wording_fixture_matches():
    assert CASES
    for case in CASES:
        snap = case["snapshot"]
        rows, more = TK.window(snap)
        got = {"header": TK.header(snap), "one_row": TK.one_row(snap), "end_line": TK.end_line(snap),
               "rows": [TK.row_text(i) for i in rows], "status": [i["status"] for i in rows],
               "more": TK.more_text(more) if more else ""}
        assert got == case["expect"], case["name"]


def test_a_lower_revision_never_replaces_a_newer_one_and_a_new_list_does():
    a = {"list_id": "x", "revision": 3, "items": [_item(1, "done")]}
    assert TK.accept(a, {"list_id": "x", "revision": 2, "items": []}) is a
    b = {"list_id": "y", "revision": 1, "items": [_item(1, "pending")]}
    assert TK.accept(a, b) is b
    assert TK.accept(a, None) is a and TK.accept(a, {"items": "no"}) is a


def test_the_run_keeps_the_newest_snapshot_and_says_the_end_once():
    run = Run("r", 0.0, glyphs=Glyphs())
    live = {"type": "task_list", "list_id": "x", "revision": 1, "state": "active", "done": 0, "total": 2,
            "items": [_item(1, "in_progress"), _item(2, "pending")]}
    assert run.feed(live, 1.0) == []
    stopped = dict(live, revision=2, state="stopped", reason="step limit", done=1,
                   items=[_item(1, "done"), _item(2, "pending")])
    out = run.feed(stopped, 61.0)
    assert [b.text for b in out] == ["Tasks 1 of 2 · stopped: step limit · say continue"]
    assert run.feed(dict(stopped), 62.0) == []                       # the same revision again: nothing
    done = dict(live, revision=3, state="finished", done=2, total=2,
                items=[_item(1, "done"), _item(2, "done")])
    out = run.feed(done, 120.0)
    assert [b.text for b in out] == ["Tasks 2 of 2 done · 1m 59s"]


def test_a_stale_event_is_ignored_by_the_run():
    run = Run("r", 0.0, glyphs=Glyphs())
    run.feed({"type": "task_list", "list_id": "x", "revision": 5, "state": "active", "done": 1, "total": 2,
              "items": [_item(1, "done"), _item(2, "in_progress")]}, 1.0)
    run.feed({"type": "task_list", "list_id": "x", "revision": 4, "state": "active", "done": 0, "total": 2,
              "items": [_item(1, "in_progress"), _item(2, "pending")]}, 2.0)
    assert run.tasks["revision"] == 5


def test_full_lines_show_notes_and_why_a_step_was_dropped():
    snap = {"state": "active", "done": 1, "total": 2, "items": [
        _item(1, "done", notes=["resize() ran first"]), _item(2, "dropped", reason="you declined terminal"),
        _item(3, "pending")]}
    lines = TK.full_lines(snap, Glyphs())
    assert lines[0] == "Tasks 1 of 2"
    assert any("resize() ran first" in line for line in lines)
    assert "2 Step 2 · dropped: you declined terminal" in " ".join(lines)


def test_the_plain_renderer_prints_one_line_per_change_in_the_same_words():
    snap = {"type": "task_list", "list_id": "x", "revision": 2, "state": "active", "change": "ticked", "done": 3,
            "total": 8, "items": [_item(4, "in_progress", "Add the restart key")]}
    assert "Tasks 3 of 8 · Add the restart key" in "".join(Renderer().feed(snap))
    assert "".join(Renderer().feed(dict(snap, change="noted"))) == ""


# ── /tasks and ctrl+t in the app ──────────────────────────────────────────────────────────────────────────────────
def test_the_tasks_command_prints_the_list_and_ctrl_t_is_bound():
    import asyncio

    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from tests.test_layout_matrix import make_tui

    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, _ = make_tui()
        keys = {tuple(getattr(k, "value", k) for k in b.keys) for b in tui.app.key_bindings.bindings}
        assert ("c-t",) in keys
        shown = []
        tui.emit = lambda *blocks, **kw: shown.extend(blocks)
        tui.last_tasks = {"state": "active", "done": 1, "total": 2,
                          "items": [_item(1, "done", notes=["kept this"]), _item(2, "in_progress")]}
        asyncio.run(tui.cmd_tasks([]))
        text = "\n".join(b.text for b in shown)
        assert "Tasks 1 of 2" in text and "kept this" in text and "◉ 2 Step 2" in text


def test_tasks_prints_only_the_newest_notes_and_a_bounded_number_of_lines():
    notes = [f"note {k}" for k in range(12)]
    snap = {"state": "active", "done": 0, "total": 60,
            "items": [_item(1, "in_progress", notes=notes)] + [_item(n, "pending") for n in range(2, 61)]}
    lines = TK.full_lines(snap, Glyphs())
    assert len(lines) <= TK.FULL_LINES
    assert any("note 11" in line for line in lines) and not any("note 8" in line for line in lines)
    assert lines[-1].strip().endswith("lines") and "+" in lines[-1]
