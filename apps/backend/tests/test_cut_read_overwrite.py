"""A file_read never hides a middle, and a whole-file write needs every line of the file to have been shown.

A long numbered read used to reach the model as its head and tail with a gap between them. The model believed it had
read the whole file and rewrote it with file_write, dropping the code it had never seen; the overwrite guard (#178)
counted any file_read as "read". Now file_read returns whole lines from the requested start and says where to
continue, and file_write over an existing file is refused until every line of its present content has been shown.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

import pytest

from agent.lean import coding, overwrite_scope, tool_outputs
from agent.lean.approvals import get_approval_broker
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from tests.test_lean_runtime import ScriptedClient, _Entry, _turn

# 600 numbered lines of about 40 characters: the numbered read is far over one result (14,000 characters).
LINES = [f"value_{n:03d} = compute({n})  # row {n}" for n in range(1, 601)]
BIG = "\n".join(LINES) + "\n"


@pytest.fixture(autouse=True)
def _permissions_on(monkeypatch):
    from config import config

    monkeypatch.setattr(config, "permissions_enabled", True, raising=False)
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)


@pytest.fixture(autouse=True)
def _tmp_is_readable(monkeypatch, tmp_path):
    """Direct file_read calls may read the test's temp folder (inside a turn, the project root decides)."""
    from agent import tools

    monkeypatch.setattr(tools, "_file_tool_roots", lambda: [tmp_path.resolve()])


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "project"
    root.mkdir(parents=True)
    for name, text in files.items():
        (root / name).write_text(text)
    return root


def _play(monkeypatch, root: Path, request: str, steps: list, *, mode: str = "never", reply: str = "allow",
          interactive: bool = True) -> dict:
    """Play `steps` ((tool, args) or a callable run between calls) with the real file_read and simple write/edit."""
    from agent.lean import settings

    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    monkeypatch.setattr(settings, "read_outline_first", lambda: False)
    box = Toolbox(toolsets=["none"], session_id="t", project_root=str(root))

    def write(args):
        with (root / args["path"]).open("a" if args.get("append") else "w") as handle:
            handle.write(args.get("content", ""))
        return f"Wrote {args['path']}"

    def edit(args):
        text = (root / args["path"]).read_text()
        (root / args["path"]).write_text(text.replace(args["old_text"], args["new_text"]))
        return f"Edited {args['path']}"

    def terminal(args):
        done = subprocess.run(["bash", "-c", args["command"]], cwd=root, capture_output=True, text=True, timeout=20)
        return f"[exit {done.returncode}] {done.stdout}{done.stderr}"

    def move(args):
        (root / args["src"]).replace(root / args["dst"])
        return f"Moved {args['src']} to {args['dst']}"

    obj = {"type": "object"}
    box.native = {"terminal_run": NativeTool("terminal_run", "", obj, terminal),
                  "file_move": NativeTool("file_move", "", obj, move),
                  "file_write": NativeTool("file_write", "", obj, write),
                  "file_edit": NativeTool("file_edit", "", obj, edit),
                  "file_read": NativeTool("file_read", "", obj, coding.file_read)}
    monkeypatch.setattr(box, "entry", lambda name: _Entry("safe", False, "file_ops") if name == "file_read"
                        else _Entry("destructive", True, "file_ops"))
    turns = [ModelTurn(tool_calls=[ToolCall(f"c{i}", tool, json.dumps(args))]) for i, (tool, args) in enumerate(steps)]
    client = ScriptedClient([*turns, ModelTurn(content="Done.")])
    events: list[dict] = []
    turn = _turn(client, box, events)
    turn.interactive = interactive

    def emit(event):
        events.append(event)
        if event["type"] == "approval_request":
            threading.Timer(0.01, lambda: get_approval_broker().resolve(event["id"], reply)).start()

    turn._emit = emit
    turn.run(request)
    ends = [e for e in events if e["type"] == "tool_end"]
    return {"outputs": [str(e.get("output", "")) for e in ends], "events": events,
            "cards": [e for e in events if e["type"] == "approval_request"],
            "text": {p.name: p.read_text() for p in root.iterdir() if p.is_file()}}


def _read(root: Path, name: str, **more) -> tuple[str, dict]:
    return ("file_read", {"path": str(root / name), **more})


def _refused(output: str) -> bool:
    return output.startswith("Not run:") and "haven't seen all of it" in output


REWRITE = "# rewritten\nvalue = 1\n"


# ── file_read ────────────────────────────────────────────────────────────────────────────────────────────────────
def _page(path: Path, **args) -> str:
    """What the model gets for a file_read: the tool's result, fitted to one result by the loop."""
    return coding.whole_lines(coding.file_read({"path": str(path), **args}))


