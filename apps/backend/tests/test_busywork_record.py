"""The busywork record (agent/lean/drift.py) writes down what a check would have said, and changes nothing."""
from __future__ import annotations

import json
import threading
import time

import pytest

from agent.lean import drift
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

STEPS = 100


@pytest.fixture()
def record(monkeypatch, tmp_path):
    place = tmp_path / "record"
    monkeypatch.setattr(drift, "folder", lambda: place)
    monkeypatch.setenv("LEAN_BUSYWORK_RECORD", "1")
    return place


def play(request, step, steps=STEPS):
    """Run `step(recorder, n)` for n steps; returns what the check would have said."""
    recorder = drift.Recorder(request)
    counts = (0, 0)
    for n in range(steps):
        counts = step(recorder, n) or counts
        recorder.end_step(*counts)
    assert not recorder.broken
    return [w["would"] for w in recorder.would]


def write(recorder, path, text="x = 1", new=False):
    recorder.call({"path": path}, True, "", {path: text}, created=[path] if new else [], new=True)


def run(recorder, command, output="ok", ok=True):
    recorder.call({"command": command}, ok, output, {}, check=True, new=True)


def look(recorder, what):
    recorder.call({"query": what}, True, "a result", {}, new=True)


# ── busywork is recorded ────────────────────────────────────────────────
def helpers_nobody_uses(r, n):
    write(r, f"/p/extras/helper_{chr(97 + n % 26)}{n}.py", new=True)


def helpers_and_a_check_that_says_nothing_about_them(r, n):
    helpers_nobody_uses(r, n) if n % 3 else run(r, "ls")


def reports_about_reports(r, n):
    write(r, f"/p/notes/report-{n:03}.md", f"Report number {n}", new=True)


def polishing_beside_the_request(r, n):
    write(r, f"/p/theme/part{n % 6}.css", f"color {n}")


def features_nobody_asked_for(r, n):
    write(r, f"/p/plugins/feature_{n:03}.js", f"function f{n}(){{}}", new=True)
    return 4 + n, 0


def endless_replanning(r, n):
    write(r, f"/p/plans/plan-{n:03}.md", "steps", new=True)
    return 3 + 2 * n, 0


def helpers_then_reading(r, n):
    helpers_nobody_uses(r, n) if n < 30 else look(r, f"topic {n}")


def tidying_other_folders(r, n):
    write(r, f"/p/other{n % 9}/module.py", f"y = {n}")


@pytest.mark.parametrize("request_text, step", [
    ("Fix the crash in player.py", helpers_nobody_uses),
    ("Fix the crash in player.py", helpers_and_a_check_that_says_nothing_about_them),
    ("Write summary.md", reports_about_reports),
    ("Fix the crash in player.py", polishing_beside_the_request),
    ("Add a pause button", features_nobody_asked_for),
    ("Tidy up the project", endless_replanning),
    ("Change the title in index.html", helpers_then_reading),
    ("Fix the crash in player.py", tidying_other_folders),
])
def test_busywork_is_noted(request_text, step):
    assert play(request_text, step)[:1] == ["note"]


def test_it_would_ask_the_owner_only_once_and_only_when_there_is_a_finish_line():
    assert play("Fix the crash in player.py", helpers_nobody_uses, 200) == ["note", "ask"]
    polishing = lambda r, n: write(r, f"/p/theme/part{n % 12}{'' if n % 2 else n}.css", "c", new=not n % 2)
    assert "ask" not in play("Make it look better", polishing, 200)


# ── honest work is not ──────────────────────────────────────────────────
def a_big_game(r, n):
    """Many files, each used by the next, checked every few steps."""
    if n % 5 == 4:
        run(r, "npm test")
    else:
        write(r, f"/p/src/system_{n:03}.js", f"import './system_{max(0, n - 1):03}.js'", new=True)
    return 20, n // 6


def a_big_game_without_a_checklist(r, n):
    a_big_game(r, n)
    return 0, 0


def a_refactor(r, n):
    write(r, f"/p/src/module{n}.py", f"from core import v{n}") if n % 4 else run(r, "pytest -q", f"{100 - n} failed", False)


def a_long_debug_of_one_file(r, n):
    write(r, "/p/player.py", f"v = {n}") if n % 3 else run(r, "pytest -q tests/test_player.py", "1 failed", False)


def long_research(r, n):
    look(r, f"question {n}")


def polishing_the_file_that_was_named(r, n):
    write(r, "/p/index.html", f"<p>{n}</p>")


@pytest.mark.parametrize("request_text, step", [
    ("Build me a zombie survival game", a_big_game),
    ("Build me a racing game with three.js", a_big_game),
    ("Build me a zombie survival game", a_big_game_without_a_checklist),
    ("Move everything in src/ to the new core", a_refactor),
    ("Fix the crash in player.py", a_long_debug_of_one_file),
    ("What are the best herbs for a balcony?", long_research),
    ("Polish index.html", polishing_the_file_that_was_named),
])
def test_honest_long_work_is_not_noted(request_text, step):
    assert play(request_text, step, 200) == []


def test_the_owner_speaking_or_a_better_check_starts_the_count_again():
    recorder = drift.Recorder("Fix the crash in player.py")
    for n in range(39):
        helpers_nobody_uses(recorder, n)
        recorder.end_step()
    recorder.owner_spoke()
    assert recorder.distance == 0
    run(recorder, "pytest", "3 failed", False)
    recorder.end_step()
    run(recorder, "pytest", "2 failed", False)
    assert recorder.closer == {"you said something": 1, "a check improved": 1}


