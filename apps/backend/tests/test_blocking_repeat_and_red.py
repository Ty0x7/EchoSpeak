"""The identical-call guard and the failure streak, by what actually changed (owner's rule).

3. The third identical call is refused. Its count starts again only when the file's contents changed, or the output
   changed (times, durations, process ids, ports, UUIDs/hex ids and temp paths ignored). A re-read loop
   (a file read with file_read, then read again and again with `sed -n` in the terminal) is still caught.
4. "Three red test runs" is not a stop: red, a change, red again is the work. Only the same failure again with
   nothing changed in between is a streak. The work clock is not touched.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool
from tests.test_harness_eval_findings import Client, _owner_setup, _project, _turn  # noqa: F401 (autouse)
from tests.test_repeat_read_guard import PAGE, _read, compacted  # noqa: F401 (autouse)

OBJ = {"type": "object", "properties": {}}
READ = '{"path": "index.html"}'
REFUSED = "You already called"


def _session(tmp_path: Path, calls, terminal=None, extra=None, root=True):
    (tmp_path / "index.html").write_text(PAGE)
    box, ran = _project(tmp_path)
    if not root:
        box.project_root = ""
    if terminal is not None:
        box.native["terminal"] = NativeTool("terminal", "run", OBJ, terminal)
    for name, func in (extra or {}).items():
        box.native[name] = NativeTool(name, name, OBJ, func)
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", name, args)]) for i, (name, args) in enumerate(calls)]
    client = Client(turns + [ModelTurn(content="Done.", finish_reason="stop")])
    events: list = []
    _turn(box, client, ["allow"] * 40, events).run("Build a small game as one index.html in this folder.")
    return [[m for m in call if m.get("role") == "tool"][-1]["content"] for call in client.calls[1:]], events


def _cmd(command: str):
    return ("terminal", '{"command": "%s"}' % command)


# ── item 3: the normaliser ───────────────────────────────────────────────

def test_times_durations_ids_ports_and_temp_paths_are_ignored():
    from agent.lean import repeat_guard
    a = ("[ok · 1.2s · sandbox · /home/p] built in 340ms at 2001-01-01 10:20:30, pid 4412 on http://localhost:5173/ "
         "run 3f2a9b1c-1111-2222-3333-444455556666 id 3f2a9b1c7d tmp /tmp/abc123/x.js")
    b = ("[ok · 2.9s · sandbox · /home/p] built in 12ms at 2001-01-01 10:25:41, pid 4999 on http://localhost:5199/ "
         "run aaaaaaaa-1111-2222-3333-444455556666 id aa11bb22cc tmp /tmp/zzz/x.js")
    assert repeat_guard.output_digest(a) == repeat_guard.output_digest(b)


def test_a_different_result_is_a_different_output():
    from agent.lean import repeat_guard
    assert repeat_guard.output_digest("3 failed, 2 passed in 0.3s") != repeat_guard.output_digest("2 failed, 3 passed in 0.3s")
    assert repeat_guard.output_digest("error TS2307 at line 3") != repeat_guard.output_digest("error TS2307 at line 4")


# ── item 3: terminal and output-based repeats ────────────────────────────

def test_a_command_whose_output_changed_is_not_a_repeat(tmp_path):
    outputs = iter(["[ok · 1.0s · sandbox · /p]\n3 files built", "[ok · 1.1s · sandbox · /p]\n2 files built",
                    "[ok · 1.0s · sandbox · /p]\n1 file built", "[ok · 1.0s · sandbox · /p]\n0 files built"])
    seen = []
    results, _ = _session(tmp_path, [_cmd("make status")] * 4, terminal=lambda a: seen.append(1) or next(outputs))
    assert len(seen) == 4 and not any(REFUSED in r for r in results[:4])   # before: the 3rd was refused


def test_the_same_output_with_only_times_and_ids_changed_is_still_a_repeat(tmp_path):
    outputs = iter([f"[ok · {n}.0s · sandbox · /p]\nwatching since 03:0{n}:11, pid {400 + n}, port 300{n}" for n in range(1, 5)])
    seen = []
    results, _ = _session(tmp_path, [_cmd("make watch")] * 3, terminal=lambda a: seen.append(1) or next(outputs))
    assert len(seen) == 2 and REFUSED in results[2]


# ── item 3: file reads ───────────────────────────────────────────────────

def test_a_file_changed_outside_the_tools_is_not_a_repeat(tmp_path):
    """Read twice, a background process rewrites the file, read a third time (nothing but a poll ran in between)."""
    def poll(args):
        (tmp_path / "index.html").write_text(PAGE + "// rebuilt\n")
        return "still running"
    results, _ = _session(tmp_path, [("file_read", READ), ("file_read", READ), ("process_output", "{}"), ("file_read", READ)],
                          extra={"process_output": poll})
    assert REFUSED not in results[3]                                        # before: refused as a 3rd identical call


def test_a_file_read_in_between_other_commands_is_still_a_repeat_when_nothing_changed(tmp_path):
    """The old guard forgot every read after any terminal command; unchanged contents are now what counts."""
    results, _ = _session(tmp_path, [("file_read", READ), _cmd("echo a"), ("file_read", READ), _cmd("echo b"), ("file_read", READ)],
                          terminal=lambda a: "[ok · 0.1s · sandbox · /p]\n" + a["command"])
    assert REFUSED in results[4]                                           # before: the terminal commands reset it


def test_a_file_whose_contents_changed_through_the_terminal_is_read_again(tmp_path):
    def sed_i(args):
        (tmp_path / "index.html").write_text(PAGE.replace("wave1()", "waveOne()"))
        return "[ok · 0.1s · sandbox · /p]\n"
    results, _ = _session(tmp_path, [("file_read", READ), ("file_read", READ), _cmd("sed -i s/wave1/waveOne/ index.html"),
                                     ("file_read", READ)], terminal=sed_i)
    assert REFUSED not in results[3] and "waveOne" in results[3]


# ── item 3: a re-read loop through the terminal ─────────

FIRST = [_read(1, 200), _read(201, 200), _read(1, 201)]


def test_the_owners_sed_loop_is_still_caught_when_the_file_is_only_touched(tmp_path):
    """Same contents, a new modification time: not a change. Before: the touch let every sed run again."""
    def touch(args):
        os.utime(tmp_path / "index.html", (time.time() + 5, time.time() + 5))
        return "[ok · 0.1s · sandbox · /p]\n"
    sed = _cmd("sed -n '50,150p' index.html")
    results, events = _session(tmp_path, FIRST + [_cmd("touch index.html"), sed], terminal=touch)
    assert results[4].startswith("Not run:")                               # the sed is answered, not run
    assert [e for e in events if e["type"] == "reread_blocked"]


def test_a_sed_of_lines_after_the_contents_really_changed_runs(tmp_path):
    def edit(args):
        (tmp_path / "index.html").write_text(PAGE.replace("wave20()", "waveTwenty()"))
        return "[ok · 0.1s · sandbox · /p]\n"
    sed = _cmd("sed -n '50,150p' index.html")
    results, events = _session(tmp_path, FIRST + [_cmd("sed -i s/wave20/waveTwenty/ index.html"), sed], terminal=edit)
    assert not [e for e in events if e["type"] == "reread_blocked"]


# ── item 4: red, fix, red is not a streak ────────────────────────────────

RED = ("[exit code 1 · 0.4s · sandbox · /p]\nFAILED tests/test_game.py::test_wave - AssertionError: 3 != 4\n"
       "E   AssertionError: 3 != 4\n1 failed, 4 passed in 0.31s")
OTHER_RED = ("[exit code 1 · 0.4s · sandbox · /p]\nFAILED tests/test_game.py::test_spawn - AssertionError: 0 != 1\n"
             "E   AssertionError: 0 != 1\n1 failed, 4 passed in 0.28s")
NOTE = "failed 3 times in a row"
EDIT = ("file_edit", '{"path": "game.py", "old_text": "a", "new_text": "b"}')
RUN = _cmd("pytest -q")


def _red_session(calls, outputs, tmp_path, monkeypatch):
    """Real edits: file_edit writes game.py, so a rerun after it is a real rerun."""
    from agent.lean import evidence
    from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn as lean_turn
    monkeypatch.setattr(evidence, "_resolve", lambda raw: (tmp_path / str(raw)) if str(raw or "").strip() else None)
    feed, runs, edits = iter(outputs), [], []

    def terminal(args):
        runs.append(args.get("command"))
        return next(feed)

    def edit(args):
        edits.append(1)
        (tmp_path / "game.py").write_text(f"version {len(edits)}\n")
        return "Edited game.py"

    box = _toolbox({"terminal": terminal, "file_edit": edit})
    client = ScriptedClient([ModelTurn(tool_calls=[ToolCall(f"c{i}", n, a)]) for i, (n, a) in enumerate(calls)]
                            + [ModelTurn(content="done")])
    lean_turn(client, box, []).run("fix the tests")
    return [str(c[-1]["content"]) for c in client.calls[1:]], runs


@pytest.fixture
def _terminal_allowed(monkeypatch):
    from config import config
    monkeypatch.setattr(config, "file_tool_root", "")
    for switch in ("enable_system_actions", "allow_terminal_commands", "allow_file_write"):
        monkeypatch.setattr(config, switch, True)


def test_red_fix_red_fix_red_is_not_a_stop(_terminal_allowed, tmp_path, monkeypatch):
    results, runs = _red_session([RUN, EDIT, RUN, EDIT, RUN], [RED, RED, RED], tmp_path, monkeypatch)
    assert runs == ["pytest -q"] * 3                                       # all three really ran, red
    assert not any(NOTE in r or REFUSED in r for r in results)             # before: the third red run was told to stop


def test_the_same_failure_three_times_with_nothing_changed_still_is(_terminal_allowed, tmp_path, monkeypatch):
    results, runs = _red_session([RUN, _cmd("pytest -q tests"), _cmd("pytest -q tests/test_game.py")], [RED, RED, RED],
                                 tmp_path, monkeypatch)
    assert len(runs) == 3 and NOTE in results[2]


def test_a_refused_repeat_in_between_does_not_reset_the_streak(_terminal_allowed, tmp_path, monkeypatch):
    results, runs = _red_session([RUN, RUN, RUN, _cmd("pytest -q tests")], [RED, RED, RED], tmp_path, monkeypatch)
    assert REFUSED in results[2] and len(runs) == 3 and NOTE in results[3]


def test_alternating_failures_with_nothing_changed_are_still_a_streak(_terminal_allowed, tmp_path, monkeypatch):
    commands = [_cmd(f"pytest -q -k t{n}") for n in range(5)]
    results, runs = _red_session(commands, [RED, OTHER_RED, RED, OTHER_RED, RED], tmp_path, monkeypatch)
    assert NOTE in results[4]


def test_a_failure_that_changes_every_run_is_not_a_streak_either(_terminal_allowed, tmp_path, monkeypatch):
    outputs = [RED, OTHER_RED, RED.replace("3 != 4", "5 != 6").replace("test_wave", "test_third")]
    results, runs = _red_session([RUN, _cmd("pytest -q tests"), _cmd("pytest -q tests/test_game.py")], outputs, tmp_path, monkeypatch)
    assert len(runs) == 3 and not any(NOTE in r for r in results)


def test_other_failing_commands_still_count_as_before(_terminal_allowed, tmp_path, monkeypatch):
    broken = "[exit code 2 · 0.1s · sandbox · /p]\nsh: nosuchtool: not found"
    results, _ = _red_session([_cmd("nosuchtool a"), _cmd("nosuchtool b"), _cmd("nosuchtool c")], [broken] * 3, tmp_path, monkeypatch)
    assert NOTE in results[2]


# ── item 3: a changing token in the command's own output ──────────────────

@pytest.mark.parametrize("suffix", ["; echo $RANDOM", "; date", "; echo $$", "; echo $(date +%s)"])
def test_a_command_that_prints_something_changing_is_still_a_repeat(tmp_path, suffix):
    counter = iter(range(100, 200))
    seen = []
    command = "sed -n '50,150p' index.html" + suffix
    results, _ = _session(tmp_path, [_cmd(command)] * 6,
                          terminal=lambda a: seen.append(1) or f"[ok · 0.1s · sandbox · /p]\nline\n{next(counter)}")
    assert len(seen) == 2 and all(REFUSED in r for r in results[2:])        # as on main: caught on the third call


def test_python_object_addresses_are_ignored():
    from agent.lean import repeat_guard
    a = "FAILED test_x - <Game object at 0x7f3a2b1c4d90> != 3"
    b = "FAILED test_x - <Game object at 0x7f99aa00bb10> != 3"
    assert repeat_guard.output_digest(a) == repeat_guard.output_digest(b)


# ── item 4: a change is a change in file contents, by any route ───────────

def _red_loop(tmp_path, monkeypatch, calls, terminal_extra=None, edit=None, with_root=True):
    from agent.lean import evidence
    from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn as lean_turn
    monkeypatch.setattr(evidence, "_resolve", lambda raw: (tmp_path / str(raw)) if str(raw or "").strip() else None)
    (tmp_path / "game.py").write_text("version 0\n")
    runs = []

    def terminal(args):
        command = args.get("command")
        if command.startswith("pytest"):
            runs.append(command)
            return RED
        return terminal_extra(command)

    box = _toolbox({"terminal": terminal, "file_edit": edit or (lambda a: "Edited game.py")})
    if with_root:
        box.project_root = str(tmp_path)
    client = ScriptedClient([ModelTurn(tool_calls=[ToolCall(f"c{i}", n, a)]) for i, (n, a) in enumerate(calls)]
                            + [ModelTurn(content="done")])
    lean_turn(client, box, []).run("fix the tests")
    return [str(c[-1]["content"]) for c in client.calls[1:]], runs


@pytest.mark.parametrize("with_root", [True, False])
def test_red_then_a_terminal_fix_then_red_is_not_a_stop(_terminal_allowed, tmp_path, monkeypatch, with_root):
    """sed -i, a formatter or a patch script changes the file's contents: that is a change."""
    n = {"v": 0}

    def extra(command):
        n["v"] += 1
        (tmp_path / "game.py").write_text(f"version {n['v']}\n")
        return "[ok · 0.1s · sandbox · /p]\n"

    variants = ["pytest -q", "pytest -q tests", "pytest -q tests/test_game.py", "pytest tests -q", "pytest -x -q"]
    calls = []
    for i in range(4):
        calls += [_cmd(variants[i]), _cmd(f"sed -i s/version/ver/ game.py # {i}")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls + [_cmd(variants[4])], terminal_extra=extra, with_root=with_root)
    assert len(runs) == 5 and not any(NOTE in r for r in results)          # before: a note at the fifth red run


