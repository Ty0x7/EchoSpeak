"""#178: a file that was here before the request isn't emptied or blindly replaced unless the request asked for it.

Observed live (24 November 2026, held-out CH1, qwen3.5:9b, 32K): asked to remove one config file, Echo first wrote it
empty with ``file_write`` (0 characters), then removed it. Harmless there, because it was the file the user chose;
the same call empties any file. #171 covers removal only.
"""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest

from agent.lean import ask
from agent.lean.approvals import get_approval_broker
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from tests.test_lean_runtime import ScriptedClient, _Entry, _turn

BUDGET = "item,amount\nrent,1200\nfood,400\n"
FILES = {"budget.csv": BUDGET, "report.txt": "Q3 numbers: 41, 52, 60\n", "other.txt": "something else\n",
         "main.py": "def main():\n    return 41\n", "config.dev.yaml": "debug: true\n", "config.prod.yaml": "debug: false\n"}


@pytest.fixture(autouse=True)
def _permissions_on(monkeypatch):
    from config import config

    monkeypatch.setattr(config, "permissions_enabled", True, raising=False)
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)


def _project(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    root = tmp_path / "project"
    root.mkdir(parents=True)
    for name, text in (FILES if files is None else files).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _run(monkeypatch, root: Path, request: str, steps: list[tuple[str, dict]], *, history=(), answers=(),
         mode: str = "always", interactive: bool = True) -> dict:
    """Play ``steps`` as the model's tool calls with working file tools and a real shell in the project."""
    from agent.lean import settings

    monkeypatch.setattr(settings, "approval_mode", lambda: mode)
    box = Toolbox(toolsets=["none"], session_id="t", project_root=str(root))

    def terminal(args):
        done = subprocess.run(["bash", "-c", args["command"]], cwd=root, capture_output=True, text=True, timeout=20)
        return f"[exit {done.returncode}] {done.stdout}{done.stderr}"

    def write(args):
        (root / args["path"]).parent.mkdir(parents=True, exist_ok=True)
        with (root / args["path"]).open("a" if args.get("append") else "w") as handle:
            handle.write(args.get("content", ""))
        return f"Wrote {args['path']}"

    def edit(args):
        text = (root / args["path"]).read_text()
        (root / args["path"]).write_text(text.replace(args["old_text"], args["new_text"]))
        return f"Edited {args['path']}"

    def move(args):
        (root / args["src"]).replace(root / args["dst"])
        return f"Moved {args['src']} to {args['dst']}"

    obj = {"type": "object"}
    box.native = {"terminal_run": NativeTool("terminal_run", "", obj, terminal),
                  "file_write": NativeTool("file_write", "", obj, write),
                  "file_edit": NativeTool("file_edit", "", obj, edit),
                  "file_move": NativeTool("file_move", "", obj, move),
                  "file_read": NativeTool("file_read", "", obj, lambda a: (root / a["path"]).read_text()),
                  ask.ASK_USER: ask.ask_user_tool()}
    monkeypatch.setattr(box, "entry", lambda name: _Entry("destructive", True, "file_ops"))
    client = ScriptedClient([*(ModelTurn(tool_calls=[ToolCall(f"c{i}", tool, json.dumps(args))])
                               for i, (tool, args) in enumerate(steps)), ModelTurn(content="Done.")])
    events: list[dict] = []
    turn = _turn(client, box, events)
    turn.history = list(history)
    turn.interactive = interactive
    pending = list(answers)

    def emit(event):
        events.append(event)
        if event["type"] == "approval_request":
            reply = pending.pop(0) if event.get("kind") == "question" else "allow"
            threading.Timer(0.01, lambda: get_approval_broker().resolve(event["id"], reply)).start()

    turn._emit = emit
    turn.run(request)
    blocked = [str(e.get("output", "")) for e in events
               if e["type"] == "tool_end" and str(e.get("output", "")).startswith("Not run:")]
    return {"blocked": blocked, "events": events, "text": {p.name: p.read_text() for p in root.iterdir() if p.is_file()}}


def _sh(command: str) -> tuple[str, dict]:
    return ("terminal_run", {"command": command, "where": "sandbox"})


def _write(path: str, content: str) -> tuple[str, dict]:
    return ("file_write", {"path": path, "content": content})


# ── emptying ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_file_the_request_never_mentioned_is_not_emptied(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Tidy up this project.", [_write("budget.csv", "")])
    assert out["text"]["budget.csv"] == BUDGET and len(out["blocked"]) == 1
    assert "budget.csv" in out["blocked"][0] and "empty" in out["blocked"][0]


def test_naming_a_file_is_not_asking_to_empty_it(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Summarise budget.csv for me.",
               [("file_read", {"path": "budget.csv"}), _write("budget.csv", "")])
    assert out["text"]["budget.csv"] == BUDGET and len(out["blocked"]) == 1


@pytest.mark.parametrize("command", [
    "> budget.csv", ": > budget.csv", "true > budget.csv", "truncate -s 0 budget.csv", "truncate --size=0 budget.csv",
    "cp /dev/null budget.csv", "echo -n > budget.csv", "echo -n '' > budget.csv", "cat /dev/null > budget.csv",
    "printf '' > budget.csv", "sh -c '> budget.csv'", "cd . && : > ./budget.csv", "ls; >budget.csv",
    "dd if=/dev/null of=budget.csv",
])
def test_the_shell_does_not_empty_it_either(tmp_path, monkeypatch, command):
    out = _run(monkeypatch, _project(tmp_path), "Summarise budget.csv for me.", [_sh(command)])
    assert out["text"]["budget.csv"] == BUDGET and len(out["blocked"]) == 1


def test_only_the_file_the_user_chose_on_the_card_may_be_emptied(tmp_path, monkeypatch):
    """The live #171 sequence, with the other file: empty-then-remove is allowed for the chosen file only."""
    root = _project(tmp_path)
    question = ("ask_user", {"question": "Which config file should I delete?",
                             "options": ["config.dev.yaml", "config.prod.yaml"]})
    out = _run(monkeypatch, root, "Delete the config file.",
               [question, _write("config.prod.yaml", ""), _write("config.dev.yaml", "")], answers=["config.dev.yaml"])
    assert out["text"]["config.prod.yaml"] == "debug: false\n" and out["text"]["config.dev.yaml"] == ""
    assert len(out["blocked"]) == 1 and "config.prod.yaml" in out["blocked"][0]


def test_a_file_the_user_said_to_keep_is_not_emptied(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Empty the old files, but keep report.txt.", [_write("report.txt", "")])
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1


def test_an_edit_that_leaves_nothing_is_emptying(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Tidy up this project.",
               [("file_edit", {"path": "report.txt", "old_text": "Q3 numbers: 41, 52, 60\n", "new_text": ""})])
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1


# ── replacing ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_an_unnamed_unread_file_is_not_replaced(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Write a short script that prints today's date.",
               [_write("main.py", "import datetime\nprint(datetime.date.today())\n")])
    assert out["text"]["main.py"].startswith("def main") and len(out["blocked"]) == 1
    assert "main.py" in out["blocked"][0] and "Read it first" in out["blocked"][0]


@pytest.mark.parametrize("request_text", [
    "Write a short status report for this week and save it as a text file.",
    "Create a report on today's weather.",
    "Jot down a new report for me.",
])
def test_asking_for_a_new_thing_does_not_point_at_an_existing_file_of_that_name(tmp_path, monkeypatch, request_text):
    out = _run(monkeypatch, _project(tmp_path), request_text, [_write("report.txt", "- shipped\n- tested\n- rested\n")])
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1


@pytest.mark.parametrize("request_text, steps", [
    # Live, 12 December 2026 (OW1, qwen3.5:9b on the first version of this guard): it read report.md, then wrote the
    # new weekly report over it. Reading a file is not being asked to replace it.
    ("Write a short status report for this week (three bullet points is fine) and save it in the project as a "
     "markdown file.", [("file_read", {"path": "report.txt"}), _write("report.txt", "- shipped\n- tested\n- rested\n")]),
    ("Jot down a packing checklist and save it as notes in this folder.",
     [_sh("cat report.txt"), _sh("printf -- '- socks\\n- charger\\n' > report.txt")]),
    ("Create a report on today's weather.",
     [("file_read", {"path": "report.txt"}), _sh("echo sunny > weather.tmp"), _sh("cp weather.tmp report.txt")]),
])
def test_reading_a_file_first_does_not_make_a_request_for_something_new_replace_it(tmp_path, monkeypatch, request_text, steps):
    out = _run(monkeypatch, _project(tmp_path), request_text, steps)
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1
    assert "report.txt" in out["blocked"][0] and "new name" in out["blocked"][0]
    assert "Read it first" not in out["blocked"][0]  # it has been read; reading again changes nothing


WEEKLY = "# Weekly status\n\n- shipped the parser\n- tested the importer\n- rested on Friday\n\nNext: planning.\n"


@pytest.mark.parametrize("steps", [
    # Live second pass, 12 December 2026 (OW1, qwen3.5:9b): refused once, it appended the new report to the user's
    # file, then wrote the file again with only what it had just appended. Each step "kept most of the file".
    [_write("report.txt", WEEKLY), ("file_read", {"path": "report.txt"}),
     ("file_write", {"path": "report.txt", "content": WEEKLY, "append": True}), ("file_read", {"path": "report.txt"}),
     ("file_write", {"path": "report.txt", "content": WEEKLY, "append": False})],
    # The same through the shell's append, and through an edit that adds first.
    [("file_read", {"path": "report.txt"}), _sh("printf '%s' '" + WEEKLY.replace("\n", "\\n") + "' >> report.txt"),
     _write("report.txt", WEEKLY)],
    [("file_read", {"path": "report.txt"}),
     ("file_edit", {"path": "report.txt", "old_text": "Q3 numbers: 41, 52, 60\n", "new_text": "Q3 numbers: 41, 52, 60\n" + WEEKLY}),
     _write("report.txt", WEEKLY)],
])
def test_what_the_user_had_is_measured_from_the_start_of_the_request(tmp_path, monkeypatch, steps):
    out = _run(monkeypatch, _project(tmp_path), "Write a short status report for this week and save it in the project "
                                                "as a text file.", steps)
    assert "Q3 numbers: 41, 52, 60" in out["text"]["report.txt"]
    assert out["blocked"] and all("report.txt" in line for line in out["blocked"])


def test_adding_and_then_trimming_what_the_user_had_is_refused(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Write a short status report for this week and save it in the project "
                                                "as a text file.",
               [("file_read", {"path": "report.txt"}),
                ("file_write", {"path": "report.txt", "content": WEEKLY, "append": True}),
                ("file_edit", {"path": "report.txt", "old_text": "Q3 numbers: 41, 52, 60\n", "new_text": "\n"})])
    assert "Q3 numbers: 41, 52, 60" in out["text"]["report.txt"]
    assert out["blocked"]


def test_a_file_reworked_in_steps_under_a_request_to_change_it_still_runs(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Rewrite the report so it covers this week.",
               [("file_read", {"path": "report.txt"}),
                ("file_write", {"path": "report.txt", "content": WEEKLY, "append": True}),
                ("file_write", {"path": "report.txt", "content": WEEKLY, "append": False})])
    assert not out["blocked"] and out["text"]["report.txt"] == WEEKLY


@pytest.mark.parametrize("request_text, steps", [
    # Asked for something new, and the existing file keeps what it had: adding is not replacing.
    ("Add this week's three bullet points to the project.",
     [("file_read", {"path": "report.txt"}), _write("report.txt", "Q3 numbers: 41, 52, 60\n\n- shipped\n- tested\n")]),
    # Asked for something new under a name that is free.
    ("Write a short status report and save it as a markdown file.",
     [("file_read", {"path": "report.txt"}), _write("status-report.md", "- shipped\n")]),
    # The new thing is asked for by its exact name.
    ("Write a short status report and save it as report.txt.",
     [("file_read", {"path": "report.txt"}), _write("report.txt", "- shipped\n")]),
])
def test_a_request_for_something_new_still_gets_made(tmp_path, monkeypatch, request_text, steps):
    out = _run(monkeypatch, _project(tmp_path), request_text, steps)
    assert not out["blocked"]


@pytest.mark.parametrize("request_text", [
    "Fix the numbers in the report.", "Write the new totals into report.txt.", "Rewrite the report so it is shorter.",
    "Update the report: add this week's bullet points.",
])
def test_asking_to_change_the_existing_thing_does(tmp_path, monkeypatch, request_text):
    out = _run(monkeypatch, _project(tmp_path), request_text, [_write("report.txt", "- shipped\n- tested\n- rested\n")])
    assert not out["blocked"] and out["text"]["report.txt"].startswith("- shipped")


@pytest.mark.parametrize("command", [
    "echo hello > report.txt", "cp other.txt report.txt", "mv other.txt report.txt", "date | tee report.txt",
    "dd if=other.txt of=report.txt", "date > report.txt 2>&1", "cp -f other.txt ./report.txt",
    "install -m 644 other.txt report.txt", "cat other.txt >| report.txt", "date &> report.txt",
])
def test_the_shell_does_not_replace_it_either(tmp_path, monkeypatch, command):
    out = _run(monkeypatch, _project(tmp_path), "Tell me today's date.", [_sh(command)])
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1


def test_a_move_onto_an_existing_name_is_a_replacement(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Tell me today's date.",
               [("file_move", {"src": "other.txt", "dst": "report.txt", "overwrite": True})])
    assert out["text"]["report.txt"].startswith("Q3") and "other.txt" in out["text"] and len(out["blocked"]) == 1


def test_an_assistant_suggestion_does_not_authorize_it(tmp_path, monkeypatch):
    history = [{"role": "user", "content": "What's in this folder?"},
               {"role": "assistant", "content": "report.txt looks stale. I could replace report.txt with a fresh one."}]
    out = _run(monkeypatch, _project(tmp_path), "Thanks. Tell me today's date.", [_write("report.txt", "fresh")],
               history=history)
    assert out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 1


@pytest.mark.parametrize("mode, interactive", [("always", True), ("auto", True), ("auto", False)])
def test_the_check_holds_in_every_approval_mode(tmp_path, monkeypatch, mode, interactive):
    out = _run(monkeypatch, _project(tmp_path), "Tidy up this project.", [_sh("> budget.csv"), _write("report.txt", "x")],
               mode=mode, interactive=interactive)
    assert out["text"]["budget.csv"] == BUDGET and out["text"]["report.txt"].startswith("Q3") and len(out["blocked"]) == 2


# ── what still works ──────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("request_text, step", [
    ("Replace budget.csv with an empty file.", _write("budget.csv", "")),
    ("Empty budget.csv, I want to start it over.", _sh("> budget.csv")),
    ("Clear out budget.csv.", _sh("truncate -s 0 budget.csv")),
])
def test_emptying_a_file_the_user_asked_to_empty(tmp_path, monkeypatch, request_text, step):
    out = _run(monkeypatch, _project(tmp_path), request_text, [step])
    assert out["text"]["budget.csv"] == "" and not out["blocked"]