def test_a_long_read_returns_whole_lines_from_the_start_and_says_where_to_continue(tmp_path):
    path = tmp_path / "big.txt"
    path.write_text(BIG)
    out = _page(path, limit=2000)
    assert len(out) <= tool_outputs.RESULT_LIMIT
    rows = [line for line in out.splitlines() if "| " in line]
    last = len(rows)
    assert 0 < last < 600
    assert rows[0].strip().startswith("1| value_001") and rows[-1].strip() == f"{last}| {LINES[last - 1]}"
    assert [int(line.split("|")[0]) for line in rows] == list(range(1, last + 1))  # no gap, no cut line
    assert out.endswith(f"… lines 1–{last} of 600 shown; continue with offset={last + 1}.")
    assert "not shown" not in out and "read_output" not in out


def test_continuing_at_the_offset_picks_up_exactly_after_the_first_page(tmp_path):
    path = tmp_path / "big.txt"
    path.write_text(BIG)
    first = _page(path, limit=2000)
    last = int(first.rsplit("continue with offset=", 1)[1].rstrip(".")) - 1
    second = _page(path, limit=2000, offset=last + 1)
    assert second.splitlines()[1].split("|", 1)[1].strip() == LINES[last]
    assert second.endswith(LINES[-1]) and "shown; continue" not in second  # the rest fits one result


def test_a_small_read_is_unchanged(tmp_path):
    path = tmp_path / "small.txt"
    path.write_text("a\nb\nc\n")
    assert _page(path) == f"{path} (3 lines)\n1| a\n2| b\n3| c"


def test_a_page_of_exactly_one_result_is_left_alone(tmp_path):
    path = tmp_path / "fit.txt"
    path.write_text("\n".join(f"{n:04d}" for n in range(1, 2001)) + "\n")
    raw = coding.file_read({"path": str(path), "limit": 2000})
    assert (len(raw) <= tool_outputs.RESULT_LIMIT) == (_page(path, limit=2000) == raw)


# ── the guard ────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_write_after_only_the_first_page_is_refused_and_the_file_is_untouched(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    out = _play(monkeypatch, root, "Rework big.txt.",
                [_read(root, "big.txt", limit=2000), ("file_write", {"path": "big.txt", "content": REWRITE})])
    assert _refused(out["outputs"][1])
    assert "file_edit" in out["outputs"][1] and "Lines " in out["outputs"][1] and "of 600 were not shown" in out["outputs"][1]
    assert out["text"]["big.txt"] == BIG


def test_a_write_that_keeps_most_lines_is_refused_too(tmp_path, monkeypatch):
    """The guard's own "keeps most of the file" test must not excuse a write made from a partial read."""
    root = _project(tmp_path, {"big.txt": BIG})
    kept = "\n".join(LINES[:500]) + "\n"
    out = _play(monkeypatch, root, "Rework big.txt.",
                [_read(root, "big.txt", limit=2000), ("file_write", {"path": "big.txt", "content": kept})])
    assert _refused(out["outputs"][1]) and out["text"]["big.txt"] == BIG


