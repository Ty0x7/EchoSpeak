"""A file too long to keep in view whole is not paged through again and again (zombie-game session, 15 Dec 2026).

Owner's session on 11.18.8 (Bonsai 27B, 32K window): after a follow-up asking to fix a black screen, Echo read the
805-line page in four windows. The base prompt (system prompt, tools, restored chat) took ~14.6K of the 32K, so the
four windows didn't fit beside it: when the fifth result arrived, the context fit trimmed the first window to an
outline whose advice was "read only the lines you need (file_read with offset and limit)". Echo read that window
again ("I haven't actually seen the top of the file yet"), which pushed the second one out, and so on: two full passes
in each of three requests, then file searches and memory searches, and no edit. No compaction ran in those requests.

The file and requests here are synthetic; the sizes reproduce the session's shape at 32K.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from agent.lean import read_outline, settings
from agent.lean.loop import _estimate_tokens
from agent.lean.provider import ModelTurn, ToolCall
from tests import test_harness_eval_findings as findings
from tests.test_harness_eval_findings import Client, _owner_setup, _project  # noqa: F401 (autouse)

GAME = "".join(f"function part{n}() {{ draw(scene, {n}, 'ground and walls'); }}\n" for n in range(1, 801))
NOTES = "".join(f"note {n}: the canvas is black after the start\n" for n in range(1, 121))
# Stands in for the session's prompt before any work (~14.6K of 32K tokens there): the system prompt and the tools
# together come to BASE_TOKENS, whatever tools the toolbox has loaded (other tests load more of the registry).
BASE_TOKENS = 8700
FILLER = "Background the model already has. "
# The fit's budget at 32K: 0.9 of the window less the reply's reserve (LeanTurn._fit_context).
BUDGET = int(32768 * 0.9) - min(8192 // 2, max(2048, 32768 // 8))
# Each 200-line window is ~4K tokens: the four fit under the budget, and the fifth result pushes it over by more
# than MARGIN. The sizes are asserted below, so the scenario can't stop trimming unnoticed.
MARGIN = 700
REQUEST = "The screen is black. Find the bug in game.js and fix it."


def _read(offset, limit=200):
    return ("file_read", f'{{"path": "game.js", "offset": {offset}, "limit": {limit}}}')


# The session's order: four windows, one other call, then the first window again.
FIRST_PASS = [_read(1), _read(201), _read(401), _read(601), ("file_read", '{"path": "notes.md", "offset": 1, "limit": 120}')]


class Recording(Client):
    def stream_turn(self, messages, **kw):
        self.tools = kw.get("tools") or getattr(self, "tools", None)
        return super().stream_turn(messages, **kw)


@pytest.fixture
def short_root(monkeypatch):
    # A project path of fixed length: it is in every read's header, and pytest's tmp_path (test name, checkout path)
    # moved the estimate by ~300 tokens between tests and worktrees.
    from config import config

    root = Path(tempfile.mkdtemp(prefix="zgame", dir="/tmp"))
    monkeypatch.setattr(config, "file_tool_root", str(root))
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _run(tmp_path: Path, monkeypatch, calls):
    (tmp_path / "game.js").write_text(GAME)
    (tmp_path / "notes.md").write_text(NOTES)
    # The 32K defaults the session ran with, pinned so settings left by other tests can't move the fit.
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: 32768)
    monkeypatch.setattr(settings, "context_fill", lambda window=0: 0.9)
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 8192)
    box, _ = _project(tmp_path)
    # One answer-only call to see the tools this toolbox sends, then a system prompt that makes up the rest.
    probe = Recording([ModelTurn(content="Done.", finish_reason="stop")])
    findings._turn(box, probe, [], []).run(REQUEST)
    room = BASE_TOKENS - _estimate_tokens([], probe.tools)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Recording(turns + [ModelTurn(content="Done.", finish_reason="stop")] * 3)
    events: list = []
    turn = findings._turn(box, client, ["allow"] * 4, events)
    turn.system_prompt = (FILLER * (int(room * 3.4) // len(FILLER) + 1))[:int(room * 3.4)]
    turn.run(REQUEST)
    return client, events


def _tools(call):
    return [m["content"] for m in call if m.get("role") == "tool"]


def test_the_session_shape_trims_the_first_window_of_the_same_file(short_root, monkeypatch):
    # The shape itself, so the tests below exercise the real fit and not a stand-in.
    client, events = _run(short_root, monkeypatch, FIRST_PASS)
    seen = _tools(client.calls[5])
    # What the fit faced before the 6th call: every window whole, plus the notes. Well over the budget.
    faced = [dict(m) for m in client.calls[5]]
    first = next(i for i, m in enumerate(faced) if m.get("role") == "tool")
    faced[first]["content"] = _tools(client.calls[4])[0]
    # The four windows alone fit (nothing trimmed at the 5th call); the notes push it over.
    assert _estimate_tokens(client.calls[4], client.tools) < BUDGET - MARGIN
    assert _estimate_tokens(faced, client.tools) > BUDGET + MARGIN
    # With the first window trimmed it fits again, with room to spare, so no compaction runs (as in the session).
    assert _estimate_tokens(client.calls[5], client.tools) < BUDGET - MARGIN
    assert read_outline.is_summary(seen[0])  # lines 1-200, trimmed while 201-800 are still shown whole
    assert all("ground and walls" in s and not read_outline.is_summary(s) for s in seen[1:4])
    assert not [e for e in events if e["type"] == "context_compacted"]


def test_a_window_trimmed_for_a_later_window_of_the_same_file_says_the_file_does_not_fit(short_root, monkeypatch):
    client, _ = _run(short_root, monkeypatch, FIRST_PASS)
    trimmed = _tools(client.calls[5])[0]
    # Before: "To look at code again, read only the lines you need (file_read with offset and limit)." and the model
    # read the same 200 lines again.
    assert "too long to keep in view whole" in trimmed
    assert "file_search" in trimmed and "edit" in trimmed
    assert "read only the lines you need" not in trimmed


def test_paging_through_the_file_again_is_answered_instead_of_pushing_out_the_next_window(short_root, monkeypatch):
    second_pass = [_read(1, 201), _read(201, 201), _read(401, 201), _read(601, 201)]
    client, events = _run(short_root, monkeypatch, FIRST_PASS + second_pass)
    again = [_tools(call)[-1] for call in client.calls[6:10]]
    # Before: the first re-read showed lines 1-200 again (the session's step 6), and each later one showed or
    # pointed to lines that the next fit trimmed: a second full pass and no edit.
    assert "draw(scene, 5," not in again[0]  # the lines; the outline still names the functions
    assert "too long to keep in view whole" in again[0] and "file_search" in again[0]
    assert sum(e["type"] == "reread_blocked" for e in events) >= 1


def test_a_narrow_window_around_the_code_to_change_is_still_shown(short_root, monkeypatch):
    # What the note asks for: find the code, read a few dozen lines around it, edit.
    client, events = _run(short_root, monkeypatch, FIRST_PASS + [_read(40, 40)])
    shown = _tools(client.calls[6])[-1]
    assert "draw(scene, 45," in shown and "too long to keep in view whole" not in shown
    assert not [e for e in events if e["type"] == "reread_blocked"]


def test_a_file_that_fits_is_read_again_as_before(short_root, monkeypatch):
    # No window was trimmed for another window of the same file: the existing rules apply (two views, then a note).
    small = [_read(1), _read(201), ("file_search", '{"pattern": "drawArrays", "path": "."}'), _read(1, 201)]
    # Sanity: two windows and the base leave plenty of room, so nothing of the file is trimmed.
    client, events = _run(short_root, monkeypatch, small)
    assert not [e for e in events if e["type"] == "reread_blocked"]
    assert all("too long to keep in view whole" not in t for call in client.calls for t in _tools(call))