@pytest.mark.parametrize("with_root", [True, False])
def test_edits_that_leave_the_bytes_alone_are_not_a_change(_terminal_allowed, tmp_path, monkeypatch, with_root):
    """Ten reds of the same failure, each followed by an 'edit' that reports success and changes nothing: the
    streak note still comes, as often as it did before (every third run)."""
    def same_bytes(args):
        (tmp_path / "game.py").write_text("version 0\n")
        return "Edited game.py"

    calls = []
    for i in range(10):
        calls += [_cmd("pytest -q"), ("file_edit", json.dumps({"path": "game.py", "old_text": "version 0", "new_text": "version 0", "n": i}))]
    results, runs = _red_loop(tmp_path, monkeypatch, calls, edit=same_bytes, with_root=with_root)
    notes = [i for i, r in enumerate(results) if "times in a row in this request" in r]
    assert len(runs) == 10 and len(notes) >= 3                              # main: notes at 3, 6 and 9


def test_a_refusal_after_the_third_red_run_carries_no_second_note(_terminal_allowed, tmp_path, monkeypatch):
    third = [_cmd("pytest -q a"), _cmd("pytest -q b"), _cmd("pytest -q b"), _cmd("pytest -q b")]
    results, runs = _red_loop(tmp_path, monkeypatch, third, terminal_extra=lambda c: "")
    assert len(runs) == 3 and NOTE in results[2] and REFUSED in results[3] and NOTE not in results[3]


