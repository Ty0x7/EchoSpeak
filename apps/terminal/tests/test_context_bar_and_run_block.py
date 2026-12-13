"""s12 Phase 8: a live context bar under the input, and a running command's output under its step.

The bar shows the prompt the model was last sent against its window, updated after every model call of a run.
A running terminal command keeps its newest output lines (the backend reports one every ~0.6 s) and shows the
last few under its step, as Claude Code does; the finished step line keeps its preview as before.
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("prompt_toolkit")

from prompt_toolkit.application.current import create_app_session, set_app  # noqa: E402
from prompt_toolkit.data_structures import Size  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

from echospeak_cli.tui import motion as M  # noqa: E402
from echospeak_cli.tui.state import RUN_TAIL, Run  # noqa: E402
from echospeak_cli.tui.theme import ASCII_GLYPHS, Caps  # noqa: E402
from test_layout_matrix import _running_output, make_tui, render_live  # noqa: E402

CAPS = Caps()


def text(frags) -> str:
    return "".join(t for _s, t in frags)


# ── the bar ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("width", "expected"), [
    (120, "  context ████████▋░░░░░░░░░░░░░░░ 36% · 11.8k of 32.8k tokens"),
    (60, "  context █████▊░░░░░░░░░░ 36% · 11.8k/32.8k"),
    (40, "  ████▍░░░░░░░ 36% · 11.8k/32.8k"),
    (26, "  ██▉░░░░░ 36%"),
    (12, "██▉░░░░░ 36%"),
    (6, "36%"),
])
def test_the_bar_shortens_step_by_step_and_never_overflows(width, expected):
    line = text(M.context_bar(11_800, 32_768, width, CAPS))
    assert line == expected and M.width_of(line) <= width


@pytest.mark.parametrize(("prompt", "style"), [(10_000, "class:accent"), (25_000, "class:attention"),
                                               (30_000, "class:error")])
def test_the_fill_turns_amber_then_red_as_the_window_fills(prompt, style):
    assert M.context_bar(prompt, 32_768, 80, CAPS)[1][0] == style


def test_ascii_terminals_get_a_plain_bar():
    caps = Caps(ascii=True, glyphs=ASCII_GLYPHS)
    assert text(M.context_bar(16_384, 32_768, 80, caps)) == "  context ############------------ 50% - 16.4k of 32.8k tokens"
    assert text(M.context_bar(16_384, 32_768, 80, caps)).isascii()


def test_no_window_known_no_bar():
    assert M.context_bar(1_000, 0, 80, CAPS) == []


def _screen(state, width=100, height=30):
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        out.size = Size(rows=height, columns=width)
        with set_app(tui.app):
            state(tui)
        rows, _ = render_live(tui, out, width, height)
        with set_app(tui.app):
            footer = text(tui._footer_text())
        return rows, footer


def test_the_bar_sits_under_the_input_and_the_footer_stops_repeating_it():
    rows, footer = _screen(lambda t: setattr(t, "context", (11_800, 32_768)))
    bar = next(i for i, r in enumerate(rows) if "11.8k of 32.8k tokens" in r)
    prompt = next(i for i, r in enumerate(rows) if r.lstrip().startswith(CAPS.glyphs.prompt))
    assert prompt < bar == len(rows) - 2          # under the input, above the footer
    assert "context 36%" not in footer


def test_before_any_model_call_there_is_no_bar_and_the_footer_is_unchanged():
    rows, footer = _screen(lambda t: None)
    assert not any("tokens" in r for r in rows)
    assert "context" not in footer and "qwen3.5:9b" in footer        # main's footer: no window known, no context item


def test_when_the_bar_gets_no_row_the_footer_says_the_context_again():
    """A short terminal drops the bar before the rules; the footer's "context N%" comes back."""
    for height in (4, 5):
        rows, footer = _screen(lambda t: setattr(t, "context", (11_800, 32_768)), width=100, height=height)
        assert not any("tokens" in r for r in rows) and "context 36%" in footer
    rows, footer = _screen(lambda t: setattr(t, "context", (11_800, 32_768)), width=100, height=6)
    rules = [r for r in rows if r.strip().startswith("─")]
    assert any("tokens" in r for r in rows) and "context 36%" not in footer and len(rules) == 2   # both rules kept