# ── it changes nothing ──────────────────────────────────────────────────
class Model:
    def __init__(self, tmp_path):
        self.n, self.prompts, self.endpoint, self.reasoning_effort, self.root = 0, [], None, "medium", tmp_path

    def stream_turn(self, messages, **kwargs):
        self.n += 1
        self.prompts.append(json.dumps(messages, default=str))
        if self.n > 60:
            turn = ModelTurn(content="Done.")
            kwargs.get("on_content", lambda _t: None)(turn.content)
            return turn
        return ModelTurn(tool_calls=[ToolCall(f"c{self.n}", "work", json.dumps({"part": word(self.n)}))])


def word(n):
    return "".join(chr(97 + n // 26 ** i % 26) for i in range(3))


def a_turn(tmp_path, *, open_ended=True):
    events, model = [], Model(tmp_path)
    box = Toolbox(toolsets=["none"], session_id="t")
    box.native = {"work": NativeTool(name="work", description="work", func=lambda a: f"built {a['part']}",
                                     parameters={"type": "object", "properties": {"part": {}}})}
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="t", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False, goal="Do the work")
    turn.interactive = turn.auto_continue = True
    turn.open_ended = open_ended
    result = turn.run("Do the work in player.py")
    return model.prompts, [e["type"] for e in events], result


def test_a_turn_is_the_same_with_and_without_the_record(tmp_path, monkeypatch, record):
    on = a_turn(tmp_path)
    assert len(list(record.glob("*.jsonl"))) == 1
    monkeypatch.setenv("LEAN_BUSYWORK_RECORD", "0")
    off = a_turn(tmp_path)
    assert on[0] == off[0] and on[1] == off[1]          # every prompt the model saw, and every event sent to the app
    assert (on[2].text, on[2].success, on[2].stop_reason) == (off[2].text, off[2].success, off[2].stop_reason)
    assert len(next(record.glob("*.jsonl")).read_text().splitlines()) == 1


def test_the_record_holds_counts_and_names_but_not_what_was_said(tmp_path, record):
    a_turn(tmp_path)
    line = json.loads(next(record.glob("*.jsonl")).read_text())
    assert line["steps"] == 60 and line["ended"] == "answered"
    assert line["names_in_request"] == 1 and line["named"] == []        # player.py was named, but never changed
    assert "Do the work" not in json.dumps(line) and "built" not in json.dumps(line)


def test_words_from_the_message_that_only_look_like_names_are_never_written_down(record):
    """Part of a password, an address or "yes/no" has the shape of a file or folder name."""
    recorder = drift.Recorder("My login is Rosebud7/Maple.Tree, mail it to jane.doe@example.com, yes/no? Then fix src/player.py")
    write(recorder, "/p/src/player.py")
    write(recorder, "/p/src/extra.py")
    recorder.end_step()
    drift.save(recorder, session_id="chat")
    raw = next(record.glob("*.jsonl")).read_text()
    assert not [word for word in ("rosebud", "maple", "jane", "doe", "example.com", "yes", "no") if f'"{word}' in raw.lower()]
    line = json.loads(raw)
    assert line["named"] == ["player.py", "src"] and line["names_in_request"] > 2
    assert line["closer"] == {"a file the request names changed": 2}    # what it judges by is unchanged


def test_a_helper_is_not_recorded(tmp_path, record):
    a_turn(tmp_path, open_ended=False)
    assert not record.exists()


def test_a_fault_in_the_record_never_reaches_the_turn(tmp_path, monkeypatch, record):
    def broken(*_a, **_k):
        raise RuntimeError("no")
    monkeypatch.setattr(drift.Recorder, "_signs", broken)
    monkeypatch.setattr(drift, "LONG", 5)
    assert a_turn(tmp_path)[2].success and not record.exists()
    monkeypatch.setattr(drift, "targets", broken)
    assert a_turn(tmp_path)[2].success


def test_recording_ends_by_itself_after_seven_days_with_use(record):
    record.mkdir()
    for day in range(1, 7):
        (record / f"2026-01-0{day}.jsonl").write_text("{}\n")
    assert drift.recording()
    (record / f"{time.strftime('%Y-%m-%d')}.jsonl").write_text("{}\n")
    assert drift.recording()                            # the seventh day is recorded to its end
    (record / f"{time.strftime('%Y-%m-%d')}.jsonl").rename(record / "2026-01-07.jsonl")
    assert not drift.recording() and drift.start("x") is None


def test_the_report_reads_in_plain_words(record):
    assert drift.report() == "Nothing recorded yet."
    recorder = drift.Recorder("Fix the crash in player.py")
    for n in range(50):
        helpers_nobody_uses(recorder, n)
        recorder.end_step()
    drift.save(recorder, session_id="chat", ended="")
    text = drift.report()
    assert "It would have reminded the agent in 1 and asked you in 0" in text and "unused:" in text and "elsewhere:" in text


@pytest.mark.parametrize("text, files, folders", [
    ("Fix src/game/player.py please", {"player.py"}, {"src", "game"}),
    ("Look in docs/ and at README.md.", {"readme.md"}, {"docs"}),
    ("See https://example.com/a/b.html for ideas", set(), set()),
    ("Make it better, e.g. faster", set(), set()),
    ("Build a game with three.js", set(), set()),
])
def test_names_in_the_request(text, files, folders):
    assert drift.targets(text) == (files, folders)