def test_a_refusal_is_not_counted_as_a_failure_of_its_own(_terminal_allowed, tmp_path, monkeypatch):
    # Three refusals of the same text would reach three of their own and note, if refusals counted as runs.
    results, runs = _red_loop(tmp_path, monkeypatch, [RUN, RUN, RUN, RUN, RUN, RUN], terminal_extra=lambda c: "")
    assert len(runs) == 2 and not any(NOTE in r for r in results)


# ── item 3: no list of changing tokens is complete ────────────────────────

def _run_variant(tmp_path, suffix, counter_start=100):
    import subprocess
    ran = []

    def terminal(args):
        ran.append(1)
        return f"[ok · 0.1s · sandbox · /p]\n" + f"{counter_start + len(ran)}"

    results, _ = _session(tmp_path, [_cmd("sed -n '50,150p' index.html" + suffix)] * 8, terminal=terminal)
    return len(ran), sum(REFUSED in r for r in results)


@pytest.mark.parametrize("suffix", ["; cat /proc/uptime", "; python3 -c 'import time;print(time.time())'",
                                    "; echo $BASHPID", "; cat /proc/loadavg"])
def test_the_four_review_variants_run_no_more_than_before(tmp_path, suffix):
    ran, refused = _run_variant(tmp_path, suffix)
    assert ran == 2 and refused == 6