def test_the_bar_follows_each_model_call_of_a_run():
    run = Run("r", 0.0, glyphs=CAPS.glyphs)
    for prompt in (4_000, 9_500, 6_100):   # grows, then drops after a summary
        run.feed({"type": "token_usage", "prompt": prompt, "completion": 50, "context_limit": 32_768}, 1)
        assert run.context == (prompt, 32_768)


# ── a running command's output ─────────────────────────────────────────────
def test_a_running_command_keeps_its_newest_distinct_output_lines():
    run = Run("r", 0.0, glyphs=CAPS.glyphs)
    run.feed({"type": "agent_start", "message_id": "m1", "agent": {"id": "echo", "name": "Echo"}}, 0)
    run.feed({"type": "tool_start", "message_id": "m1", "id": "t", "name": "terminal", "label": "Running `pytest -q`"}, 0)
    for line in ["collected 12 items", "collected 12 items", *[f"test_{i} PASSED" for i in range(8)]]:
        run.feed({"type": "tool_progress", "id": "t", "text": line}, 1)
    assert run.tools["t"].tail == [f"test_{i} PASSED" for i in range(8 - RUN_TAIL, 8)]


def test_other_steps_keep_only_their_one_line_detail():
    run = Run("r", 0.0, glyphs=CAPS.glyphs)
    run.feed({"type": "agent_start", "message_id": "m1", "agent": {"id": "echo", "name": "Echo"}}, 0)
    run.feed({"type": "tool_start", "message_id": "m1", "id": "t", "name": "web_search", "label": "Searching"}, 0)
    run.feed({"type": "tool_progress", "id": "t", "text": "Reading rtings.com"}, 1)
    assert run.tools["t"].tail == [] and run.tools["t"].detail == "Reading rtings.com"


def test_the_output_shows_under_the_step_on_a_tall_terminal():
    rows, _ = _screen(_running_output, width=100, height=30)
    joined = "\n".join(rows)
    assert f"{CAPS.glyphs.elbow}  tests/test_dates.py::test_week_2 PASSED" in joined
    assert "test_week_5 PASSED" in joined and "collecting 214 items" not in joined


def test_a_progress_sample_with_carriage_returns_or_tabs_is_one_line():
    run = Run("r", 0.0, glyphs=CAPS.glyphs)
    run.feed({"type": "agent_start", "message_id": "m1", "agent": {"id": "echo", "name": "Echo"}}, 0)
    run.feed({"type": "tool_start", "message_id": "m1", "id": "t", "name": "terminal", "label": "Running `make`"}, 0)
    run.feed({"type": "tool_progress", "id": "t", "text": "10%\r 20%\tdone\x1b[31m red\x1b[0m"}, 1)
    assert run.tools["t"].tail == ["10% 20% done red"]


def test_many_steps_with_output_keep_mains_step_lines_and_fit():
    from test_layout_matrix import _running

    def state(t):
        _running(t, tools=5, pending=0)
        for tool in t.run.tools.values():
            tool.tail = [f"line {i}" for i in range(6)]

    rows, _ = _screen(state, width=100, height=30)
    assert len(rows) == 30
    lines = _steps(state)
    assert sum("Running `pytest" in line for line in lines) == 3 and "+2 more" in lines[-1]


def test_a_short_terminal_shows_the_step_line_only():
    rows, _ = _screen(_running_output, width=80, height=14)
    assert not any("PASSED" in r for r in rows)


def _steps(tui_state, width=100, height=30):
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        out.size = Size(rows=height, columns=width)
        with set_app(tui.app):
            tui_state(tui)
        render_live(tui, out, width, height)
        with set_app(tui.app):
            return text(tui._steps_text()).split("\n")


@pytest.mark.parametrize("count", [4, 5, 6])
def test_many_steps_keep_mains_step_lines(count):
    """As on main: three steps then "+N more" (four steps when exactly four run); with output: the next test."""
    from test_layout_matrix import _running

    lines = _steps(lambda t: _running(t, tools=count, pending=0))
    heads = [line for line in lines if "Running `pytest" in line]
    assert len(heads) == (4 if count == 4 else 3)
    assert (f"+{count - 3} more" in lines[-1]) == (count > 4)