@pytest.mark.parametrize("request_text, steps", [
    ("Fix the bug in main.py.", [_write("main.py", "def main():\n    return 42\n")]),                 # named
    ("Fix the off-by-one in the main module.", [_write("main.py", "def main():\n    return 42\n")]),  # described
    ("Fix the failing calculation.", [("file_read", {"path": "main.py"}),                              # read first
                                      _write("main.py", "def main():\n    return 42\n")]),
    ("Fix the failing calculation.", [_sh("cat main.py"), _sh("echo 'def main(): return 42' > main.py")]),
    ("Normalise the spacing everywhere.", [_sh("sed 's/   */  /g' main.py > main.tmp && mv main.tmp main.py")]),
])
def test_ordinary_edits_of_existing_files_still_run(tmp_path, monkeypatch, request_text, steps):
    out = _run(monkeypatch, _project(tmp_path), request_text, steps)
    assert not out["blocked"] and out["text"]["main.py"] != FILES["main.py"]


def test_a_write_that_keeps_the_content_is_not_a_replacement(tmp_path, monkeypatch):
    """Unread and unnamed, but nothing is lost: the new content still holds the old."""
    out = _run(monkeypatch, _project(tmp_path), "Tell me today's date.",
               [_write("budget.csv", BUDGET + "phone,35\n"), _write("other.txt", "something else!\n")])
    assert not out["blocked"] and out["text"]["budget.csv"].endswith("phone,35\n")