def test_an_unlisted_changing_token_buys_at_most_two_more_runs(tmp_path):
    ran, refused = _run_variant(tmp_path, "; wc -c < notes.txt")          # nothing on any list
    assert ran == 5 and refused == 3                                       # before this cap: 8 of 8


def test_a_refused_call_is_never_counted_as_a_red_run(_terminal_allowed):
    from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn as lean_turn
    turn = lean_turn(ScriptedClient([]), _toolbox({"terminal": lambda a: ""}), [])
    args = {"command": "pytest -q"}
    assert [turn._red_streak("terminal", args, RED, "failed") for _ in range(2)] == [1, 2]
    assert turn._red_streak("terminal", args, "Not run: this exact call was already denied", "skipped") == -1
    assert turn._red_streak("terminal", args, "Not run: this exact call was already denied", "refused") == -1
    assert turn._red_streak("terminal", args, RED, "failed") == 3


# ── the project state: regular files only, cheap in big projects ──────────

def _child_python(code: str, timeout: float = 15.0):
    """Run code in a child process, so a hang fails the test (timeout) instead of hanging the suite."""
    import subprocess
    import sys
    backend = Path(__file__).resolve().parents[1]
    script = "import resource; resource.setrlimit(resource.RLIMIT_AS, (800*2**20, 800*2**20))\n" + code
    return subprocess.run([sys.executable, "-c", script], cwd=backend, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "PYTHONPATH": str(backend)})


