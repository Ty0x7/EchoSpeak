"""A2.0: a read of lines already read since the file last changed is not answered with the lines again.

Owner's test of 11.18.4 (14 December 2026): a one-page zombie game, 546 lines written in four parts, then about 25
reads of the same unchanged file over 24 minutes, each followed by "Earlier steps summarized to fit the context
window", ending in "Work budget exhausted (seconds)". Compaction forgot the earlier reads every time, so the existing
repeat guards never counted them. Here compaction is stood in for by an earlier result no longer on display.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.lean import read_ledger, read_outline
from agent.lean.provider import ModelTurn, ToolCall
from tests.test_harness_eval_findings import Client, _owner_setup, _project, _turn  # noqa: F401 (autouse)

PAGE = ("<!DOCTYPE html>\n<html>\n<head><title>Zombies</title></head>\n<body>\n<canvas id=\"game\"></canvas>\n"
        "<script>\nconst zombies = [];\n" + "".join(f"function wave{n}() {{\n  zombies.push({n});\n}}\n" for n in range(1, 180))
        + "function update() {\n  for (const z of zombies) {\n")  # 546 lines, cut off mid-function: the owner's state
WHOLE = '{"path": "index.html", "offset": 1, "limit": 600}'


@pytest.fixture(autouse=True)
def compacted(monkeypatch):
    # The earlier result was summarized away: nothing of it is still on display.
    monkeypatch.setattr(read_ledger.ReadLedger, "shown", lambda self, *a, **kw: ([], []))


def _run(tmp_path: Path, calls, events=None, decisions=None):
    (tmp_path / "index.html").write_text(PAGE)
    box, _ = _project(tmp_path)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events = [] if events is None else events
    turn = _turn(box, client, list(decisions or []), events)
    result = turn.run("Build a zombie game as one index.html in this folder.")
    return client, events, turn, result


def _tool_results(client):
    """Each tool result as the model first saw it (later requests may shrink older ones to fit the window)."""
    return [[m for m in call if m.get("role") == "tool"][-1]["content"] for call in client.calls[1:]]


def test_page_is_the_owners_length():
    assert PAGE.count("\n") == 546


def test_a_second_whole_read_of_the_unchanged_file_gets_what_was_read_and_what_it_lacks(tmp_path):
    client, events, _, _ = _run(tmp_path, [("file_read", WHOLE), ("file_read", WHOLE)])
    first, second = _tool_results(client)[:2]
    assert "zombies.push(179)" in first
    assert "zombies.push(1);" not in second and "already read lines 1–546 of index.html" in second
    assert "It still lacks:" in second and "</script>" in second and "</html>" in second and "closing }" in second
    assert "for (const z of zombies) {" in second  # the last lines, to write on from
    assert [e for e in events if e["type"] == "reread_blocked"][0]["count"] == 1


def test_after_a_change_the_file_is_read_in_full_again(tmp_path):
    client, _, _, _ = _run(tmp_path, [
        ("file_read", WHOLE),
        ("file_write", '{"path": "index.html", "content": "<html><body>done</body></html>\\n"}'),
        ("file_read", WHOLE)], decisions=["allow"] * 2)
    assert "done" in _tool_results(client)[-1] and "already read" not in _tool_results(client)[-1]


def test_a_narrow_read_goes_through_once_to_find_text_to_edit(tmp_path):
    narrow = '{"path": "index.html", "offset": 100, "limit": 20}'
    client, _, _, _ = _run(tmp_path, [("file_read", WHOLE), ("file_read", narrow), ("file_read", narrow)])
    results = _tool_results(client)
    assert "already read" not in results[1] and "already read" in results[2]


def test_the_third_blocked_read_ends_the_turn_with_a_plain_message(tmp_path):
    # Compaction also resets the exact-call repeat count; a different limit stands in for that here.
    reads = [("file_read", f'{{"path": "index.html", "offset": 1, "limit": {600 + n}}}') for n in range(6)]
    client, events, turn, result = _run(tmp_path, reads)
    text = result.text if hasattr(result, "text") else str(result)
    assert sum(e["type"] == "reread_blocked" for e in events) == 3
    assert len(client.calls) == 4  # one read, three blocked, then stopped: no fifth model call
    answer = " ".join(e.get("data", "") for e in events if e["type"] == "agent_token")
    assert "I stopped here: I read index.html 4 times without changing it" in answer
    assert "</html>" in answer and "continue" in answer


def test_still_lacks_reads_the_text_alone():
    assert read_outline.still_lacks("a.html", "<html><body><p>x</p></body></html>\n") == []
    assert read_outline.still_lacks("a.js", "function f() {\n  return 1;\n}\n") == []
    lacks = read_outline.still_lacks("a.js", "const s = '{';\nfunction f() {\n  g(1,\n")
    assert lacks == ["1 closing }", "1 closing )", "the rest of its last line ('g(1,')"]
    assert read_outline.still_lacks("notes.md", "a (b\n") == []
