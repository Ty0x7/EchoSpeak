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

from pathlib import Path

from agent.lean import read_outline, settings
from agent.lean.provider import ModelTurn, ToolCall
from tests import test_harness_eval_findings as findings
from tests.test_harness_eval_findings import Client, _owner_setup, _project  # noqa: F401 (autouse)

GAME = "".join(f"function part{n}() {{ draw(scene, {n}); }}\n" for n in range(1, 801))  # 800 lines
# Stands in for the session's prompt before any work (~14.6K of 32K tokens there).
BASE = "Background the model already has. " * 1350
REQUEST = "The screen is black. Find the bug in game.js and fix it."


def _read(offset, limit=200):
    return ("file_read", f'{{"path": "game.js", "offset": {offset}, "limit": {limit}}}')


# The session's order: four windows, one other call, then the first window again.
FIRST_PASS = [_read(1), _read(201), _read(401), _read(601), ("file_search", '{"pattern": "drawArrays", "path": "."}')]


def _run(tmp_path: Path, monkeypatch, calls):
    (tmp_path / "game.js").write_text(GAME)
    # The 32K defaults the session ran with, pinned so settings left by other tests can't move the fit.
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: 32768)
    monkeypatch.setattr(settings, "context_fill", lambda window=0: 0.9)
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 8192)
    box, _ = _project(tmp_path)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")] * 3)
    events: list = []
    turn = findings._turn(box, client, ["allow"] * 4, events)
    turn.system_prompt = BASE
    turn.run(REQUEST)
    return client, events


def _tools(call):
    return [m["content"] for m in call if m.get("role") == "tool"]


def test_the_session_shape_trims_the_first_window_of_the_same_file(tmp_path, monkeypatch):
    # The shape itself, so the tests below exercise the real fit and not a stand-in.
    client, events = _run(tmp_path, monkeypatch, FIRST_PASS)
    seen = _tools(client.calls[5])
    # Lines 1-200 trimmed while a later window of the same file is still shown whole. Alone, the fit trims only the
    # first window, as in the session; after other tests it may trim more of them, which is the same eviction.
    assert read_outline.is_summary(seen[0])
    assert "draw(scene, 800)" in seen[3] and not read_outline.is_summary(seen[3])
    assert not [e for e in events if e["type"] == "context_compacted"]


def test_a_window_trimmed_for_a_later_window_of_the_same_file_says_the_file_does_not_fit(tmp_path, monkeypatch):
    client, _ = _run(tmp_path, monkeypatch, FIRST_PASS)
    trimmed = _tools(client.calls[5])[0]
    # Before: "To look at code again, read only the lines you need (file_read with offset and limit)." and the model
    # read the same 200 lines again.
    assert "too long to keep in view whole" in trimmed
    assert "file_search" in trimmed and "edit" in trimmed
    assert "read only the lines you need" not in trimmed


def test_paging_through_the_file_again_is_answered_instead_of_pushing_out_the_next_window(tmp_path, monkeypatch):
    second_pass = [_read(1, 201), _read(201, 201), _read(401, 201), _read(601, 201)]
    client, events = _run(tmp_path, monkeypatch, FIRST_PASS + second_pass)
    again = [_tools(call)[-1] for call in client.calls[6:10]]
    # Before: the first re-read showed lines 1-200 again (the session's step 6), and each later one showed or
    # pointed to lines that the next fit trimmed: a second full pass and no edit.
    assert "draw(scene, 5)" not in again[0]  # the lines; the outline still names the functions
    assert "too long to keep in view whole" in again[0] and "file_search" in again[0]
    assert sum(e["type"] == "reread_blocked" for e in events) >= 1


def test_a_narrow_window_around_the_code_to_change_is_still_shown(tmp_path, monkeypatch):
    # What the note asks for: find the code, read a few dozen lines around it, edit.
    client, events = _run(tmp_path, monkeypatch, FIRST_PASS + [_read(40, 40)])
    shown = _tools(client.calls[6])[-1]
    assert "draw(scene, 45)" in shown and "too long to keep in view whole" not in shown
    assert not [e for e in events if e["type"] == "reread_blocked"]


def test_a_file_that_fits_is_read_again_as_before(tmp_path, monkeypatch):
    # No window was trimmed for another window of the same file: the existing rules apply (two views, then a note).
    small = [_read(1), _read(201), ("file_search", '{"pattern": "drawArrays", "path": "."}'), _read(1, 201)]
    client, events = _run(tmp_path, monkeypatch, small)
    assert not [e for e in events if e["type"] == "reread_blocked"]
    assert all("too long to keep in view whole" not in t for call in client.calls for t in _tools(call))