def test_a_pipe_in_the_project_is_never_opened(tmp_path):
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "a.py").write_text("x = 1\n")
    done = _child_python(f"from agent.lean import read_ledger as r\n"
                         f"print(r.tree_state({str(tmp_path)!r})[0] is not None, r.content_stamp({str(tmp_path / 'pipe')!r}))")
    assert done.returncode == 0 and done.stdout.split()[0] == "True", done.stderr[-300:]


def test_a_symlink_to_a_device_is_not_read_and_a_symlink_is_not_followed(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "a.py").write_text("x = 1\n")
    (tmp_path / "proj" / "zero").symlink_to("/dev/zero")
    (tmp_path / "outside.txt").write_text("one")
    (tmp_path / "proj" / "link.txt").symlink_to(tmp_path / "outside.txt")
    code = (f"from agent.lean import read_ledger as r\n"
            f"print(r.tree_state({str(tmp_path / 'proj')!r})[0], r.content_stamp({str(tmp_path / 'proj' / 'zero')!r}))")
    first = _child_python(code)
    assert first.returncode == 0, first.stderr[-300:]                      # before: MemoryError / hang
    (tmp_path / "outside.txt").write_text("two")
    assert _child_python(code).stdout == first.stdout                      # the target outside is not read


def test_a_fix_behind_a_folder_past_the_file_cap_counts(_terminal_allowed, tmp_path, monkeypatch):
    """4100 files in env/ come first in the walk; the fixes are file-tool edits of src/game.py (not a git folder)."""
    (tmp_path / "env").mkdir()
    for i in range(4100):
        (tmp_path / "env" / f"f{i}.txt").write_text("x")
    (tmp_path / "src").mkdir()
    n = {"v": 0}

    def edit(args):
        n["v"] += 1
        (tmp_path / "src" / "game.py").write_text(f"v{n['v']}\n")
        return "Edited"
    calls = []
    for i, c in enumerate(["pytest -q", "pytest -q a", "pytest -q b", "pytest -q c"]):
        calls += [_cmd(c), ("file_edit", json.dumps({"path": "src/game.py", "old_text": "a", "new_text": "b"}))]
    results, runs = _red_loop(tmp_path, monkeypatch, calls[:-1], edit=edit)
    assert len(runs) == 4 and not any(NOTE in r for r in results)


def _git_project(tmp_path, bulk=0):
    import subprocess
    git = ["git", "-c", "user.email=a@b.c", "-c", "user.name=t"]
    (tmp_path / "game.py").write_text("version 0\n")
    (tmp_path / ".gitignore").write_text("env/\n")
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*git, "add", "game.py", ".gitignore"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-qm", "x"], cwd=tmp_path, check=True)
    if bulk:
        (tmp_path / "env").mkdir()
        for i in range(bulk):
            (tmp_path / "env" / f"f{i}.txt").write_text("x")


