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


def _read(offset=1, limit=600):
    return ("file_read", f'{{"path": "index.html", "offset": {offset}, "limit": {limit}}}')


def test_page_is_the_owners_length():
    assert PAGE.count("\n") == 546


def test_the_third_view_of_the_same_unchanged_lines_gets_what_was_read_and_what_it_lacks(tmp_path):
    # Different limits: compaction also resets the exact-call repeat count, which would otherwise answer first.
    client, events, _, _ = _run(tmp_path, [_read(limit=600), _read(limit=601), _read(limit=602)])
    first, second, third = _tool_results(client)[:3]
    assert "zombies.push(179)" in first and "zombies.push(179)" in second  # once after a compaction is allowed
    assert "zombies.push(1);" not in third and "already shown to you twice" in third
    assert "</script>" in third and "</html>" in third and "2 closing }" in third
    assert "for (const z of zombies) {" in third  # the last lines, to go on from
    assert "Write" not in third and "append" not in third  # Chat can read but not write (review r1)
    assert [e for e in events if e["type"] == "reread_blocked"][0]["count"] == 1


def test_after_a_change_the_file_is_read_in_full_again(tmp_path):
    client, _, _, _ = _run(tmp_path, [
        _read(limit=600), _read(limit=601),
        ("file_write", '{"path": "index.html", "content": "<html><body>done</body></html>\\n"}'),
        _read(limit=602)], decisions=["allow"] * 2)
    assert "done" in _tool_results(client)[-1] and "already shown" not in _tool_results(client)[-1]


def test_edit_windows_in_the_middle_after_a_whole_read_go_through(tmp_path):
    # Review r1 (P1): read the whole file, compaction, then windows around the part to edit.
    client, events, _, _ = _run(tmp_path, [_read(), _read(280, 100), _read(250, 150), _read(290, 120)])
    assert not [e for e in events if e["type"] == "reread_blocked"]
    assert all("already shown" not in r for r in _tool_results(client)[:4])


def test_a_shifted_window_over_lines_already_shown_twice_is_answered(tmp_path):
    # Review r1 (Sonnet): shifted narrow windows were each let through once, forever.
    client, events, _, _ = _run(tmp_path, [_read(), _read(90, 40), _read(100, 20)])
    assert "already shown to you twice" in _tool_results(client)[2]


def test_a_read_that_raced_a_write_in_the_same_step_is_not_counted(tmp_path):
    # Review r1 (P7): results are processed after every call of a step ran, so the read's text is older than the
    # file's stamp. The rewritten file must be shown, not answered as "not changed".
    (tmp_path / "index.html").write_text(PAGE)
    from agent.lean.provider import ModelTurn, ToolCall
    from tests.test_harness_eval_findings import Client, _project, _turn

    box, _ = _project(tmp_path)
    write = ToolCall("w", "file_write", '{"path": "index.html", "content": "<html><body>new</body></html>\\n"}')
    turns = [ModelTurn(tool_calls=[ToolCall("r0", *_read(limit=600)), write]),
             ModelTurn(tool_calls=[ToolCall("r1", *_read(limit=601))]),
             ModelTurn(tool_calls=[ToolCall("r2", *_read(limit=602))]),
             ModelTurn(content="Done.", finish_reason="stop")]
    client, events = Client(turns), []
    _turn(box, client, ["allow"] * 2, events).run("Build a zombie game as one index.html in this folder.")
    assert not [e for e in events if e["type"] == "reread_blocked"]
    assert "new" in _tool_results(client)[-1]


def test_the_fourth_blocked_read_ends_the_turn_with_a_plain_message(tmp_path):
    client, events, turn, result = _run(tmp_path, [_read(limit=600 + n) for n in range(9)])
    assert sum(e["type"] == "reread_blocked" for e in events) == 4
    assert len(client.calls) == 6  # two reads shown, four answered, then stopped: no seventh model call
    answer = " ".join(e.get("data", "") for e in events if e["type"] == "agent_token")
    assert "I stopped here: I kept reading the same lines of index.html (546 lines)" in answer
    assert "</html>" in answer and "continue" in answer
    from agent.lean import work_record

    assert "re-reading" in work_record._UNFINISHED["repeat_reads"]


