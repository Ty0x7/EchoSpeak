"""Card H3: the backend's context_trimmed event is a visible line, not verbose-only (TURN-2245.md section 6: the
owner saw the TUI meter drop from 98% to 68% with nothing said)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from echospeak_cli.render import Renderer  # noqa: E402
from echospeak_cli.tui import blocks as B  # noqa: E402
from echospeak_cli.tui.state import Run  # noqa: E402
from echospeak_cli.tui.theme import Glyphs  # noqa: E402

SUMMARY = {"type": "context_trimmed", "kind": "summary", "before": 16056, "after": 11141, "window": 16384,
           "results": 0, "messages_dropped": 0, "text": "Context 98% → 68%: earlier steps summarized to fit",
           "message_id": "m"}
TRIM = {**SUMMARY, "kind": "trim", "before": 12452, "after": 11305, "results": 3,
        "text": "Context 76% → 69%: 3 older tool results shortened to fit"}


def test_the_tui_says_it_without_verbose():
    run = Run("r", 0.0, glyphs=Glyphs())
    assert run.verbose is False
    for event in (SUMMARY, TRIM):
        blocks = run.feed(event, 1.0)
        # Before: [] (context_compacted was verbose-only; a trim had no event at all).
        assert len(blocks) == 1 and isinstance(blocks[0], B.Note) and blocks[0].text == event["text"]


def test_the_tui_writes_the_numbers_itself_when_the_event_has_no_text():
    blocks = Run("r", 0.0, glyphs=Glyphs()).feed({**TRIM, "text": ""}, 1.0)
    assert blocks[0].text == "Context 76% → 69%: trimmed to fit"


def test_the_plain_renderer_shows_a_trim_and_leaves_a_summary_to_its_own_line():
    assert "Context 76% → 69%: 3 older tool results shortened to fit" in "".join(Renderer().feed(TRIM))
    assert "".join(Renderer().feed(SUMMARY)) == ""


LATER = {**TRIM, "before": 13899, "after": 11676, "trims": 9, "replaces": True,
         "text": "Context kept under 16K: trimmed 9 times this turn (now 71%)"}


def test_the_tui_keeps_one_trim_line_per_turn():
    # The 16K probe turn showed 16 lines in 17 calls. A later trim in the turn updates the line already shown.
    run = Run("r", 0.0, glyphs=Glyphs())
    (first,) = run.feed(TRIM, 1.0)
    assert run.feed(LATER, 2.0) == [] and run.redraw is True        # before: a second line
    assert first.text == LATER["text"]
    assert run.feed({**LATER, "trims": 10, "text": "Context kept under 16K: trimmed 10 times this turn (now 70%)"},
                    3.0) == []
    assert first.text.endswith("trimmed 10 times this turn (now 70%)")
    (summary,) = run.feed(SUMMARY, 4.0)                              # a summary still gets its own line
    assert summary.text == SUMMARY["text"] and first.text.endswith("(now 70%)")


def test_verbose_shows_a_summary_once():
    # Verbose mode showed context_compacted's note and then the context_trimmed summary: the same summary twice.
    run = Run("r", 0.0, glyphs=Glyphs(), verbose=True)
    (note,) = run.feed({"type": "context_compacted", "message_id": "m", "steps": 4}, 1.0)
    assert run.feed(SUMMARY, 2.0) == []
    assert note.text == SUMMARY["text"] and run.redraw is True


def test_the_plain_renderer_prints_the_turns_count_once_at_the_end():
    r = Renderer()
    assert "Context 76% → 69%" in "".join(r.feed(TRIM))
    assert r.feed(LATER) == [] and r.feed({**LATER, "trims": 10}) == []
    end = "".join(r.feed({"type": "final", "response": "done", "success": True}))
    assert end.count("Context kept under 16K") == 1


class _Journal:
    """A backend that replays one run's events (as client.follow reads them), then the run's end status."""
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.status = "completed"

    def stream(self, method, path, body=None, params=None):
        after = int((params or {}).get("after", 0))
        items = [{**e, "_replay_seq": n} for n, e in enumerate(self.events, 1) if n > after]
        return iter(items + [{"type": "journal_done", "status": self.status, "_replay_seq": len(self.events)}])

    def approvals(self, session_id=""):
        return []


def test_a_run_that_ends_without_final_keeps_its_count_and_the_next_run_starts_clean():
    # The REPL shares one Renderer across runs. A run that ended by cancel, detach or a lost stream used to keep its
    # held count, which then printed under the NEXT run's final.
    import io

    from echospeak_cli.repl import App, Out

    buf, journal = io.StringIO(), _Journal()
    app = App(journal, Renderer(), Out(buf), interactive=False)
    app.session = {"thread_id": "s"}
    start = {"type": "agent_start", "agent": {"name": "Echo"}, "message_id": "m"}
    journal.events, journal.status = [start, TRIM, LATER], "cancelled"                # no final
    app.follow_run("req-one-1234")
    first = buf.getvalue()
    journal.events, journal.status = [start, {"type": "final", "response": "ok", "success": True}], "completed"
    app.follow_run("req-two-1234")
    second = buf.getvalue()[len(first):]
    assert "Context kept under 16K" not in second                    # before: run one's count printed here
    assert first.count("Context kept under 16K: trimmed 9 times this turn") == 1   # with its own run


def test_each_agent_turn_in_a_run_has_its_own_trim_line():
    # A handoff starts a second agent turn with its own count (the backend's is per turn): its first trim is a new
    # line, not an update of the first agent's.
    run = Run("r", 0.0, glyphs=Glyphs())
    (first,) = run.feed(TRIM, 1.0)
    (second,) = run.feed({**TRIM, "message_id": "m2"}, 2.0)          # before: [] (it overwrote the first line)
    assert first is not second and first.text == second.text == TRIM["text"]
    assert run.feed({**LATER, "message_id": "m2"}, 3.0) == [] and second.text == LATER["text"]
    assert first.text == TRIM["text"]