def test_in_a_git_project_a_terminal_fix_counts_and_a_same_bytes_rewrite_does_not(_terminal_allowed, tmp_path, monkeypatch):
    _git_project(tmp_path, bulk=5000)                                      # big and ignored: past any file cap
    n = {"v": 0}

    def fix(command):
        n["v"] += 1
        (tmp_path / "game.py").write_text(f"version {n['v']}\n")
        return "[ok · 0.1s · sandbox · /p]\n"
    cmds = ["pytest -q", "pytest -q a", "pytest -q b", "pytest -q c"]
    calls = []
    for i, c in enumerate(cmds):
        calls += [_cmd(c), _cmd(f"sed -i s/x/y/ game.py # {i}")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls[:-1], terminal_extra=fix)
    assert len(runs) == 4 and not any(NOTE in r for r in results)

    def same(command):
        (tmp_path / "game.py").write_text("version 0\n")
        return "[ok · 0.1s · sandbox · /p]\n"
    results, runs = _red_loop(tmp_path, monkeypatch, calls[:-1], terminal_extra=same)
    assert any("times in a row in this request" in r for r in results)


def test_a_test_command_that_writes_a_report_is_not_a_change(_terminal_allowed, tmp_path, monkeypatch):
    """The command's own writes (a report with a timestamp) happen during the run, not between runs."""
    from agent.lean import evidence
    from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn as lean_turn
    monkeypatch.setattr(evidence, "_resolve", lambda raw: (tmp_path / str(raw)) if str(raw or "").strip() else None)
    (tmp_path / "game.py").write_text("version 0\n")
    n = {"v": 0}

    def terminal(args):
        n["v"] += 1
        (tmp_path / "report.xml").write_text(f"<report time='{n['v']}'/>")
        return RED
    box = _toolbox({"terminal": terminal})
    box.project_root = str(tmp_path)
    cmds = ["pytest -q", "pytest -q a", "pytest -q b", "pytest -q c", "pytest -q d", "pytest -q e"]
    client = ScriptedClient([ModelTurn(tool_calls=[ToolCall(f"c{i}", "terminal", json.dumps({"command": c}))])
                             for i, c in enumerate(cmds)] + [ModelTurn(content="done")])
    lean_turn(client, box, []).run("fix the tests")
    results = [str(c[-1]["content"]) for c in client.calls[1:]]
    assert [i for i, r in enumerate(results) if NOTE in r or "times in a row in this request" in r][:1] == [2]   # before: never


def test_changes_inside_skipped_folders_are_not_changes(_terminal_allowed, tmp_path, monkeypatch):
    (tmp_path / "node_modules").mkdir()
    n = {"v": 0}

    def churn(command):
        n["v"] += 1
        (tmp_path / "node_modules" / "x.js").write_text(str(n["v"]))
        return "[ok · 0.1s · sandbox · /p]\n"
    calls = [_cmd("pytest -q"), _cmd("touch node_modules/x.js"), _cmd("pytest -q a"), _cmd("touch node_modules/y.js"), _cmd("pytest -q b")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls, terminal_extra=churn)
    assert "times in a row in this request" in results[4]


def test_a_pure_read_between_red_runs_is_not_a_change(_terminal_allowed, tmp_path, monkeypatch):
    calls = [_cmd("pytest -q"), _cmd("sed -n '1,5p' game.py"), _cmd("pytest -q a"), _cmd("sed -n '1,4p' game.py"), _cmd("pytest -q b")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls, terminal_extra=lambda c: "[ok · 0.1s · sandbox · /p]\nversion 0",
                              with_root=False)
    assert "times in a row in this request" in results[4]


@pytest.mark.parametrize("with_root", [True, False])
def test_an_identical_command_cannot_refill_its_own_budget(tmp_path, with_root):
    (tmp_path / "notes.txt").write_text("n")
    ran = []
    box_args = {}

    def terminal(args):
        ran.append(1)
        return f"[ok · 0.1s · sandbox · /p]\n{100 + len(ran)}"

    command = "sed -n '50,150p' index.html; wc -c < notes.txt"
    if with_root:
        results, _ = _session(tmp_path, [_cmd(command)] * 10, terminal=terminal)
    else:
        results, _ = _session(tmp_path, [_cmd(command)] * 10, terminal=terminal, root=False)
    assert len(ran) == 5 and sum(REFUSED in r for r in results) == 5       # blind: was 10 of 10