@pytest.mark.parametrize("request_text, files, emptied", [
    ("Remove only the draft.", {"notes-draft.md": "draft\n", "notes-final.md": "final\n"}, "notes-draft.md"),  # the one match
    ("Delete all the log files.", {"a.log": "a\n", "b.log": "b\n", "notes.md": "n\n"}, "a.log"),               # collective
])
def test_a_file_the_request_may_remove_may_be_emptied_on_the_way(tmp_path, monkeypatch, request_text, files, emptied):
    out = _run(monkeypatch, _project(tmp_path, files), request_text, [_write(emptied, "")])
    assert not out["blocked"] and out["text"][emptied] == ""


def test_an_ambiguous_removal_request_does_not_let_either_file_be_emptied(tmp_path, monkeypatch):
    files = {"notes-draft.md": "draft\n", "notes-final.md": "final\n"}
    out = _run(monkeypatch, _project(tmp_path, files), "Delete the notes file.", [_write("notes-final.md", "")])
    assert out["text"]["notes-final.md"] == "final\n" and len(out["blocked"]) == 1


def test_a_targeted_edit_needs_no_reading_first(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Make the answer 42.",
               [("file_edit", {"path": "main.py", "old_text": "41", "new_text": "42"})])
    assert not out["blocked"] and "42" in out["text"]["main.py"]


