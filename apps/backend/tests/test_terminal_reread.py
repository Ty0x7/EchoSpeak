"""The re-read guard covers terminal commands that only print a file (Refs #348).

The owner's 11.18.12 session (Qwen4, 32K, TUI): 36 steps in 10 minutes, 0 edits. The 811-line index.html was read
about 3 times; the #397 guard answered file_read 3 times, and each time the model went around it with
`terminal sed -n 'a,bp' index.html` (20+ such reads). A command whose every part only prints lines of a file the guard
tracks is treated like that file_read: lines shown twice since the file last changed are not shown again, and the
command is not run. Anything else runs as before.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.test_harness_eval_findings import _owner_setup  # noqa: F401 (autouse)
from tests.test_repeat_read_guard import PAGE, _read, compacted  # noqa: F401 (autouse fixture)
from tests.test_harness_eval_findings import Client, _project, _turn
from agent.lean.provider import ModelTurn, ToolCall

# The owner's shape: three file_read ranges (lines 1-200 shown twice), then terminal reads.
FIRST = [_read(1, 200), _read(201, 200), _read(1, 201)]


def _sed(command: str):
    return ("terminal", json.dumps({"command": command}))


def _run(tmp_path: Path, calls):
    (tmp_path / "index.html").write_text(PAGE)
    box, ran = _project(tmp_path)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events: list = []
    turn = _turn(box, client, ["allow"] * 10, events)
    turn.run("Build a zombie game as one index.html in this folder.")
    results = [[m for m in call if m.get("role") == "tool"][-1]["content"] for call in client.calls[1:]]
    return results, ran, events


def _blocked(events):
    return [e for e in events if e["type"] == "reread_blocked"]


def test_the_owners_pattern_a_sed_of_lines_already_shown_twice_is_answered_not_run(tmp_path):
    results, ran, events = _run(tmp_path, FIRST + [_sed("sed -n '50,150p' index.html")])
    answer = results[3]
    assert ran == []                                              # before: the sed ran and printed lines 50-150
    assert answer.startswith("Not run:") and "already shown to you twice" in answer
    assert "wave20()" not in answer                               # the lines themselves are not shown again
    assert "for (const z of zombies) {" in answer and "file_search" in answer   # what it has, where to go
    assert "2 closing }" in answer                                # what the file still lacks
    assert len(_blocked(events)) == 1 and _blocked(events)[0]["lines"] == "50–150"
    assert not [e for e in events if e["type"] == "approval_request"]   # nothing to approve: it doesn't run


def test_a_sed_of_new_lines_runs(tmp_path):
    results, ran, events = _run(tmp_path, FIRST + [_sed("sed -n '401,450p' index.html")])
    assert ran == ["sed -n '401,450p' index.html"] and not _blocked(events)


def test_other_commands_are_unaffected(tmp_path):
    commands = ["grep -n wave1 index.html", "sed -n '50,150p' index.html | grep wave", "cat index.html > copy.html",
                "sed -i 's/wave/w/' index.html"]
    results, ran, events = _run(tmp_path, FIRST + [_sed(c) for c in commands])
    assert ran == commands and not _blocked(events)


def test_a_chain_with_one_new_range_runs_and_one_with_none_is_answered(tmp_path):
    new = "sed -n '50,150p' index.html; echo ---; sed -n '401,450p' index.html"
    old = "sed -n '50,150p' index.html && echo --- && awk 'NR>=10&&NR<=20' index.html"
    results, ran, events = _run(tmp_path, FIRST + [_sed(new), _sed(old)])
    assert ran == [new]
    assert results[4].startswith("Not run:") and len(_blocked(events)) == 1


def test_terminal_reads_count_like_file_reads(tmp_path):
    # Lines 401-450 shown twice by sed, then a third sed of them is answered; head of lines shown twice too.
    read = "sed -n '401,450p' index.html"
    results, ran, events = _run(tmp_path, FIRST + [_sed(read), _sed(read + " "), _sed(read + "  ")])
    assert ran == [read, read + " "] and results[5].startswith("Not run:")


def test_a_file_the_guard_does_not_track_is_read_as_before(tmp_path):
    (tmp_path / "notes.md").write_text("one\ntwo\nthree\n")
    command = "cat notes.md"
    results, ran, events = _run(tmp_path, [_sed(command), _sed(command + " "), _sed(command + "  ")])
    assert ran == [command, command + " ", command + "  "] and not _blocked(events)


def test_a_pure_read_piped_into_pure_readers_counts_its_effective_lines(tmp_path):
    # Review of f118c97 (MEDIUM): a pipe only into other readers is still a read; its lines are what the last stage
    # keeps. Lines 1-200 were shown twice by FIRST; the last 20 lines (527-546) and lines 201-500 only once or never.
    seen = ["cat index.html | head -50", "cat -n index.html | sed -n '1,9p'", "cat index.html | head -50 | tail -n 10",
            "sed -n '1,200p' index.html | cat"]
    fresh = ["cat index.html | tail -n 20", "sed -n '1,500p' index.html | cat", "cat index.html | head -50 | grep x"]
    # The fresh ones first: the fourth answered read ends the turn (REREAD_STOP).
    results, ran, events = _run(tmp_path, FIRST + [_sed(c) for c in fresh + seen])
    assert ran == fresh                                           # before: the seen ones ran too
    assert all(r.startswith("Not run:") for r in results[3 + len(fresh):3 + len(fresh) + len(seen)])
    assert len(_blocked(events)) == len(seen)


def test_a_multi_expression_sed_counts_every_expression(tmp_path):
    # Review of f118c97 (MEDIUM): `sed -n '1,5p;9p'` and repeated -e went around the guard.
    seen = ["sed -n '1,5p;9p' index.html", "sed -n -e '1p' -e '20,30p' index.html", "sed -n '1,5p; 9p' index.html"]
    fresh = ["sed -n '1,5p;300p' index.html", "sed -n -e '1p' -e '$p' index.html"]
    results, ran, events = _run(tmp_path, FIRST + [_sed(c) for c in seen + fresh])
    assert ran == fresh and len(_blocked(events)) == len(seen)


def test_a_file_sed_numbers_differently_is_read_as_before(tmp_path):
    # file_read numbers lines with str.splitlines, which also breaks at a form feed; sed breaks at \n only. Where
    # the two differ, a sed range is not the file_read range of the same numbers: the command is not counted.
    (tmp_path / "index.html").write_text(PAGE)
    page = PAGE.replace("function wave3() {", "function wave3() {\f // page break", 1)
    box, ran = _project(tmp_path)
    (tmp_path / "index.html").write_text(page)
    reads = FIRST + [_sed("sed -n '50,150p' index.html")]
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(reads)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events: list = []
    _turn(box, client, ["allow"] * 4, events).run("Build a zombie game as one index.html in this folder.")
    assert ran == ["sed -n '50,150p' index.html"]


def test_the_parser_counts_only_pure_reads():
    from agent.lean.read_commands import WHOLE, parse

    assert parse("sed -n '1,5p' a.js; echo ---; tail -n 20 a.js") == [
        (("a.js",), [[("range", 1, 5)]]), (("a.js",), [[("last", 20, None)]])]
    assert parse("awk 'NR>=10 && NR<=20 {print}' a.js && nl -ba a.js") == [
        (("a.js",), [[("range", 10, 20)]]), (("a.js",), [WHOLE])]
    assert parse("sed -n -e '1p' -e '20,$p' a.js") == [(("a.js",), [[("range", 1, 1), ("range", 20, None)]])]
    assert parse("sed -n '$p' a.js") == [(("a.js",), [[("last", 1, None)]])]
    assert parse("cat -n -- a.js | head -50") == [(("a.js",), [WHOLE, [("range", 1, 50)]])]
    for command in ["cat -s a.js", "cat -A a.js", "cat -n a.js b.js"]:
        assert parse(command) is not None, command
    for command in ["grep -n x a.js", "sed -i 's/a/b/' a.js", "cat a.js | grep x", "cat a.js > b", "cat *.js",
                    "sed -n '1,5p' $F", "cat a.js || rm a.js", "cd src && cat a.js", "tail -f log", "echo hi",
                    "cat $(ls)", "head -n -5 a.js", "sed -n '1,5p' a.js &", "cat a.js | head -5 a.js",
                    "echo x | cat", "cat -s a.js | head -5", "sed '1,5p' a.js", "sed -n '1,5d' a.js",
                    "cat a.js |& head", "cat a.js | ", "sed -n '1,5p' a.js b.js"]:
        assert parse(command) is None, command
