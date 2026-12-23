"""The owner's chats have no token, time or step ceiling; a turn that goes in circles stops and says why.

Owner decision, 22 December 2026: a long task that was doing the right thing must never be cut off by a budget. What
replaces the ceilings is evidence of progress (agent/lean/stuck.py). Paid cloud tokens have their own optional limit
(agent/lean/cloud_spend.py); no test here calls a paid model.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent.coordination import WorkBudgetExhausted
from agent.lean import stuck
from agent.lean.cloud_spend import CloudMeter
from agent.lean.job import Job
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.stuck import Progress
from agent.lean.toolbox import NativeTool, Toolbox
from agent.state import StateStore


class Model:
    """Plays `script(n)` for call n; `usage` makes it report tokens."""

    def __init__(self, script, usage=None, endpoint=None):
        self.script, self.usage, self.n, self.endpoint = script, usage, 0, endpoint
        self.prompts, self.reasoning_effort = [], "medium"

    def stream_turn(self, messages, **kwargs):
        if not kwargs.get("tools"):                         # a summary or a last answer: not one of the script's steps
            return self._reply(ModelTurn(content="Here is what I found so far."), kwargs)
        self.n += 1
        self.prompts.append("\n".join(str(m.get("content") or "") for m in messages))
        return self._reply(self.script(self.n), kwargs)

    def _reply(self, turn, kwargs):
        if self.usage:
            turn.usage = dict(self.usage)
        if turn.content and kwargs.get("on_content"):
            kwargs["on_content"](turn.content)
        return turn


def word(n):
    """A different word for every n (numbers are masked by the check)."""
    return "".join(chr(97 + n // 26 ** i % 26) for i in range(3))


def tool(name, func, **args):
    return NativeTool(name=name, description=name, parameters={"type": "object", "properties": {k: {} for k in args}}, func=func)


def turn_for(model, tools, *, open_ended=True, **attrs):
    events = []
    box = Toolbox(toolsets=["none"], session_id="t")
    box.native = {t.name: t for t in tools}
    turn = LeanTurn(client=model, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[], toolbox=box,
                    session_id="t", request_id="r", execution_id="e", emit=events.append, cancel=threading.Event(),
                    persist_tool_runs=False, goal="Do the work")
    turn.interactive = turn.auto_continue = True
    turn.open_ended = open_ended
    turn.max_steps_override = 4
    for key, value in attrs.items():
        setattr(turn, key, value)
    return turn, events


def call(_id, _tool, **args):
    return ModelTurn(tool_calls=[ToolCall(f"c{_id}", _tool, json.dumps(args))])


# ── the ceilings are gone from the owner's chats ─────────────────────────
def test_a_long_task_finishes_past_every_old_ceiling(tmp_path, monkeypatch):
    """320 steps, 4 hours and 6 million tokens of steady work: past 300 steps, 1 hour and 256K tokens."""
    clock = SimpleNamespace(now=1000.0)
    clock.time = lambda: clock.now
    monkeypatch.setattr("agent.coordination.time", clock)
    ledger = StateStore(tmp_path).coordination
    row = ledger.create(objective="work", agent_id="echo", tools=["work"], open_budget=True)
    context = ledger.claim(row["id"])
    done = []

    def script(n):
        clock.now += 43
        ledger.account(context, 20_000)
        return call(n, "work", part=f"part {n}") if n <= 320 else ModelTurn(content="All 320 parts are done.")

    work = tool("work", lambda a: done.append(a["part"]) or f"built {word(len(done))}", part="")
    turn, events = turn_for(Model(script), [work], work_context=context)
    result = turn.run("Do the work")
    assert result.success and result.text == "All 320 parts are done." and len(done) == 320
    assert not [e for e in events if e["type"] in {"work_budget_reached", "auto_continue", "progress_check"}]


def test_time_and_tokens_running_out_together_stop_nothing(tmp_path, monkeypatch):
    """The reproduced defect: renewing the time budget used up the progress the token renewal was judged by, so the
    token limit two steps later stopped a turn whose every action had worked."""
    clock = SimpleNamespace(now=1000.0)
    clock.time = lambda: clock.now
    monkeypatch.setattr("agent.coordination.time", clock)
    ledger = StateStore(tmp_path).coordination
    context = ledger.claim(ledger.create(objective="work", agent_id="echo", tools=["work"], open_budget=True)["id"])

    def script(n):
        if n == 5:
            clock.now += 901
        if n == 6:
            ledger.account(context, 64_000)
        return call(n, "work", n=n) if n <= 8 else ModelTurn(content="Done.")

    turn, _ = turn_for(Model(script), [tool("work", lambda a: f"step {'abcdefghij'[a['n']]} built", n=0)], work_context=context)
    assert turn.run("Do the work").text == "Done."


def test_limits_the_owner_set_and_helpers_limits_hold(tmp_path):
    ledger = StateStore(tmp_path).coordination
    explicit = ledger.claim(ledger.create(objective="a", agent_id="echo", tools=[], open_budget=True, budget={"tokens": 1000})["id"])
    ledger.account(explicit, 1000)
    with pytest.raises(WorkBudgetExhausted):
        ledger.check(explicit)
    unattended = ledger.claim(ledger.create(objective="b", agent_id="echo", tools=[])["id"])
    ledger.account(unattended, 64_000)
    with pytest.raises(WorkBudgetExhausted):
        ledger.check(unattended)


def test_a_helper_works_on_past_its_parents_old_budget_but_not_its_own(tmp_path):
    ledger = StateStore(tmp_path).coordination
    parent = ledger.claim(ledger.create(objective="p", agent_id="echo", tools=["work"], open_budget=True)["id"])
    ledger.account(parent, 300_000)
    helper = ledger.claim(ledger.create(objective="h", agent_id="w", tools=["work"], parent_id=parent.work_id,
                                        open_budget=True, budget={"tokens": 5000})["id"])
    ledger.check(helper)
    ledger.account(helper, 5000)
    with pytest.raises(WorkBudgetExhausted):
        ledger.check(helper)


def test_a_turn_that_is_not_the_owners_chat_keeps_its_step_limit():
    turn, _ = turn_for(Model(lambda n: call(n, "work", n=n)), [tool("work", lambda a: f"new {'z' * a['n']}", n=0)],
                       open_ended=False, auto_continue=False)
    assert turn.run("Do the work").stop_reason == "max_steps"


# ── a stuck turn stops and says why ─────────────────────────────────────
def test_useless_variations_are_warned_twice_then_stopped_with_the_reason():
    """Never the same call twice, so the identical-call guard is blind to it."""
    text = "\n".join(f"line {w} of the file" for w in ("one", "two", "three", "four", "five"))
    model = Model(lambda n: call(n, "look", command=f"sed -n '41,{50 + n}p' src/main.js", label=f"try {n}"))
    turn, events = turn_for(model, [tool("look", lambda a: text, command="", label="")])
    result = turn.run("Do the work")
    checks = [(e["verdict"], e["idle"]) for e in events if e["type"] == "progress_check"]
    assert checks == [("note", 8), ("note", 18), ("stuck", 30)]
    assert result.stop_reason == "stuck" and not result.success
    assert "going in circles" in result.text and "already seen" in result.text
    assert "Progress check" in model.prompts[9]


def test_a_look_up_that_stops_learning_still_answers():
    turn, events = turn_for(Model(lambda n: call(n, "web", q=f"query {n}")), [tool("web", lambda a: "same page text", q="")],
                            step_limit=lambda: 6)
    result = turn.run("What is new?")
    assert result.success and result.text.startswith("Here is what I found so far.")
    assert any(e["type"] == "answer_note" and "I stopped looking because" in e["note"] for e in events)


def step(progress, *args, **kwargs):
    progress.call(*args, **kwargs)
    return progress.end_step()


def drive(rounds, each):
    progress, verdicts = Progress(), []
    for n in range(rounds):
        verdicts.append(each(progress, n))
        if verdicts[-1] == "stuck":
            break
    return progress, verdicts


def test_rewording_its_own_line_again_and_again_is_stuck():
    words = "alpha beta gamma delta epsilon zeta eta theta iota kappa".split()
    base = "import game\n\ndef run():\n    return 1\n"
    _, verdicts = drive(60, lambda p, n: step(p, "file_edit", {"path": "a.py"}, True, "Edited", files={
        "a.py": base + f"{words[n % 10]}_{words[n // 10]} = compute()\n"}))
    assert verdicts[-1] == "stuck"


def test_edits_that_only_change_numbers_text_or_comments_are_stuck():
    _, verdicts = drive(60, lambda p, n: step(p, "file_edit", {"path": "a.js"}, True, "Edited", files={
        "a.js": f"const speed = {n};\nconst name = 'v{n}';\n// attempt {'x' * n}\n"}))
    assert verdicts[-1] == "stuck"


def test_different_edits_against_the_same_failure_are_stuck():
    names = [a + b for a in "abcdefghij" for b in "klmnopqrst"]

    def each(p, n):
        code = "\n".join(f"{x} = load_{x}()" for x in names[:n + 1])
        step(p, "file_edit", {"path": "a.py"}, True, "Edited", files={"a.py": code})
        return step(p, "terminal", {"command": "pytest -q"}, False, f"E   KeyError: 'speed' at line {n}\n1 failed in 0.{n}s", check=True)

    _, verdicts = drive(60, each)
    assert verdicts[-1] == "stuck" and len(verdicts) > stuck.SAME_FAILURES


# ── and real work is not mistaken for it ────────────────────────────────
def test_fixing_one_failing_test_at_a_time_is_progress():
    def each(p, n):
        step(p, "file_edit", {"path": "a.py"}, True, "Edited", files={"a.py": f"value = {n}\n"})
        return step(p, "terminal", {"command": "pytest -q"}, False, f"{80 - n} failed, {n} passed", check=True)

    progress, verdicts = drive(79, each)
    assert "stuck" not in verdicts and progress.useful >= 78


def test_building_many_files_while_the_test_still_fails_the_same_way_is_progress():
    def each(p, n):
        step(p, "terminal", {"command": "pytest -q"}, False, "ImportError: no module named app\n1 error", check=True)
        return step(p, "file_write", {"path": f"m{n}.py"}, True, "Wrote", files={f"m{n}.py": "def f():\n    return g()\n"})

    assert "stuck" not in drive(100, each)[1]


def test_reading_a_large_project_is_progress_and_reading_it_again_is_not():
    page = lambda n: "\n".join(f"symbol {chr(97 + n // 26 % 26)}{chr(97 + n % 26)} {w}" for w in ("load", "save", "draw"))
    progress = Progress()
    assert not any(step(progress, "file_read", {"path": f"f{n}"}, True, page(n)) for n in range(200))
    verdicts = [step(progress, "file_read", {"path": f"f{n}", "limit": 9}, True, page(n)) for n in range(40)]
    assert "stuck" in verdicts


def test_waiting_for_a_long_build_is_not_stuck_and_a_recovery_clears_the_count():
    progress = Progress()
    step(progress, "process_start", {"command": "make"}, True, "started")
    assert not any(step(progress, "process_output", {"id": "p1"}, True, "still running (9s so far)", waiting=True) for _ in range(200))
    for _ in range(25):
        step(progress, "file_read", {"path": "a"}, True, "same line")
    assert progress.idle >= 24
    step(progress, "file_edit", {"path": "a"}, True, "Edited", files={"a": "fixed()"})
    assert progress.idle == 0


def test_a_rare_accident_of_novelty_does_not_hide_a_loop():
    def each(p, n):
        return step(p, "file_read", {"path": "a"}, True, f"new {'q' * n}" if n % 15 == 0 else "same line")

    assert "stuck" in drive(200, each)[1]


def test_a_new_instruction_from_the_owner_starts_the_count_again():
    progress = Progress()
    for _ in range(20):
        step(progress, "file_read", {"path": "a"}, True, "same line")
    progress.fresh_start()
    assert progress.idle == 0 and step(progress, "file_read", {"path": "a"}, True, "same line") == ""


def test_steering_during_a_turn_resets_the_count_there():
    from agent.lean import steering

    turn, _events = turn_for(Model(lambda n: ModelTurn(content="Done.")), [])
    turn.progress = Progress()
    for _ in range(20):
        step(turn.progress, "file_read", {"path": "a"}, True, "same line")
    assert turn.progress.idle
    steering.add("t", "Look at the server instead")
    assert turn._absorb_steering([{"role": "user", "content": "Do the work"}], 21)
    assert turn.progress.idle == 0


# ── group chats ─────────────────────────────────────────────────────────
def test_a_group_has_no_round_ceiling_while_it_acts_and_stops_when_it_only_talks():
    job = Job(goal="build a zombie shooter game in index.html with waves", max_rounds=2, open_ended=True)
    job.rounds = 500
    assert job.backstop() == ""
    job.acted = False
    assert "kept talking" in job.backstop()
    job.acted, job.stalls = True, 2
    assert "made no progress" in job.backstop()


# ── the paid-model limit (simulated: nothing here reaches a provider) ────
CLOUD = SimpleNamespace(provider="anthropic", model="simulated", local=False, base_url="")


def paid_turn(meter, output, usage, endpoint=CLOUD, last=10_000):
    model = Model(lambda n: call(n, "work", n=n) if n < last else ModelTurn(content="Done."), usage=usage, endpoint=endpoint)
    return (model, *turn_for(model, [tool("work", output, n=0)], cloud=meter))


def test_the_limit_stops_before_the_call_that_would_pass_it_and_shows_the_count():
    meter = CloudMeter(100_000)
    model, turn, events = paid_turn(meter, lambda a: f"new {'k' * a['n']}", {"prompt": 9_000, "completion": 1_000})
    result = turn.run("Do the work")
    assert result.stop_reason == "cloud_limit" and meter.total <= 100_000 and model.n == meter.calls == 10
    assert "paid-model limit" in result.text
    assert any("Paid model: 100,000 tokens of your 100,000 limit" in e.get("note", "") for e in events)


def test_resending_a_large_context_without_progress_stops_long_before_the_limit():
    meter = CloudMeter(1_000_000)
    model, turn, _ = paid_turn(meter, lambda a: "same result", {"prompt": 70_000, "completion": 100})
    result = turn.run("Do the work")
    assert result.stop_reason == "cloud_limit" and "brought no progress" in result.text
    assert model.n <= 6 and meter.total < 450_000


def test_without_a_limit_paid_work_runs_on_and_the_count_is_still_shown():
    model, turn, events = paid_turn(CloudMeter(0), lambda a: f"new {'k' * a['n']}", {"prompt": 500_000, "completion": 10}, last=40)
    assert turn.run("Do the work").text.startswith("Done.")
    assert any(e.get("note", "").startswith("Paid model: 20,000,400 tokens (") for e in events)


def test_without_a_limit_resending_a_large_context_for_nothing_still_stops():
    # Before: with the limit off (the default) only the 30-step stuck check ended this, 2.8 million tokens in.
    model, turn, _ = paid_turn(CloudMeter(0), lambda a: "same result", {"prompt": 95_000, "completion": 100})
    result = turn.run("Do the work")
    assert result.stop_reason == "cloud_limit" and "brought no progress" in result.text
    assert model.n <= 16 and any("Paid model: the last" in p for p in model.prompts[-6:])     # told first, then stopped


def test_a_huge_context_is_stopped_sooner_and_a_small_one_is_left_to_the_stuck_check():
    huge, turn, _ = paid_turn(CloudMeter(0), lambda a: "same result", {"prompt": 180_000, "completion": 100})
    assert turn.run("Do the work").stop_reason == "cloud_limit" and huge.n <= 10
    small, turn, _ = paid_turn(CloudMeter(0), lambda a: "same result", {"prompt": 5_000, "completion": 100})
    assert turn.run("Do the work").stop_reason == "stuck" and small.n > 25


def test_a_pause_in_progress_does_not_stop_paid_work():
    # Twelve steps without anything new, then work again: the longest pause a healthy recorded turn had.
    def output(a):
        return f"new {word(a['n'])}" if a["n"] % 13 == 0 else "same result"
    _, turn, _ = paid_turn(CloudMeter(0), output, {"prompt": 60_000, "completion": 100}, last=60)
    assert turn.run("Do the work").text.startswith("Done.")


def test_a_working_helper_on_a_paid_model_is_not_taken_for_waste():
    # Before: helpers never reported progress, so with a limit set four large calls of good work stopped them.
    meter = CloudMeter(2_000_000)
    model = Model(lambda n: call(n, "work", n=n) if n < 12 else ModelTurn(content="Done."),
                  usage={"prompt": 140_000, "completion": 100}, endpoint=CLOUD)
    turn, _ = turn_for(model, [tool("work", lambda a: f"new {word(a['n'])}", n=0)], cloud=meter, open_ended=False,
                       max_steps_override=20)
    assert turn.run("Do the work").text.startswith("Done.")


def test_each_agent_is_judged_on_its_own_calls_and_waiting_counts_neither_way():
    meter = CloudMeter(0)
    for _ in range(15):
        meter.add(90_000, 0, "circling")
        meter.judged("circling")
        meter.add(90_000, 0, "working")
        meter.judged("working", progress=True)
        meter.add(90_000, 0, "building")
        meter.judged("building", waiting=True)
    assert meter.stop_before(1, "circling") and not meter.stop_before(1, "working") and not meter.stop_before(1, "building")


def test_local_models_never_count():
    meter = CloudMeter(1_000)
    local = SimpleNamespace(provider="localai", model="Qwen4-35B-A3B", local=True, base_url="")
    _, turn, events = paid_turn(meter, lambda a: f"new {'k' * a['n']}", {"prompt": 9_000, "completion": 10}, endpoint=local, last=20)
    assert turn.run("Do the work").text == "Done." and meter.calls == 0
    assert not [e for e in events if e["type"] == "cloud_usage"]