COMPLETE = {
    "game.html": ("<html><body><canvas id='c'></canvas><script>\nif (x<canvas.width) { x++; }\n"
                  "const s = '<\\/script>';\n</script></body></html>"),
    "comment.html": "<html><body><!-- <canvas> --><p>Don't click (here</p></body></html>\n",
    "style.css": "a { color: #fff; }\nb { color: #000; }\n",
    "state.js": "class A {\n  #state = { n: 1 };\n}\nconst r = /\\(/;\n",
    "nolf.py": "def f():\n    return 1",
    "notes.md": "a (b\n- [ ] todo {\n",
}


@pytest.mark.parametrize("name", sorted(COMPLETE))
def test_still_lacks_finds_nothing_in_complete_files(name):
    assert read_outline.still_lacks(name, COMPLETE[name]) == []


def test_still_lacks_reads_an_unfinished_page():
    lacks = read_outline.still_lacks("index.html", PAGE)
    assert lacks[:3] == ["</html>", "</body>", "</script>"] and "2 closing }" in lacks
    assert read_outline.still_lacks("a.js", "function f() {\n  g(1,\n") == ["1 closing }", "the rest of its last line ('g(1,')"]


def test_lines_the_ledger_pointed_to_were_not_shown_and_do_not_count(tmp_path, monkeypatch):
    # Review r2 (Opus, probe D): read 1-400, then 1-450 while 1-400 was still on display (only 401-450 shown),
    # then compaction: the first look after it must go through.
    from agent.lean import read_ledger as ledger_module

    calls = {"n": 0}
    real = ledger_module.ReadLedger.shown

    def shown(self, path, stamp, numbered, messages):
        calls["n"] += 1
        if calls["n"] == 2:  # the second read: lines 1-400 still on display
            return [n for n, _ in numbered if n <= 400], ["your earlier read"]
        return [], []

    monkeypatch.setattr(ledger_module.ReadLedger, "shown", shown)
    client, events, _, _ = _run(tmp_path, [_read(1, 400), _read(1, 450), _read(1, 400)])
    assert not [e for e in events if e["type"] == "reread_blocked"]


def test_progress_resets_the_count(tmp_path):
    # Review r2 (Opus, probe B): a test-fix loop re-reads the same unchanged test file after every fix.
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    fix = [("file_write", f'{{"path": "calc.py", "content": "def add(a, b):\\n    return a + b  # v{n}\\n"}}')
           for n in range(4)]
    steps = []
    for n in range(4):
        steps += [_read(limit=600 + n), fix[n]]
    client, events, _, _ = _run(tmp_path, steps, decisions=["allow"] * 8)
    assert not [e for e in events if e["type"] == "reread_blocked"]


@pytest.mark.parametrize("encoding, data", [
    ("bom", "\ufeff" + PAGE), ("crlf", PAGE.replace("\n", "\r\n")), ("formfeed", PAGE.replace("const", "\x0cconst", 1)),
    ("cp1252", PAGE.replace("Zombies", "Zombies \u00e9")), ("utf16", PAGE),
], ids=["bom", "crlf", "formfeed", "cp1252", "utf16"])
def test_the_guard_works_for_the_encodings_file_read_reads(tmp_path, encoding, data):
    # Review r2 (Opus): the guard read the file differently from file_read, never matched, and switched off.
    (tmp_path / "index.html").write_bytes(data.encode({"cp1252": "cp1252", "utf16": "utf-16"}.get(encoding, "utf-8")))
    box, _ = _project(tmp_path)
    from tests.test_harness_eval_findings import Client
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", *_read(limit=600 + i))]) for i in range(3)]
    client, events = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")]), []
    _turn(box, client, [], events).run("look at index.html")
    assert [e for e in events if e["type"] == "reread_blocked"], encoding


def test_still_lacks_ignores_braces_in_regex_literals():
    assert read_outline.still_lacks("urls.js", "const re = /\\/\\/ not a comment {/;\nconst b = s.match(/[{]/);\n") == []
