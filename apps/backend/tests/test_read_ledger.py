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
        # A whole-file write needs every line of the file to have been shown (overwrite_scope.coverage_problem).
        ModelTurn(tool_calls=[ToolCall("r", "file_read", '{"path": "mod.py", "offset": 41, "limit": 600}')]),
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


# ── Carried reads follow the authority they were read under (#280 review, 12 December 2026) ──────────────────────
# A "continue" turn re-sends the previous turn's file lines. That is only safe when nothing that decided whether those
# reads were allowed has changed since: the principal, the project and its root, the privacy/offline mode, and the
# permission settings. Each turn records a digest of those, and lines are carried only when the digests match.

def _carry_session(tmp_path, monkeypatch, recorded):
    from agent.lean.runtime import LeanSession

    (tmp_path / "mod.py").write_text(LONG)
    rt = LeanSession.__new__(LeanSession)
    rt.project_root, rt.session_id, rt.execution_id, rt.caller_role = str(tmp_path), "s", "now", "owner"
    metadata = {} if recorded is None else {"read_authority": recorded}
    last = {"execution": {"project_id": "p", "metadata": metadata}, "tool_runs": [
        {"tool_name": "file_read", "status": "complete", "canonical_arguments": {"path": "mod.py", "limit": 40},
         "outcome": {"success": True, "output": f"{tmp_path}/mod.py (600 lines)\n"
                     + "\n".join(f"{n:>4}| {LONG.splitlines()[n - 1]}" for n in range(1, 41))}}]}
    monkeypatch.setattr(rt, "_active_project", lambda: "p", raising=False)
    monkeypatch.setattr(rt, "_continued", lambda: ("fix the bug in mod.py", last), raising=False)
    return rt


def test_carried_reads_need_the_same_authority_as_when_they_were_read(tmp_path, monkeypatch):
    same = _carry_session(tmp_path, monkeypatch, "A")._continuation_note(allow_reads=True, authority="A")
    assert "Current contents of what the last turn read" in same and "Previously observed file ranges" in same
    for recorded, current in (("A", "B"), (None, "A"), ("", ""), ("A", "")):
        note = _carry_session(tmp_path, monkeypatch, recorded)._continuation_note(allow_reads=True, authority=current)
        assert "continues earlier work" in note, (recorded, current)  # the objective still carries over
        assert "Current contents" not in note and "Previously observed" not in note, (recorded, current)
        assert "def f1()" not in note, (recorded, current)


def test_the_read_authority_changes_with_principal_project_privacy_and_permissions(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import agent.state
    from agent import privacy
    from agent.lean import runtime
    from config import config

    state = SimpleNamespace(active_project_id="p")
    monkeypatch.setattr(agent.state, "get_state_store", lambda: SimpleNamespace(get_thread_state=lambda _s: state))
    roots = {"root": str(tmp_path)}
    monkeypatch.setattr(runtime, "project_root_for_session", lambda _s: roots["root"])
    rt = runtime.LeanSession.__new__(runtime.LeanSession)
    rt.session_id, rt.caller_role, rt.principal_id, rt.project_root = "s", "owner", "owner-1", str(tmp_path)
    monkeypatch.setattr(rt, "_active_project", lambda: state.active_project_id, raising=False)
    mode = {"value": "standard"}
    monkeypatch.setattr(privacy, "mode", lambda: mode["value"])
    base = rt._read_authority()
    assert base and rt._read_authority() == base  # stable while nothing changes

    def changed(apply, undo) -> str:
        apply()
        try:
            return rt._read_authority()
        finally:
            undo()

    other = tmp_path / "other"
    other.mkdir()
    variants = {
        "principal": changed(lambda: setattr(rt, "principal_id", "guest-2"), lambda: setattr(rt, "principal_id", "owner-1")),
        "project": changed(lambda: setattr(state, "active_project_id", "q"), lambda: setattr(state, "active_project_id", "p")),
        "privacy": changed(lambda: mode.update(value="private"), lambda: mode.update(value="standard")),
        "offline": changed(lambda: mode.update(value="offline"), lambda: mode.update(value="standard")),
        "file write permission": changed(lambda: setattr(config, "allow_file_write", not config.allow_file_write),
                                         lambda: setattr(config, "allow_file_write", not config.allow_file_write)),
        "approval mode": changed(lambda: setattr(config, "lean_approval_mode", "always"),
                                 lambda: setattr(config, "lean_approval_mode", "smart")),
    }
    roots["root"] = str(other)
    rt.project_root = str(other)
    variants["project root"] = rt._read_authority()
    for name, value in variants.items():
        assert value != base, name  # "" (no authority) also differs: nothing is carried then
    rt.caller_role = "guest"
    assert rt._read_authority() == ""  # only the owner's turns carry reads


def test_each_turn_records_its_read_authority_on_its_execution(monkeypatch):
    from types import SimpleNamespace

    import agent.state
    from agent.lean.runtime import LeanSession

    record = SimpleNamespace(metadata={"runtime": "lean_v1"})
    updates = []
    store = SimpleNamespace(get_execution=lambda _id: record,
                            update_execution=lambda _id, **kw: updates.append((_id, kw)))
    monkeypatch.setattr(agent.state, "get_state_store", lambda: store)
    rt = LeanSession.__new__(LeanSession)
    rt.execution_id = "e1"
    rt._record_read_authority("A")
    assert updates == [("e1", {"metadata": {"runtime": "lean_v1", "read_authority": "A"}, "project_thread": False})]
