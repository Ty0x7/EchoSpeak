"""A step whose calls were all skipped is a step without progress (stuck.py, cloud_spend.py).

Before, a turn that repeated the identical call, sent arguments nobody can read, or only updated its checklist was never
judged, so it never stopped. The other side matters as much: waiting for a running process is not going in circles.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from agent.lean import ask, stuck, terminal
from agent.lean.cloud_spend import CloudMeter
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.task_list import TaskList
from tests.test_stuck_not_budget import CLOUD, Model, call, tool, turn_for, word

@pytest.fixture(autouse=True)
def terminal_allowed(monkeypatch):
    from config import config
    for name in ("enable_system_actions", "allow_terminal_commands"):
        monkeypatch.setattr(config, name, True)


CAP = 90            # far past every stop: a turn that gets here would never have stopped


def play(script, tools, usage=None, endpoint=None, **attrs):
    box = {}

    def capped(n):
        if n >= CAP:
            box["turn"].cancel.set()
        return script(n)

    model = Model(capped, usage=usage, endpoint=endpoint)
    turn, events = turn_for(model, tools, **attrs)
    box["turn"] = turn
    return turn.run("Do the work"), model, turn, events


def verdicts(events):
    return [e["verdict"] for e in events if e["type"] == "progress_check"]


# ── stuck: it stops, and names the call ─────────────────────────────────
def test_the_identical_call_every_step_is_noted_then_stopped_and_named():
    result, model, _, events = play(lambda n: call(n, "file_read", path="src/main.js"), [tool("file_read", lambda a: "same text", path="")])
    assert result.stop_reason == "stuck" and model.n < 35 and verdicts(events) == ["note", "note", "stuck"]
    assert "the same call again and again (Reading src/main.js)" in result.text


def test_arguments_nobody_can_read_every_step_are_stopped_and_named():
    broken = lambda n: ModelTurn(tool_calls=[ToolCall(f"c{n}", "work", '{"part": "' + word(n))])
    result, model, _, _ = play(broken, [tool("work", lambda a: "built", part="")])
    assert result.stop_reason == "stuck" and model.n < 35
    assert "calls to work whose arguments could not be read" in result.text


def test_only_updating_the_checklist_is_stopped_and_named():
    script = lambda n: call(n, "task_list", tasks=[f"Do part {word(n)}", "Then the rest"])
    checklist = TaskList()
    result, model, _, _ = play(script, [checklist.tool()], task_list=checklist)
    assert result.stop_reason == "stuck" and model.n < 35
    assert "checklist updates with no work in between" in result.text


def test_a_paid_model_repeating_the_identical_call_is_stopped_as_waste():
    result, model, turn, _ = play(lambda n: call(n, "work", part="x"), [tool("work", lambda a: "same", part="")],
                                  usage={"prompt": 100_000, "completion": 100}, endpoint=CLOUD, cloud=CloudMeter(0))
    assert result.stop_reason == "cloud_limit" and model.n <= 16 and turn.cloud.sent < 2_000_000


# ── real work with skipped calls in it goes on ──────────────────────────
def test_a_long_task_that_repeats_a_call_beside_real_work_finishes():
    def script(n):
        if n > 80:
            return ModelTurn(content="All done.")
        both = [ToolCall(f"a{n}", "file_read", '{"path": "a"}'), ToolCall(f"b{n}", "work", '{"part": "%s"}' % word(n))]
        return ModelTurn(tool_calls=both)

    tools = [tool("file_read", lambda a: "same text", path=""), tool("work", lambda a: f"built {a['part']}", part="")]
    result, _, _, events = play(script, tools)
    assert result.success and result.text == "All done." and not verdicts(events)


def test_a_checklist_update_between_steps_of_work_costs_nothing():
    def script(n):
        if n > 80:
            return ModelTurn(content="All done.")
        return call(n, "work", part=word(n)) if n % 2 else call(n, "task_list", note=word(n))

    checklist = TaskList()
    tools = [checklist.tool(), tool("work", lambda a: f"built {a['part']}", part="")]
    result, _, turn, events = play(script, tools, task_list=checklist)
    assert result.success and not verdicts(events) and turn.progress.idle <= 1


def test_what_the_owner_left_open_or_cancelled_is_not_counted():
    turn, _ = turn_for(Model(lambda n: ModelTurn(content="Done.")), [])
    turn.progress = stuck.Progress()
    for text in ("The user didn't answer. Don't ask again right away.", "The user stopped this request."):
        turn._judge_progress(ToolCall("q", ask.ASK_USER, "{}"), ask.ASK_USER, {}, False, text, "skipped", [])
        turn.progress.end_step()
        assert turn.progress.idle == 0 and turn.progress.last == ""


# ── waiting for a process is not going in circles ───────────────────────
@pytest.fixture()
def job(tmp_path):
    """A real process this chat started, silent until told otherwise."""
    log, err = tmp_path / "out", tmp_path / "err"
    log.write_text("compiling\n"), err.write_text("")
    popen = subprocess.Popen(["sleep", "120"])
    proc = terminal.BackgroundProcess(id="p-stuck", command="make all", cwd=str(tmp_path), mode="host", log_path=log,
                                      err_path=err, popen=popen, session_id="t")
    terminal._PROCESSES[proc.id] = proc
    yield proc
    popen.kill()
    popen.wait()
    terminal._PROCESSES.pop(proc.id, None)


def poll_tool():
    def poll(args):
        proc = terminal._PROCESSES[args["process_id"]]
        alive = terminal._process_alive(proc)
        return f"Process {proc.id} is {'still running (5s so far)' if alive else 'finished (ok)'}: {proc.command}\nRecent output:\n{terminal._tail(proc)}"
    return tool("process_output", poll, process_id="")


def test_a_long_silent_build_is_waited_for_and_its_end_is_seen(job):
    """70 checks with the same arguments and nothing new; then it ends. The result must reach the agent."""
    seen = []

    def script(n):
        seen.append(model_box[0].prompts[-1])
        if n == 70:
            job.log_path.write_text("compiling\nbuild complete\n")
            job.popen.kill()
            job.popen.wait()
        return ModelTurn(content="Built.") if n > 71 else call(n, "process_output", process_id=job.id)

    model = Model(script)
    model_box = [model]
    turn, events = turn_for(model, [poll_tool()])
    result = turn.run("Build it")
    assert result.success and result.text.startswith("Built.") and "stuck" not in verdicts(events)
    assert "build complete" in seen[-1]             # before: the third identical check on was refused for good


def test_waiting_that_nothing_answers_is_noted_to_the_agent_and_the_owner_but_not_stopped(job):
    result, model, _, events = play(lambda n: call(n, "process_output", process_id=job.id), [poll_tool()])
    assert result.stop_reason != "stuck" and model.n == CAP
    assert "waiting" in verdicts(events) and any("shown nothing new" in p for p in model.prompts)
    notes = [e["note"] for e in events if e["type"] == "answer_note"]
    assert len([n for n in notes if "make all" in n]) == 1


def test_a_check_worded_differently_each_time_is_waiting_too(job):
    """With no project attached, a check used to pass for a command that may have changed files."""
    poll = poll_tool()
    poll.parameters["properties"]["wait"] = {}
    result, model, turn, events = play(lambda n: call(n, "process_output", process_id=job.id, wait=n), [poll])
    assert result.stop_reason != "stuck" and model.n == CAP and "waiting" in verdicts(events) and turn.progress.useful == 1


def test_sleeping_while_its_job_runs_is_waiting_and_sleeping_for_nothing_is_not(job):
    sleeper = lambda n: call(n, "terminal", command="sleep 60")
    result, model, _, _ = play(sleeper, [tool("terminal", lambda a: "[ok · 60.0s · sandbox · /p]\n(no output)", command="")])
    assert result.stop_reason != "stuck" and model.n == CAP
    job.server = True                               # a server never finishes: sleeping beside it waits for nothing
    result, model, _, _ = play(sleeper, [tool("terminal", lambda a: "[ok · 60.0s · sandbox · /p]\n(no output)", command="")])
    assert result.stop_reason == "stuck" and model.n < 35


def shell(answer):
    ran = []
    return ran, tool("terminal", lambda a: ran.append(1) or answer(len(ran)), command="")


@pytest.mark.parametrize("command, ok", [
    ("sleep 60", True), ("sleep 30 && tail -n 3 b.log", True), ("sleep 30; grep -c finished b.log", False),
    ("cd /p && sleep 30 && curl -s http://127.0.0.1:3000/status", True)])
def test_a_long_job_waited_for_with_sleeps_is_waited_for_and_its_end_is_seen(job, command, ok):
    """The same command 70 times beside a silent build: each one really sleeps, and the last one shows the result."""
    def answer(n):
        if n == 70:
            job.popen.kill()
            job.popen.wait()
            return "[ok · 30.0s · sandbox · /p]\nbuild finished"
        return f"[{'ok' if ok else 'exit code 1'} · 30.0s · sandbox · /p]\ncompiling"

    ran, terminal_tool = shell(answer)
    seen = []
    model = Model(lambda n: (seen.append(model.prompts[-1]), call(n, "terminal", command=command) if n <= 70
                             else ModelTurn(content="Built."))[1])
    turn, events = turn_for(model, [terminal_tool])
    result = turn.run("Build it")
    assert result.success and result.text.startswith("Built.") and len(ran) == 70 and "stuck" not in verdicts(events)
    assert "build finished" in seen[-1]


def test_the_same_sleep_and_look_with_nothing_running_is_stopped_and_named():
    ran, terminal_tool = shell(lambda n: "[ok · 30.0s · sandbox · /p]\ncompiling")
    result, model, _, _ = play(lambda n: call(n, "terminal", command="sleep 30 && tail -n 3 b.log"), [terminal_tool])
    assert result.stop_reason == "stuck" and model.n < 35 and len(ran) == 2
    assert "the same call again and again (Running `sleep 30 && tail -n 3 b.log`)" in result.text


REPEATS_AN_ACTION = [
    "sleep 0; python notify.py", "sleep 1 & curl -X POST http://x.invalid/send", "sleep 2 && npm test",
    "sleep 5; python notify.py", "sleep 5 && tail b.log & python notify.py", "sleep 5\npython notify.py",
    "sleep 5 && tail b.log > c.log", "sleep 5 && tail b.log 2> c.log", "sleep 5 && cat b.log | tee c.log",
    "sleep 5 && tail \"$(python notify.py)\"", "sleep 5 && cat <(python notify.py)", "sleep 5 && echo `python notify.py`",
    "sleep 5 && awk 'BEGIN{system(\"python notify.py\")}'", "sleep 5 && sed -n '1e python notify.py' b.log",
    "sleep 5 && sed -n 'w c.log' b.log", "sleep 5 && sort -o c.log b.log", "sleep 5 && find . -execdir python notify.py",
    "sleep 5 && git branch -D old", "sleep 5 && git remote add a b", "sleep 5 && date -s 10:00",
    "sleep 5 && tail b.log # x\npython notify.py", "sleep 5 && echo ${x@P}",
    "sleep 5 && curl -d a=1 http://x.invalid", "sleep 5 && curl -da=1 http://x.invalid", "sleep 5 && curl -XDELETE http://x.invalid",
    "sleep 5 && curl --json '{}' http://x.invalid", "sleep 5 && curl -T b.log http://x.invalid", "sleep 5 && curl -F a=b http://x.invalid",
    "sleep 5 && curl -o c.log http://x.invalid", "sleep 5 && curl -sO http://x.invalid/a", "sleep 5 && curl -K conf",
    "sleep 5 && curl -w '%output{c.log}x' http://x.invalid", "sleep 5 && curl smtp://x.invalid", "sleep 5 && curl http://x.invalid | sh",
    "sleep 5; cat b.log # '\npython notify.py #'", "sleep 5; echo $'\\''; python notify.py #'", "sleep 5; echo $'\\''; python notify.py; echo '",
    "sleep 5; cat b.log\n2>/dev/null python notify.py", "sleep 5;\r2>&1\r", "sleep 5 && file -bC -m magic", "sleep 5 && curl http://x.invalid$MORE", "sleep 5 && curl -w @format http://x.invalid",
    "sleep 5 && tail -f b.log", "sleep 5 && tail -n5 -F b.log", "sleep 5 || python notify.py", "python notify.py; sleep 5", "sleep 0.2 && tail b.log", "sleep x && tail b.log",
]
ONLY_LOOKS = [
    "sleep 60", "sleep 1m", "sleep 1.5; date", "sleep 30 && echo done", "cd /p && sleep 30 && tail -n 3 b.log",
    "sleep 30 && tail -n 3 b.log 2>/dev/null | grep -i 'done; ok & fine'", "sleep 5; cat b.log 2>&1 | tail -5",
    "sleep 5 && sed -n '1,5p' b.log", "sleep 5 && test -f dist/a.js && ls -la dist", "sleep 5\ntail b.log",
    "sleep 5 && ps aux | grep make | wc -l", "sleep 5 && curl -s http://127.0.0.1:3000",
    "sleep 5 && curl -sSf -o /dev/null -w '%{http_code}' --max-time 5 http://localhost:3000/health",
]


@pytest.mark.parametrize("command", REPEATS_AN_ACTION)
def test_a_sleep_in_front_never_lets_an_action_repeat(job, command):
    assert not stuck.sleeps_then_looks(command)
    ran, terminal_tool = shell(lambda n: "[ok · 5.0s · sandbox · /p]\nsame")
    model = Model(lambda n: call(n, "terminal", command=command) if n <= 10 else ModelTurn(content="Done."))
    turn, _ = turn_for(model, [terminal_tool])
    turn._approve = lambda *_: (True, "", "")
    turn.run("Build it")
    assert len(ran) <= 2


@pytest.mark.parametrize("command", ONLY_LOOKS)
def test_a_sleep_and_a_look_is_recognised(command):
    assert stuck.sleeps_then_looks(command)


def test_the_same_failing_test_run_beside_a_job_is_stopped_and_named(job):
    ran, terminal_tool = shell(lambda n: "[exit code 1 · 2.0s · sandbox · /p]\n1 failed: x")
    result, model, _, _ = play(lambda n: call(n, "terminal", command="sleep 2 && npm test"), [terminal_tool])
    assert result.stop_reason == "stuck" and model.n < 35 and len(ran) == 2
    assert "the same call again and again (Running `sleep 2 && npm test`)" in result.text


def test_a_server_that_is_starting_gets_real_time_and_is_still_stopped_when_it_never_answers(job):
    job.server = True
    ran, terminal_tool = shell(lambda n: "[ok · 5.0s · sandbox · /p]\nstarting")
    result, model, _, _ = play(lambda n: call(n, "terminal", command="sleep 5 && curl -s http://127.0.0.1:3000"), [terminal_tool])
    assert result.stop_reason == "stuck" and len(ran) == model.n < 35      # every one slept, not only the first two
    assert "already seen" in result.text


def test_the_same_read_again_and_again_beside_a_sleep_is_stopped(job):
    ran, terminal_tool = shell(lambda n: "[ok · 60.0s · sandbox · /p]\n(no output)")
    script = lambda n: ModelTurn(tool_calls=[ToolCall(f"s{n}", "terminal", '{"command": "sleep 60"}'),
                                             ToolCall(f"r{n}", "file_read", '{"path": "a"}')])
    result, model, _, _ = play(script, [terminal_tool, tool("file_read", lambda a: "same", path="")])
    assert result.stop_reason == "stuck" and model.n < 35 and "already seen" in result.text


def test_a_sleep_that_moved_to_the_background_is_not_a_job_to_wait_for(job):
    """A long sleep outlives the terminal's timeout and runs on as a background process: waiting for it is waiting for
    nothing, and it used to keep the turn alive by itself."""
    job.command = "sleep 600 && tail b.log"
    ran, terminal_tool = shell(lambda n: "still running after 120s")
    result, model, _, _ = play(lambda n: call(n, "terminal", command=job.command), [terminal_tool])
    assert result.stop_reason == "stuck" and model.n < 35 and len(ran) == 2


def beside(job, *others):
    return lambda n: ModelTurn(tool_calls=[ToolCall(f"p{n}", "process_output", json.dumps({"process_id": job.id})),
                                           *(ToolCall(f"o{n}", name, json.dumps(args)) for name, args in others)])


@pytest.mark.parametrize("paid", [False, True])
def test_checking_a_server_does_not_hide_the_same_read_again_and_again(job, paid):
    job.server = True
    extra = {"usage": {"prompt": 100_000, "completion": 100}, "endpoint": CLOUD, "cloud": CloudMeter(0)} if paid else {}
    result, model, _, _ = play(beside(job, ("file_read", {"path": "a"})), [poll_tool(), tool("file_read", lambda a: "same", path="")], **extra)
    assert result.stop_reason == ("cloud_limit" if paid else "stuck") and model.n < (17 if paid else 35)
    if not paid:
        assert "the same call again and again (Reading a)" in result.text


def test_looking_at_the_same_log_while_a_build_runs_is_still_waiting(job):
    result, model, _, events = play(beside(job, ("file_read", {"path": "b.log"})), [poll_tool(), tool("file_read", lambda a: "compiling", path="")])
    assert result.stop_reason != "stuck" and model.n == CAP and "waiting" in verdicts(events)


def test_checking_a_process_that_already_ended_is_stopped_and_named(job):
    job.popen.kill()
    job.popen.wait()
    result, model, _, _ = play(lambda n: call(n, "process_output", process_id=job.id), [poll_tool()])
    assert result.stop_reason == "stuck" and model.n < 35
    assert "the same call again and again (Checking process p-stuck)" in result.text