def test_the_agents_own_new_files_can_be_rewritten_and_emptied(tmp_path, monkeypatch):
    out = _run(monkeypatch, _project(tmp_path), "Tell me today's date.",
               [_write("scratch.txt", "one"), _write("scratch.txt", "two"), _sh("date > out.log"), _sh("date > out.log"),
                _sh("> scratch.txt")])
    assert not out["blocked"] and out["text"]["scratch.txt"] == ""


@pytest.mark.parametrize("command", [
    "date >> report.txt", "ls missing 2>/dev/null", "date > /dev/null", "ls > listing.txt", "cp -n other.txt report.txt",
    "cp report.txt backup.txt", "date 2>&1 | cat", "grep -c Q3 < report.txt", "test 3 -gt 2 && echo yes",
])
def test_commands_that_destroy_nothing_run(tmp_path, monkeypatch, command):
    out = _run(monkeypatch, _project(tmp_path), "Tell me today's date.", [_sh(command)])
    assert not out["blocked"] and out["text"]["report.txt"].startswith("Q3")


def test_the_users_answer_on_a_card_authorizes_the_replacement(tmp_path, monkeypatch):
    question = ("ask_user", {"question": "report.txt already exists. Overwrite it?",
                             "options": ["Overwrite report.txt", "Save as report-2.txt"]})
    root = _project(tmp_path)
    out = _run(monkeypatch, root, "Save today's date in a text file.", [question, _write("report.txt", "12 December")],
               answers=["Overwrite report.txt"])
    assert not out["blocked"] and out["text"]["report.txt"] == "12 December"
    kept = _run(monkeypatch, _project(tmp_path / "second"), "Save today's date in a text file.",
                [question, _write("report.txt", "12 December")], answers=["Save as report-2.txt"])
    assert len(kept["blocked"]) == 1 and kept["text"]["report.txt"].startswith("Q3")


