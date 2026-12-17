"""The backend's `task_list` event (card H2, tasks-design-1215 SPEC §3.8): a live tick adds no transcript block in the
TUI (the Tasks section and the tool rows show it; tests/test_tasks_view.py), and the plain CLI prints one line."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from echospeak_cli.render import Renderer  # noqa: E402
from echospeak_cli.tui.state import Run  # noqa: E402
from echospeak_cli.tui.theme import Glyphs  # noqa: E402

EVENT = {"type": "task_list", "request_id": "r", "message_id": "m", "at": 1.0, "step": 3, "list_id": "tl_9f2c",
         "revision": 2, "state": "active", "change": "ticked", "current": 2, "done": 1, "total": 3,
         "title": "Fix the black screen", "reason": "",
         "items": [{"n": 1, "text": "Read game.js", "status": "done", "by": "model", "unverified": False},
                   {"n": 2, "text": "Fix game.js", "status": "in_progress"},
                   {"n": 3, "text": "Run the tests", "status": "pending"}]}


def test_the_tui_takes_the_event_quietly():
    run = Run("r", 0.0, glyphs=Glyphs())
    assert run.feed(EVENT, 1.0) == []
    run.verbose = True
    assert run.feed(EVENT, 2.0) == []


def test_the_plain_renderer_prints_its_one_line():
    assert "".join(Renderer().feed(EVENT)).strip() == "Tasks 1 of 3 · Fix game.js"