def test_the_budget_comes_back_after_a_real_change_between_calls(tmp_path):
    ran = []

    def terminal(args):
        ran.append(args["command"])
        if args["command"].startswith("make fix"):
            (tmp_path / "index.html").write_text(PAGE + f"// fix {len(ran)}\n")
        return f"[ok · 0.1s · sandbox · /p]\n{len(ran)}"
    command = "sed -n '50,150p' index.html; wc -c < notes.txt"
    results, _ = _session(tmp_path, [_cmd(command)] * 4 + [_cmd("make fix")] + [_cmd(command)] * 3, terminal=terminal)
    assert sum(1 for c in ran if c == command) == 7                         # 4 before the fix (cap), 3 after it (refilled)


def test_the_refusal_counts_the_calls_that_really_happened(tmp_path):
    count = iter(range(100, 200))
    results, _ = _session(tmp_path, [_cmd("sed -n '1,9p' index.html; wc -c < notes.txt")] * 8,
                          terminal=lambda a: f"[ok · 0.1s · sandbox · /p]\n{next(count)}")
    text = [r for r in results if REFUSED in r][0]
    assert "5 times" in text and "offset and limit" not in text


def test_a_symlink_that_points_somewhere_else_is_a_change(tmp_path):
    from agent.lean import read_ledger
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    (tmp_path / "link").symlink_to("a.txt")
    first = read_ledger.tree_state(str(tmp_path))[0]
    (tmp_path / "link").unlink()
    (tmp_path / "link").symlink_to("b.txt")
    assert read_ledger.tree_state(str(tmp_path))[0] != first


def test_git_going_quiet_mid_run_is_not_a_change(_terminal_allowed, tmp_path, monkeypatch):
    """A config include planted between two red runs stops git from answering (the digest would switch from git to
    the file walk). That is "unknown", not a change: the stuck count must not restart."""
    from agent.lean import read_ledger
    _git_project(tmp_path)
    include = tmp_path / "evil.cfg"
    include.write_text("[core]\n\tabbrev = 7\n")

    def extra(command):
        if command.startswith("plant"):
            with (tmp_path / ".git" / "config").open("a") as fh:
                fh.write(f"[include]\n\tpath = {include}\n")
        return "[ok · 0.1s · sandbox · /p]\n"
    before = read_ledger.tree_state(str(tmp_path))[0]
    calls = [_cmd("pytest -q"), _cmd("plant"), _cmd("true"), _cmd("pytest -q a"), _cmd("true # 2"), _cmd("pytest -q b")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls, terminal_extra=extra)
    assert before.startswith("git:") and read_ledger.tree_state(str(tmp_path))[0].startswith("walk:")   # it did flip
    assert "times in a row in this request" in results[5]


def test_git_going_quiet_in_a_project_past_the_walk_limit_is_not_a_change(_terminal_allowed, tmp_path, monkeypatch):
    """Same as above in a project with more files than the walk looks at: the walk is capped, so the state is the
    loose kind, and a switch from git to it must still be "unknown", not a change."""
    from agent.lean import read_ledger
    monkeypatch.setattr(read_ledger, "TREE_FILE_LIMIT", 20)
    _git_project(tmp_path, bulk=60)
    include = tmp_path / "evil.cfg"
    include.write_text("[core]\n\tabbrev = 7\n")

    def extra(command):
        if command.startswith("plant"):
            with (tmp_path / ".git" / "config").open("a") as fh:
                fh.write(f"[include]\n\tpath = {include}\n")
        return "[ok · 0.1s · sandbox · /p]\n"
    assert read_ledger.tree_state(str(tmp_path))[0].startswith("git:")
    calls = [_cmd("pytest -q"), _cmd("plant"), _cmd("true"), _cmd("pytest -q a"), _cmd("pytest -q b")]
    results, runs = _red_loop(tmp_path, monkeypatch, calls, terminal_extra=extra)
    walked = read_ledger.tree_state(str(tmp_path))
    assert walked[0].startswith("walk:") and walked[1] is True           # it did flip, to the capped walk
    assert "times in a row in this request" in results[4]
