"""Search first, then a small read (card H1b, zombie session of 15 December 2026).

READ-PATTERNS.md (evidence zombie-1215, tool names and arguments only) counted, over the three models of the owner's
zombie session, 85 reads of another range of a file already read in the same request against 9 searches followed by
a read of 80 lines or fewer. Bonsai read one file in 15 ranges in one request. Two changes:

- a rule in the coding instructions (under 60 tokens): search for the function or a keyword, read about 40 lines
  around the hit, edit that snippet; never page through a whole file to find one thing;
- the third range of one file in a request with no file_search / file_find over it since gets ONE extra line naming
  the file's functions (read_outline.file_map) and pointing to file_search. Not when the crowded advice of #397
  already says it.

The file and the scripted model calls are synthetic; the shape (200-line windows of a long game file) is the
session's.
"""
from __future__ import annotations

from agent.lean import code_mode
from tests import test_read_thrash as thrash
from tests.test_harness_eval_findings import _owner_setup  # noqa: F401 (autouse)
from tests.test_read_thrash import FIRST_PASS, _read, _run, _tools, short_root  # noqa: F401 (fixture)

RULE = next((line for line in code_mode.RULES.splitlines() if "page through a whole file" in line), "")
NOTE = "you've paged through"


def test_the_coding_rules_say_search_first_then_read_about_40_lines_then_edit():
    assert RULE, "the search-first rule is missing from the coding rules"
    for words in ("search for the function or a keyword first", "about 40 lines around the hit", "edit that snippet",
                  "Never page through a whole file to find one thing"):
        assert words in RULE
    # Under 60 tokens, by the strict estimate of tests/test_fixed_overhead.py (characters / 4.2 errs high).
    assert len(RULE) / 4.2 < 60, len(RULE)


def _notes(client):
    """The paging line in each read result, by call: (index of the call that received it, result text)."""
    found = []
    for index, call in enumerate(client.calls):
        tools = _tools(call)
        if tools and NOTE in tools[-1]:
            found.append((index, tools[-1]))
    return found


def test_the_third_range_of_a_file_read_without_a_search_gets_one_line_with_its_functions(short_root, monkeypatch):
    client, events = _run(short_root, monkeypatch, [_read(1), _read(201), _read(401)])
    first, second, third = (_tools(client.calls[i])[-1] for i in (1, 2, 3))
    assert NOTE not in first and NOTE not in second
    # Before: the third window came back as just its lines, and the model read on to the fourth.
    assert third.count(NOTE) == 1
    line = third.rstrip().splitlines()[-1]
    assert NOTE in line and "file_search" in line and "about 40 lines around the hit" in line
    # The names come from the file map (read_outline.file_map), the whole file's, not only the windows read: here its
    # 800 look-alike functions as one family entry.
    assert "Its functions: L1-800 part_*() ×800" in line
    assert sum(e["type"] == "paging_note" for e in events) == 1


def test_a_search_over_the_file_starts_the_count_again(short_root, monkeypatch):
    search = ("file_search", '{"pattern": "part450", "path": "."}')
    client, events = _run(short_root, monkeypatch, [_read(1), _read(201), search, _read(401), _read(441, 40)])
    assert not _notes(client) and not [e for e in events if e["type"] == "paging_note"]


def test_the_same_range_again_and_a_whole_read_are_not_new_ranges(short_root, monkeypatch):
    client, events = _run(short_root, monkeypatch, [_read(1), _read(1), _read(201)])
    assert not _notes(client)


def test_no_paging_line_when_the_crowded_advice_already_says_it(short_root, monkeypatch):
    # The read_thrash session shape: the first pass marks game.js crowded (#397). After a search over it, three more
    # ranges would earn the line, but the crowded advice already tells the model to search and read a few dozen lines.
    search = ("file_search", '{"pattern": "drawArrays", "path": "game.js"}')
    client, events = _run(short_root, monkeypatch, FIRST_PASS + [search, _read(40, 40), _read(100, 40), _read(160, 40)])
    assert any(e["type"] == "read_crowded" for e in events)
    late = [text for index, text in _notes(client) if index > len(FIRST_PASS)]
    assert not late
    # The first pass got its one line at the third window, before the file was crowded.
    assert sum(e["type"] == "paging_note" for e in events) == 1


def test_the_read_thrash_shape_still_holds_with_the_line(short_root, monkeypatch):
    # The paging line adds ~60 tokens to one result: the session's trimming shape (#397) is unchanged.
    thrash.test_the_session_shape_trims_the_first_window_of_the_same_file(short_root, monkeypatch)


def test_a_small_file_read_in_parts_is_not_paging(short_root, monkeypatch):
    # Review of #399: notes.md has 120 lines, three of the rule's ~40-line windows. Reading it in three parts is how
    # the rule says to read, not paging through a long file.
    notes = [("file_read", f'{{"path": "notes.md", "offset": {n}, "limit": 40}}') for n in (1, 41, 81)]
    client, events = _run(short_root, monkeypatch, notes)
    assert not _notes(client) and not [e for e in events if e["type"] == "paging_note"]


def test_ranges_read_after_your_own_edit_start_a_new_count(short_root, monkeypatch):
    # Review of #399: after an edit the file is new; reading around the change is checking it, not paging.
    edit = ("file_edit", '{"path": "game.js", "old_text": "function part300() {", "new_text": "function part300( ) {"}')
    client, events = _run(short_root, monkeypatch, [_read(1), _read(201), edit, _read(281, 40), _read(321, 40)])
    assert "part300( )" in (short_root / "game.js").read_text()     # the edit ran
    assert not _notes(client) and not [e for e in events if e["type"] == "paging_note"]
