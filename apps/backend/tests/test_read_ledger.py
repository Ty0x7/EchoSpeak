"""#248: an unchanged re-read is answered with a pointer to the earlier result, never by rewriting earlier messages.

Owner sessions (27–29 November 2026): 61 of 150 reads only re-displayed lines already in the conversation, through
file_read ranges and terminal cat/sed alike, and every "continue" turn re-opened the previous turn's files.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from agent.lean import read_ledger, work_record
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool
from tests.test_harness_eval_findings import Client, _owner_setup, _project, _turn  # noqa: F401 (autouse)

LONG = "\n".join(f"def f{n}():\n    return {n}" for n in range(1, 301)) + "\n"  # 600 lines


def _box(tmp_path: Path):
    (tmp_path / "mod.py").write_text(LONG)
    box, _ran = _project(tmp_path)

    def terminal(args: dict[str, Any]) -> str:  # runs the scripted read-only command for real, in the project
        done = subprocess.run(args["command"], shell=True, cwd=tmp_path, capture_output=True, text=True)
        return f"[ok · 0.0s · sandbox · {tmp_path}]\n" + done.stdout

    box.native = {**box.native, "terminal": NativeTool("terminal", "run", {"type": "object", "properties": {}}, terminal)}
    return box


def _results(client: Client) -> list[str]:
    return [m["content"] for m in client.calls[-1] if m.get("role") == "tool"]


def _run(tmp_path: Path, calls: list[tuple[str, str]], events: list | None = None) -> tuple[Client, list]:
    box = _box(tmp_path)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events = [] if events is None else events
    turn = _turn(box, client, [], events)
    turn.run("look at mod.py")
    return client, events


def test_an_unchanged_reread_points_to_the_earlier_result_and_earlier_messages_stay_byte_identical(tmp_path):
    client, events = _run(tmp_path, [("file_read", '{"path": "mod.py", "offset": 1, "limit": 100}'),
                                     ("file_read", '{"path": "mod.py", "offset": 20, "limit": 30}')])
    first, second = _results(client)
    assert " 50| " in first and first.count("| ") >= 100
    assert "lines 20–49 of mod.py are unchanged" in second and "| " not in second
    # Append-only: what the model saw at the second call is still, byte for byte, what it sees at the end.
    assert [m for m in client.calls[1] if m.get("role") == "tool"][0]["content"] == first
    assert [e for e in events if e["type"] == "read_unchanged"][0]["whole"] is True


def test_an_overlapping_read_shows_only_the_new_lines(tmp_path):
    client, _ = _run(tmp_path, [("file_read", '{"path": "mod.py", "offset": 1, "limit": 50}'),
                                ("file_read", '{"path": "mod.py", "offset": 41, "limit": 20}')])
    second = _results(client)[1]
    assert "[lines 41–50 unchanged; shown in your earlier read]" in second
    assert "\n51| " in second and "\n60| " in second and "45| " not in second


def test_terminal_reads_count_as_reads_both_ways(tmp_path):
    client, _ = _run(tmp_path, [("file_read", '{"path": "mod.py", "offset": 1, "limit": 100}'),
                                ("terminal", '{"command": "sed -n \'10,30p\' mod.py"}'),
                                ("terminal", '{"command": "cat -n mod.py"}'),
                                ("file_read", '{"path": "mod.py", "offset": 500, "limit": 50}')])
    _first, sed, cat, last = _results(client)
    assert sed.startswith("[ok") and "lines 10–30 of mod.py are unchanged" in sed and "return" not in sed
    assert "[lines 1–100 unchanged; shown in your earlier read]" in cat and "\tdef f51():" in cat
    assert "lines 500–549 of mod.py are unchanged" in last  # cat -n displayed them


def test_a_filtered_or_piped_command_is_never_taken_for_a_read(tmp_path):
    client, _ = _run(tmp_path, [("file_read", '{"path": "mod.py", "offset": 1, "limit": 100}'),
                                ("terminal", '{"command": "grep -n return mod.py"}'),
                                ("terminal", '{"command": "cat mod.py | head -20"}')])
    _first, grep, piped = _results(client)
    assert "unchanged" not in grep and "unchanged" not in piped
    assert piped.count("\n") >= 20


def test_content_is_sent_again_after_the_file_changed(tmp_path):
    box = _box(tmp_path)
    client = Client([
        ModelTurn(tool_calls=[ToolCall("a", "file_read", '{"path": "mod.py", "offset": 1, "limit": 40}')]),
        ModelTurn(tool_calls=[ToolCall("b", "file_write", '{"path": "mod.py", "content": "x = 1\\n' + "y = 2\\n" * 50 + '"}')]),
        ModelTurn(tool_calls=[ToolCall("c", "file_read", '{"path": "mod.py", "offset": 1, "limit": 40}')]),
        ModelTurn(content="Done.", finish_reason="stop"),
    ])
    _turn(box, client, ["allow"] * 3, []).run("rewrite mod.py")
    last = _results(client)[-1]
    assert "unchanged" not in last and "1| x = 1" in last


def test_content_is_sent_again_when_the_earlier_copy_left_the_context():
    ledger = read_ledger.ReadLedger()
    path = __file__
    stamp = read_ledger.stamp_of(path)
    message = {"role": "tool", "content": "the read"}
    ledger.register(path, stamp, [(1, "a"), (2, "b")], "c1")
    ledger.attach("c1", message, "file_read of lines 1–2")
    assert ledger.shown(path, stamp, [(1, "a"), (2, "b")], [message])[0] == [1, 2]
    assert ledger.shown(path, stamp, [(1, "a")], [])[0] == []  # dropped from the conversation
    message["content"] = "[summary of the read]"  # compacted, trimmed or shrunk in place
    assert ledger.shown(path, stamp, [(1, "a")], [message])[0] == []
    assert ledger.shown(path, stamp, [(1, "changed")], [message])[0] == []


def test_terminal_read_parsing():
    tr = read_ledger.terminal_read
    assert tr("cat -n a.py") == ("cat", "a.py", 1, 0)
    assert tr("cd /w && sed -n '5,9p' a.py") == ("sed", "a.py", 5, 9)
    assert tr("head -n 30 a.py") == ("head", "a.py", 1, 30)
    assert tr("tail -20 a.py") == ("tail", "a.py", -20, 0)
    assert tr("nl -ba a.py") == ("nl", "a.py", 1, 0)
    for other in ("cat a.py b.py", "cat -A a.py", "sed -i 's/a/b/' a.py", "sed -n '/x/p' a.py", "grep x a.py",
                  "cat a.py > b.py", "cat $(echo a.py)", "head -c 10 a.py", "python3 a.py"):
        assert tr(other) is None, other


def test_a_terminal_read_outside_the_project_or_of_a_secret_is_not_tracked(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / ".env").write_text("KEY=1\n")
    (tmp_path / "outside.txt").write_text("hello\n")
    box = _box(tmp_path / "p")
    turn = _turn(box, Client([]), [], [])
    assert turn._ledger_target(str(tmp_path / "p" / ".env")) is None
    assert turn._ledger_target(str(tmp_path / "outside.txt")) is None
    assert turn._ledger_target(str(tmp_path / "p" / "mod.py")) == (tmp_path / "p" / "mod.py").resolve()


def test_a_continue_turn_carries_the_current_lines_and_a_reread_of_them_points_there(tmp_path):
    (tmp_path / "mod.py").write_text(LONG)
    previous = {"execution": {"project_id": "p"}, "tool_runs": [
        {"tool_name": "file_read", "status": "complete", "outcome": {"success": True, "output":
            f"{tmp_path}/mod.py (600 lines)\n" + "\n".join(f"{n:>4}| {LONG.splitlines()[n - 1]}" for n in range(1, 41))},
         "canonical_arguments": {"path": "mod.py", "limit": 40}},
        {"tool_name": "terminal", "status": "complete", "outcome": {"success": True, "output": f"[ok · 0.1s · sandbox · {tmp_path}]\n..."},
         "canonical_arguments": {"command": "sed -n '35,60p' mod.py"}},
        {"tool_name": "terminal", "status": "complete", "outcome": {"success": True, "output": f"[ok · 0.1s · sandbox · {tmp_path}]\n..."},
         "canonical_arguments": {"command": "cat .env"}},
    ]}
    (tmp_path / ".env").write_text("SECRET=1\n")
    ranges = work_record.carried_ranges(previous, str(tmp_path), "p")
    assert ranges == [((tmp_path / "mod.py").resolve(), 1, 60)]  # merged; the secret is never carried

    box = _box(tmp_path)
    numbered = [(n, LONG.splitlines()[n - 1]) for n in range(1, 61)]
    client = Client([ModelTurn(tool_calls=[ToolCall("a", "file_read", '{"path": "mod.py", "offset": 10, "limit": 20}')]),
                     ModelTurn(content="Done.", finish_reason="stop")])
    turn = _turn(box, client, [], [])
    turn.request_note = "[carried lines]"
    turn.carried_reads = [{"path": str(tmp_path / "mod.py"), "stamp": read_ledger.stamp_of(str(tmp_path / "mod.py")),
                           "numbered": numbered}]
    turn.run("continue")
    reread = _results(client)[0]
    assert "unchanged since your earlier read (the current contents carried at the start of this request)" in reread


def test_the_carried_note_reads_current_contents_within_its_budget(tmp_path, monkeypatch):
    from agent.lean.runtime import LeanSession

    (tmp_path / "mod.py").write_text("".join(f"value_{n} = {'x' * 60!r}\n" for n in range(1, 601)))  # ~43K chars
    rt = LeanSession.__new__(LeanSession)
    rt.project_root = str(tmp_path)
    monkeypatch.setattr(rt, "_active_project", lambda: "p", raising=False)
    monkeypatch.setattr(work_record, "carried_ranges",
                        lambda *a: [((tmp_path / "mod.py"), 1, 600), ((tmp_path / "mod.py"), 590, 600)])
    note = rt._carried_contents({})
    assert "  590| value_590 = " in note and "    1| " not in note  # the 600-line range doesn't fit; the next does
    assert [len(c["numbered"]) for c in rt._carried_view] == [11]
    os.utime(tmp_path / "mod.py", ns=(1, 1))
