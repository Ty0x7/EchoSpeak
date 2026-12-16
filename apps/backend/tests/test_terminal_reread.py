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
    commands = ["grep -n wave1 index.html", "sed -n '50,150p' index.html | head -5", "cat index.html > copy.html",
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


def test_the_parser_counts_only_pure_reads():
    from agent.lean.read_commands import parse

    assert parse("sed -n '1,5p' a.js; echo ---; tail -n 20 a.js") == [("a.js", 1, 5), ("a.js", -20, None)]
    assert parse("awk 'NR>=10 && NR<=20 {print}' a.js && nl -ba a.js") == [("a.js", 10, 20), ("a.js", 1, None)]
    for command in ["grep -n x a.js", "sed -i 's/a/b/' a.js", "cat a.js | head", "cat a.js > b", "cat *.js",
                    "sed -n '1,5p' $F", "cat a.js || rm a.js", "cd src && cat a.js", "tail -f log", "echo hi",
                    "sed -n '1,5p;9p' a.js", "cat $(ls)", "head -n -5 a.js", "sed -n '1,5p' a.js &"]:
        assert parse(command) is None, command