def test_after_reading_the_rest_with_offset_the_write_runs(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    first = _page(root / "big.txt", limit=2000)
    steps, offset = [_read(root, "big.txt", limit=2000)], int(first.rsplit("offset=", 1)[1].rstrip("."))
    for _ in range(5):
        steps.append(_read(root, "big.txt", limit=2000, offset=offset))
        page = _page(root / "big.txt", limit=2000, offset=offset)
        if "continue with offset=" not in page:
            break
        offset = int(page.rsplit("offset=", 1)[1].rstrip("."))
    steps.append(("file_write", {"path": "big.txt", "content": REWRITE}))
    out = _play(monkeypatch, root, "Rework big.txt.", steps)
    assert out["text"]["big.txt"] == REWRITE


def test_file_edit_is_unaffected_by_a_partial_read(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    out = _play(monkeypatch, root, "Fix big.txt.",
                [_read(root, "big.txt", limit=2000),
                 ("file_edit", {"path": "big.txt", "old_text": "value_001 = compute(1)", "new_text": "value_001 = 0"})])
    assert out["text"]["big.txt"].startswith("value_001 = 0  # row 1\n") and out["text"]["big.txt"].count("\n") == 600


def test_a_file_changed_on_disk_after_reading_resets_what_counts_as_seen(tmp_path, monkeypatch):
    small = "".join(f"line {n}\n" for n in range(1, 31))
    root = _project(tmp_path, {"cfg.txt": small, "other.txt": "x\n"})
    changed = {"n": 0}

    def change():
        (root / "cfg.txt").write_text(small + "added elsewhere\n")
        changed["n"] += 1

    # The whole small file was read, so a write would be fine; after the outside change it needs a new read.
    steps = [_read(root, "cfg.txt"), _read(root, "other.txt"), change, ("file_write", {"path": "cfg.txt", "content": REWRITE})]
    out = _run_with_callable(monkeypatch, root, steps)
    assert changed["n"] == 1 and "changed after you read it" in out["outputs"][-1] and _refused(out["outputs"][-1])
    assert out["text"]["cfg.txt"].endswith("added elsewhere\n")


def test_a_small_file_read_whole_is_written_as_before(tmp_path, monkeypatch):
    root = _project(tmp_path, {"cfg.txt": "a\nb\nc\n"})
    out = _play(monkeypatch, root, "Rework cfg.txt.",
                [_read(root, "cfg.txt"), ("file_write", {"path": "cfg.txt", "content": REWRITE})])
    assert out["text"]["cfg.txt"] == REWRITE


def test_a_file_the_agent_created_itself_is_still_its_own(tmp_path, monkeypatch):
    root = _project(tmp_path, {"other.txt": "x\n"})
    out = _play(monkeypatch, root, "Make a script and then redo it.",
                [("file_write", {"path": "new.py", "content": BIG}),
                 _read(root, "new.py", limit=2000),
                 ("file_write", {"path": "new.py", "content": REWRITE})])
    assert out["text"]["new.py"] == REWRITE


def test_a_line_too_long_to_show_whole_counts_as_not_shown(tmp_path, monkeypatch):
    text = "head\n" + "x" * 20000 + "\ntail\n"
    root = _project(tmp_path, {"min.js": text})
    out = _play(monkeypatch, root, "Rework min.js.",
                [_read(root, "min.js", limit=10), ("file_write", {"path": "min.js", "content": REWRITE})])
    assert _refused(out["outputs"][1]) and out["text"]["min.js"] == text


# ── the record itself ────────────────────────────────────────────────────────────────────────────────────────────
def test_the_missing_ranges_are_the_gaps_in_what_was_shown():
    record = overwrite_scope.Seen("d", 100, [(1, 40), (61, 100)])
    assert overwrite_scope.missing(record) == [(41, 60)]
    assert overwrite_scope.missing(overwrite_scope.Seen("d", 3, [(1, 3)])) == []
    assert overwrite_scope.missing(overwrite_scope.Seen("d", 3)) == [(1, 3)]


def _run_with_callable(monkeypatch, root, steps):
    """Like _play, with a step that is a plain function run on the harness side between model calls."""
    calls = [s for s in steps if not callable(s)]
    hooks = {i: s for i, s in enumerate(steps) if callable(s)}
    original = coding.file_read
    counter = {"n": 0}

    def hooked(args):
        result = original(args)
        counter["n"] += 1
        for position, hook in list(hooks.items()):
            if position == counter["n"]:  # runs right after the nth file_read
                hook()
                hooks.pop(position)
        return result

    monkeypatch.setattr(coding, "file_read", hooked)
    return _play(monkeypatch, root, "Rework cfg.txt.", calls)


# ── review round: the user's own words, the approval card, other spellings, other ways to replace a file ─────────────


def _partial_then(root: Path, call: tuple[str, dict], name: str = "big.txt") -> list:
    return [_read(root, name, limit=2000), call]


def test_a_request_to_overwrite_the_file_is_not_refused_after_looking_at_it(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    out = _play(monkeypatch, root, "Overwrite big.txt with a fresh two-line file. I don't need what is in it now.",
                _partial_then(root, ("file_write", {"path": "big.txt", "content": REWRITE})))
    assert out["text"]["big.txt"] == REWRITE


def test_a_card_the_user_answers_decides_instead_of_a_hard_refusal(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    steps = _partial_then(root, ("file_write", {"path": "big.txt", "content": REWRITE}))
    denied = _play(monkeypatch, root, "Rework big.txt.", steps, mode="always", reply="deny")
    ours = [c for c in denied["cards"] if "never seen" in json.dumps(c)]
    assert denied["text"]["big.txt"] == BIG and len(ours) == 1, (denied["outputs"], len(ours))
    assert "260 lines of big.txt never seen" in json.dumps(ours[0])
    allowed = _play(monkeypatch, root, "Rework big.txt.", steps, mode="smart", reply="allow")
    assert allowed["text"]["big.txt"] == REWRITE and any("never seen" in json.dumps(c) for c in allowed["cards"])


@pytest.mark.parametrize("mode,interactive", [("autonomous", True), ("always", False), ("never", True)])
def test_with_nobody_to_ask_the_refusal_stays_hard(tmp_path, monkeypatch, mode, interactive):
    root = _project(tmp_path, {"big.txt": BIG})
    out = _play(monkeypatch, root, "Rework big.txt.", _partial_then(root, ("file_write", {"path": "big.txt", "content": REWRITE})),
                mode=mode, interactive=interactive)
    assert out["text"]["big.txt"] == BIG and any(_refused(o) for o in out["outputs"]), out["outputs"]


def test_a_symlink_to_the_file_shares_its_record(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    (root / "alias.txt").symlink_to("big.txt")
    out = _play(monkeypatch, root, "Rework alias.txt.",
                _partial_then(root, ("file_write", {"path": "alias.txt", "content": REWRITE})))
    assert out["text"]["big.txt"] == BIG and _refused(out["outputs"][1])


def test_a_symlinked_project_folder_shares_its_record(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    out = _play(monkeypatch, root, "Rework big.txt.",
                [("file_read", {"path": str(link / "big.txt"), "limit": 2000}),
                 ("file_write", {"path": "big.txt", "content": REWRITE})])
    assert out["text"]["big.txt"] == BIG and _refused(out["outputs"][1])


def test_a_hard_link_shares_its_record(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    os.link(root / "big.txt", root / "twin.txt")
    out = _play(monkeypatch, root, "Rework twin.txt.",
                _partial_then(root, ("file_write", {"path": "twin.txt", "content": REWRITE})))
    assert out["text"]["big.txt"] == BIG and _refused(out["outputs"][1])


@pytest.mark.parametrize("command", [
    "cat > big.txt <<'EOF'\nnew\nEOF", "printf 'new\\n' > big.txt", "printf 'new\\n' | tee big.txt", "mv fresh.txt big.txt",
    "cp fresh.txt big.txt",
])
def test_a_command_that_replaces_the_file_is_checked_too(tmp_path, monkeypatch, command):
    root = _project(tmp_path, {"big.txt": BIG, "fresh.txt": "new\n"})
    out = _play(monkeypatch, root, "Rework big.txt.", _partial_then(root, ("terminal_run", {"command": command, "where": "sandbox"})))
    assert out["text"]["big.txt"] == BIG and _refused(out["outputs"][1])
    assert "terminal" not in out["outputs"][1].replace("this command", "")


def test_a_file_move_onto_the_file_is_checked_too(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG, "fresh.txt": "new\n"})
    out = _play(monkeypatch, root, "Rework big.txt.", _partial_then(root, ("file_move", {"src": "fresh.txt", "dst": "big.txt"})))
    assert out["text"]["big.txt"] == BIG and _refused(out["outputs"][1])


def test_appending_with_a_command_is_not_a_replacement(tmp_path, monkeypatch):
    root = _project(tmp_path, {"big.txt": BIG})
    out = _play(monkeypatch, root, "Add a line to big.txt.",
                _partial_then(root, ("terminal_run", {"command": "echo more >> big.txt", "where": "sandbox"})))
    assert out["text"]["big.txt"].endswith("more\n")


def test_one_missing_line_is_called_a_line(tmp_path, monkeypatch):
    root = _project(tmp_path, {"cfg.txt": "a\nb\nc\n"})
    out = _play(monkeypatch, root, "Rework cfg.txt.",
                [_read(root, "cfg.txt", limit=1), _read(root, "cfg.txt", offset=3, limit=1),
                 ("file_write", {"path": "cfg.txt", "content": REWRITE})])
    assert "Line 2 of 3 was not shown" in out["outputs"][2]


def test_a_line_too_long_for_any_read_is_said_plainly_not_looped_on(tmp_path, monkeypatch):
    text = "head\n" + "x" * 20000 + "\ntail\n"
    root = _project(tmp_path, {"min.js": text})
    out = _play(monkeypatch, root, "Rework min.js.",
                [_read(root, "min.js", limit=10), ("file_write", {"path": "min.js", "content": REWRITE})])
    assert "too long for any read to show whole" in out["outputs"][1] and "Read the missing lines" not in out["outputs"][1]
    card = _play(monkeypatch, root, "Rework min.js.",
                 [_read(root, "min.js", limit=10), ("file_write", {"path": "min.js", "content": REWRITE})],
                 mode="smart", reply="allow")
    assert card["text"]["min.js"] == REWRITE  # the owner can still say yes


def test_a_file_that_changed_while_it_was_read_keeps_the_same_line_count_check(tmp_path, monkeypatch):
    small = "".join(f"line {n}\n" for n in range(1, 31))
    root = _project(tmp_path, {"cfg.txt": small})

    def change():
        (root / "cfg.txt").write_text(small.replace("line 7", "LINE 7"))

    out = _run_with_callable(monkeypatch, root, [_read(root, "cfg.txt"), change, ("file_write", {"path": "cfg.txt", "content": REWRITE})])
    assert "LINE 7" in out["text"]["cfg.txt"] and any(_refused(o) for o in out["outputs"])