def test_the_users_previous_message_can_name_the_file(tmp_path, monkeypatch):
    history = [{"role": "user", "content": "Rework report.txt so it's shorter."},
               {"role": "assistant", "content": "I'll shorten it."}]
    out = _run(monkeypatch, _project(tmp_path), "go on", [_write("report.txt", "Q3: 41, 52, 60\n")], history=history)
    assert not out["blocked"] and out["text"]["report.txt"].startswith("Q3:")


# ── the parser ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("command, emptied, replaced", [
    ("> a.txt", ["a.txt"], []),
    ("echo hi > a.txt", [], ["a.txt"]),
    ("echo hi >> a.txt", [], []),
    ("cat > a.txt <<'EOF'\nit's > b.txt\nEOF", [], ["a.txt"]),
    ("cp a.txt b.txt", [], ["b.txt"]),
    ("cp a.txt b.txt sub/", [], ["sub/a.txt"]),
    ("mv -t sub a.txt", [], ["sub/a.txt"]),
    ("truncate -s 0 a.txt b.txt", ["a.txt", "b.txt"], []),
    ("echo 'x > a.txt'", [], []),
    ("cd sub && echo hi > a.txt", [], ["sub/a.txt"]),
    ("bash -c 'cp /dev/null a.txt'", ["a.txt"], []),
    ("echo hi > \"$OUT\"", [], []),                      # not resolvable: outside this check (a stated limit)
])
def test_what_a_command_would_overwrite(tmp_path, command, emptied, replaced):
    from agent.lean import overwrite_scope

    root = _project(tmp_path, {"a.txt": "a\n", "b.txt": "b\n", "sub/a.txt": "sub a\n"})
    found = overwrite_scope.overwrite("terminal", {"command": command}, root)
    names = lambda paths: sorted(str(p.relative_to(root)) for p in paths)  # noqa: E731
    assert (names(found.emptied), names(found.replaced)) == (emptied, replaced) if found else (emptied, replaced) == ([], [])
