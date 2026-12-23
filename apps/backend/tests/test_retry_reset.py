"""Retries are for failures in a row: a step that worked gives them back.

They were counted over the whole turn, so three brief server errors hours apart ended a long task, as did three cut-off
calls and three prompts the server found too long. Two failed summaries early on switched summaries off for good, and
the turn then ran out of window. Limits on failures in a row are unchanged. Scripted model; no model server.
"""
from __future__ import annotations

import pytest

from agent.lean import loop, settings
from agent.lean.loop import COMPACT_FAILURES, COMPACT_RETRY_STEPS, _estimate_tokens
from agent.lean.provider import ModelTurn, ProviderError, ToolCallCutOff
from tests.test_stuck_not_budget import Model, call, tool, turn_for, word


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0.0, 0.0))


PASSING = {
    "server error": lambda: ProviderError(503, "overloaded"),
    "dropped connection": lambda: ConnectionResetError("reset"),
    "cut-off call": lambda: ToolCallCutOff(["file_write"]),
    "prompt too long": lambda: ProviderError(400, "request exceeds the available context size (16384 tokens)"),
    "repeated prose": lambda: ModelTurn(content="Again. Again.", finish_reason="repeated_prose"),
}


def _run(bad, failure, total=60):
    """A turn of tool steps in which model call n fails for every n in `bad`."""
    built = []

    def script(n):
        if n in bad:
            result = failure()
            if isinstance(result, Exception):
                raise result
            return result
        return call(n, "work", part=f"part {n}") if n < total else ModelTurn(content="All done.")

    model = Model(script)
    turn, events = turn_for(model, [tool("work", lambda a: built.append(1) or f"built {word(len(built))}", part="")])
    return turn.run("Do the work"), model, built


@pytest.mark.parametrize("failure", PASSING.values(), ids=PASSING.keys())
def test_failures_far_apart_do_not_end_a_long_task(failure):
    result, _model, built = _run({10, 20, 30, 40, 50}, failure)
    # Before: the turn ended at the third one (the second, for repeated prose).
    assert result.success and result.text == "All done." and len(built) == 54, result.error


@pytest.mark.parametrize("failure", PASSING.values(), ids=PASSING.keys())
def test_failures_in_a_row_still_end_it(failure):
    result, model, built = _run(set(range(10, 60)), failure)
    in_a_row = 2 if failure is PASSING["repeated prose"] else 3
    assert not result.success and model.n == 9 + in_a_row and len(built) == 9


def test_a_step_whose_tool_failed_gives_no_retries_back():
    def script(n):
        if n % 2:
            raise ProviderError(503, "overloaded")
        return call(n, "work", part=f"part {n}")

    def broken(_args):
        raise RuntimeError("no such part")

    model = Model(script)
    turn, _ = turn_for(model, [tool("work", broken, part="")])
    assert not turn.run("Do the work").success and model.n == 5


def _summaries(monkeypatch, fails, parts=60):
    """A task that needs a summary every dozen steps; summary call n comes back empty for every n in `fails`."""
    window = 32768
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: window)
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 4096)
    built, asked = [], []

    class Server(Model):
        def stream_turn(self, messages, **kwargs):
            if not kwargs.get("tools"):
                asked.append(turn._step_now)
                return ModelTurn(content="" if fails(len(asked)) else "Summary: the parts so far are built.")
            if _estimate_tokens(messages, kwargs["tools"]) > window:
                raise ProviderError(400, f"request exceeds the available context size ({window} tokens)")
            return super().stream_turn(messages, **kwargs)

    model = Server(lambda n: call(n, "work", part=f"p{n} " + word(n) * 2000) if len(built) < parts
                   else ModelTurn(content="All parts are done."))
    turn, _ = turn_for(model, [tool("work", lambda a: built.append(1) or f"built {word(len(built))}", part="")])
    return turn.run("Build the parts"), turn, built, asked


def test_two_failed_summaries_do_not_switch_summaries_off_for_the_turn(monkeypatch):
    result, turn, built, _ = _summaries(monkeypatch, lambda n: n <= 2)
    # Before: the turn ended after part 18 with "context window is too small".
    assert result.success and len(built) == 60 and turn.compactions, result.error


def test_failed_summaries_with_good_ones_between_never_add_up(monkeypatch):
    result, turn, built, _ = _summaries(monkeypatch, lambda n: n % 2 == 1, parts=90)
    assert result.success and len(built) == 90 and turn.compactions > COMPACT_FAILURES, result.error


def test_a_model_that_never_summarizes_is_not_asked_on_every_step(monkeypatch):
    """Why they were switched off: one run made 37 such calls for nothing (harness evaluation)."""
    result, _turn, _built, asked = _summaries(monkeypatch, lambda n: True)
    assert not result.success and "context window" in result.error
    assert len(asked) <= COMPACT_FAILURES + 2                         # and one for each time the server refused the prompt


def test_after_two_failures_a_summary_is_tried_again_some_steps_later():
    client = Model(lambda n: None)
    turn, _ = turn_for(client, [])
    turn._history_in_messages = 0
    asked = []
    client.stream_turn = lambda messages, **kw: asked.append(turn._step_now) or ModelTurn(content="")

    def messages():
        steps = [m for n in range(8) for m in ({"role": "assistant", "content": f"step {n}"},
                                               {"role": "tool", "name": "work", "content": "x" * 400})]
        return [{"role": "system", "content": "s"}, {"role": "user", "content": "Do the work"}, *steps]

    for step in range(5, 5 + 3 * COMPACT_RETRY_STEPS):
        turn._step_now = step
        assert not turn._compact_turn(messages(), keep_steps=3)
    assert asked == [5, 6, 6 + COMPACT_RETRY_STEPS, 6 + 2 * COMPACT_RETRY_STEPS]
    client.stream_turn = lambda messages, **kw: ModelTurn(content="Built so far: all of it.")
    turn._step_now += COMPACT_RETRY_STEPS
    assert turn._compact_turn(messages(), keep_steps=3) and turn._compact_failures == 0
