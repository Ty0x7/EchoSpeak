"""Shrinking a long turn's context less often, off the conversation's server slot, and ahead of time (session s12, Phase 4).

Session 1b's long Qwen4 turn (16K window) summarised itself 10 times and trimmed older output 6 more times in 38 steps;
each time the prompt changed and the server read the turn's work again (call-by-call causes in the s12 evidence,
phase4/qwen4-fixes-1-reread-causes.jsonl). Three causes, three rules:

1. The context shrank only to "just fits", so a step or two later it shrank again. Now it shrinks to half of the turn's
   own room (the window less the system prompt, tools, earlier chat and the user's message).
2. Earlier chat was dropped before the turn's own steps were summarised. It sits at the start of the prompt, so dropping
   it made the server read everything again, and nothing else holds the recent part of it. Now it goes last.
3. The summary call took the conversation's server slot. On a server with a second slot it now goes there, and from
   half of the room it is written in the background, so the shrink needs no wait. That part is off unless
   LOCAL_SIDE_SLOT=1 (session s12 review: the side call still runs the GPU handoff).
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent import admission
from agent.lean import loop as loop_module
from agent.lean import side_slot
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ChatClient, Endpoint, ModelTurn
from tests.test_harness_eval_findings import _project


class Client:
    """The turn's own client: records each call with the server slot it was pinned to."""

    def __init__(self, turns: list[ModelTurn] | None = None, endpoint: Any = None) -> None:
        self.turns = list(turns or [])
        self.calls: list[list[dict[str, Any]]] = []
        self.slots: list[Any] = []
        self.reasoning_effort = "medium"
        self.slot = None
        self.endpoint = endpoint or SimpleNamespace(base_url="http://127.0.0.1:9/v1", model="m", wire_model="m",
                                                    provider="localai", local=True)

    def stream_turn(self, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        self.slots.append(self.slot)
        return self.turns.pop(0) if self.turns else ModelTurn(content="Goal: build it. Done so far: steps. Next: more.")


def _turn(monkeypatch, client: Client, events: list[dict[str, Any]] | None = None, window: int = 16384) -> LeanTurn:
    monkeypatch.setattr(loop_module.settings, "context_tokens", lambda endpoint=None: window)
    monkeypatch.setattr(loop_module.settings, "max_output_tokens", lambda endpoint=None: 4096)
    monkeypatch.setattr(loop_module.settings, "context_fill", lambda window=0: 0.9)
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="s",  # type: ignore[arg-type]
                    history=[], toolbox=_project(Path("/tmp"))[0], session_id="t", request_id="r", execution_id="e",
                    emit=(events.append if events is not None else (lambda e: None)), cancel=threading.Event(),
                    persist_tool_runs=False)
    turn._history_in_messages = 0
    return turn


def _step(i: int, chars: int = 4000) -> list[dict[str, Any]]:
    call = {"id": f"c{i}", "type": "function", "function": {"name": "terminal", "arguments": f'{{"command": "check {i}"}}'}}
    return [{"role": "assistant", "content": f"Step {i}.", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": f"c{i}", "name": "terminal", "content": f"output {i} " + "x" * chars}]


def _start(history: int = 0) -> list[dict[str, Any]]:
    # About 7,600 tokens the turn can't shrink, as in session 1b's Qwen4 turn (system prompt and 23 tools).
    messages = [{"role": "system", "content": "s" * 26000}]
    for i in range(history):
        messages += [{"role": "user", "content": f"earlier question {i} " + "q" * 400},
                     {"role": "assistant", "content": f"earlier answer {i} " + "a" * 400}]
    return messages + [{"role": "user", "content": "Build the game in three files and check it."}]


def _first_difference(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> int:
    i = 0
    while i < min(len(before), len(after)) and before[i] == after[i]:
        i += 1
    return i


def _long_turn(turn: LeanTurn, client: Client, steps: int = 30, chars: int = 4000) -> dict[str, int]:
    """Steps of the same size, fitted before every model call as the loop does. Counts summary calls and the calls
    whose prompt changed somewhere before its newest step (the server reads from that change again)."""
    messages = _start()
    sent: list[dict[str, Any]] = []
    changed = 0
    for i in range(steps):
        messages += _step(i, chars)
        turn._fit_context(messages, [])
        getattr(turn, "_drop_prepared", lambda: None)()  # no background summary in this simulation
        now = [dict(m) for m in messages]
        if sent and _first_difference(sent, now) < len(sent):
            changed += 1
        sent = now
    return {"summaries": len(client.calls), "prompt_changes": changed}


def test_a_long_turn_shrinks_far_less_often(monkeypatch):
    client = Client()
    counts = _long_turn(_turn(monkeypatch, client), client)
    # 30 steps of ~1,200 tokens in ~5,000 tokens of room. Before this change: 13 summaries and 14 changed prompts
    # (627fc53, whose context fitting is main's); with it: 9 and 9.
    assert counts["summaries"] <= 10, counts
    assert counts["prompt_changes"] <= 10, counts


def test_each_shrink_leaves_room_for_more_than_one_step(monkeypatch):
    client = Client()
    turn = _turn(monkeypatch, client)
    messages = _start()
    shrinks = []
    for i in range(24):
        messages += _step(i)
        before = len(client.calls)
        turn._fit_context(messages, [])
        if len(client.calls) > before:
            shrinks.append(i)
    gaps = [b - a for a, b in zip(shrinks, shrinks[1:])]
    assert gaps and min(gaps) >= 3, shrinks


def test_the_earlier_chat_stays_while_the_turns_own_steps_can_be_summarised(monkeypatch):
    client = Client()
    turn = _turn(monkeypatch, client)
    messages = _start(history=3)
    turn._history_in_messages = 6
    for i in range(6):
        messages += _step(i)
    turn._fit_context(messages, [])

    assert len(client.calls) == 1                                       # the turn's steps were summarised
    assert turn._history_in_messages == 6                               # and the chat before it kept
    assert messages[1]["content"].startswith("earlier question 0")


def test_a_few_short_steps_are_trimmed_not_summarised(monkeypatch):
    client = Client()
    turn = _turn(monkeypatch, client)
    messages = _start() + [m for i in range(5) for m in _step(i, chars=300)] + _step(5, chars=19000)
    turn._fit_context(messages, [])
    assert client.calls == []  # 3 short steps to summarise: the call would free less than it costs


# ── the server's second slot ─────────────────────────────────────────────────────────────────────────────────────

def test_the_summary_goes_to_the_second_slot_and_the_conversation_to_the_first(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    client = Client([ModelTurn(content="Goal: build. Done: steps 0-3.")])
    turn = _turn(monkeypatch, client)
    messages = _start() + [m for i in range(6) for m in _step(i)]
    turn._fit_context(messages, [])
    assert client.slots == [side_slot.SIDE_SLOT]
    assert client.slot is None or client.slot == side_slot.CONVERSATION_SLOT  # restored after the call

    turn._pin_conversation_slot(client.endpoint)
    assert client.slot == side_slot.CONVERSATION_SLOT


def test_without_a_second_slot_nothing_is_pinned(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: False)
    client = Client([ModelTurn(content="Goal: build.")])
    turn = _turn(monkeypatch, client)
    messages = _start() + [m for i in range(6) for m in _step(i)]
    turn._fit_context(messages, [])
    turn._pin_conversation_slot(client.endpoint)
    assert client.slots == [None] and client.slot is None


def test_the_request_carries_the_slot_only_when_one_is_pinned(monkeypatch):
    bodies: list[dict[str, Any]] = []
    client = ChatClient(Endpoint(base_url="http://127.0.0.1:9/v1", api_key="", model="m", provider="localai", local=True))
    monkeypatch.setattr(client, "_stream", lambda body, *a, **k: bodies.append(body) or ModelTurn(content="ok"))
    monkeypatch.setattr("agent.lean.gpu_handoff.before_call", lambda endpoint: [])
    client.stream_turn([{"role": "user", "content": "hi"}])
    client.slot = side_slot.SIDE_SLOT
    client.stream_turn([{"role": "user", "content": "hi"}])
    assert "id_slot" not in bodies[0] and bodies[1]["id_slot"] == 1


class _Router:
    def __init__(self, args: list[str] | None, props: dict | None = None) -> None:
        router = self
        self.args, self.props, self.paths = args, props or {}, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                router.paths.append(self.path)
                if self.path.startswith("/models") and router.args is not None:
                    body = {"data": [{"id": "m", "status": {"value": "loaded", "args": router.args}}]}
                elif self.path.startswith("/props"):
                    body = router.props
                else:
                    body = {"data": []}
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = SimpleNamespace(base_url=f"http://127.0.0.1:{self.server.server_address[1]}/v1", model="m",
                                        wire_model="m", provider="localai", local=True)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("args, window, ready", [
    (["--ctx-size", "32768", "--parallel", "1"], 16384, False),                     # one slot
    # Separate memory only when the arguments say so (an environment variable could share it unseen): 16K each.
    (["--ctx-size", "32768", "--parallel", "2", "--no-kv-unified"], 16384, True),   # the window fits one slot
    (["--ctx-size", "32768", "--parallel", "2", "-no-kvu"], 16384, True),
    (["--ctx-size", "32768", "--parallel", "2", "--no-kv-unified"], 32768, False),  # it doesn't
    (["--ctx-size", "32768", "--parallel", "2"], 16384, False),                     # unstated: counted as shared
    (["--ctx-size", "32768"], 16384, False),        # automatic --parallel: 4 slots sharing one memory (llama.cpp)
    # Shared memory: the router's default (cache-idle-slots) clears an idle slot 0 when slot 1 starts, so only a
    # server started with --no-cache-idle-slots keeps the conversation in place (Phase 4 probe p2-shared).
    (["--ctx-size", "32768", "--parallel", "2", "--kv-unified"], 16384, False),
    (["--ctx-size", "32768", "--parallel", "2", "--kv-unified", "--no-cache-idle-slots"], 16384, True),
    (["--ctx-size", "32768", "--parallel", "2", "--kv-unified", "--no-cache-idle-slots"], 32768, False),  # no room
    (["--ctx-size", "32768", "--parallel", "2", "--kv-unified", "--cache-idle-slots", "false"], 16384, True),
    # The argument lists exactly as the lab router reported them (phase4/lab/probe-*.json).
    (["--ctx-size", "32768", "--flash-attn", "on", "--no-kv-unified", "--parallel", "2"], 16384, True),    # p2-split
    (["--no-cache-idle-slots", "--ctx-size", "32768", "--kv-unified", "--model", "/m.gguf", "--parallel", "2"],
     16384, True),                                                                                         # p2-shared
    (["--ctx-size", "32768", "--parallel", "1"], 16384, False),                                           # p1
])
def test_a_second_slot_is_used_only_where_it_cannot_squeeze_the_conversation(monkeypatch, args, window, ready):
    monkeypatch.setenv("LOCAL_SIDE_SLOT", "1")
    side_slot.reset()
    router = _Router(["llama", "--model", "/m.gguf", *args])
    try:
        assert side_slot.side_ready(router.endpoint, window) is ready
    finally:
        router.close()
        side_slot.reset()


@pytest.mark.parametrize("args", [None, ["llama", "--model", "/m.gguf", "--ctx-size", "32768"]])
def test_a_server_whose_arguments_dont_give_its_slots_counts_as_one_and_props_is_never_asked(monkeypatch, args):
    # Replaces the test that read /props as one memory per slot (review finding 3): llama.cpp's default is 4 slots
    # sharing one memory, /props can't tell, and on a router /props?model= loads the model.
    monkeypatch.setenv("LOCAL_SIDE_SLOT", "1")
    side_slot.reset()
    router = _Router(args, {"total_slots": 4, "default_generation_settings": {"n_ctx": 32768}})
    try:
        assert side_slot.layout(router.endpoint) == {}
        assert not side_slot.side_ready(router.endpoint, 16384)
        assert not [p for p in router.paths if p.startswith("/props")]
    finally:
        router.close()
        side_slot.reset()


def test_the_side_slot_is_off_unless_asked_for(monkeypatch):
    monkeypatch.delenv("LOCAL_SIDE_SLOT", raising=False)
    calls = []
    monkeypatch.setattr(side_slot, "_get", lambda url: calls.append(url) or {})
    side_slot.reset()
    endpoint = SimpleNamespace(base_url="http://127.0.0.1:8081/v1", model="m", wire_model="m", provider="localai", local=True)
    assert not side_slot.enabled() and not side_slot.side_ready(endpoint, 16384)
    monkeypatch.setenv("LOCAL_SIDE_SLOT", "0")
    assert not side_slot.side_ready(endpoint, 16384)
    assert calls == []                                    # the server isn't even asked
    monkeypatch.setenv("LOCAL_SIDE_SLOT", "1")
    assert side_slot.enabled()


def test_other_providers_and_remote_servers_are_never_asked(monkeypatch):
    monkeypatch.setenv("LOCAL_SIDE_SLOT", "1")     # switched on, so it's the provider and host checks that refuse
    calls = []
    monkeypatch.setattr(side_slot, "_get", lambda url: calls.append(url) or {})
    for endpoint in (SimpleNamespace(base_url="http://127.0.0.1:11434/v1", model="m", provider="ollama", local=True),
                     SimpleNamespace(base_url="http://10.0.0.5:8081/v1", model="m", provider="localai", local=True)):
        assert not side_slot.side_ready(endpoint, 16384)
    assert calls == []


# ── written in the background ────────────────────────────────────────────────────────────────────────────────────

class SideClient:
    def __init__(self, reply: ModelTurn | Exception, gate: threading.Event | None = None, hold: float = 5) -> None:
        self.reply, self.gate, self.slot, self.calls, self.closed = reply, gate, None, [], False
        self.hold = hold                                         # the longest the gate holds the call

    def stream_turn(self, messages, **kw):
        self.calls.append((self.slot, messages[0]["content"]))
        if self.gate is not None:
            self.gate.wait(self.hold)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def close(self):
        self.closed = True


def _grow_until_prepared(turn: LeanTurn, messages: list[dict[str, Any]]) -> int:
    for i in range(40):
        messages += _step(i)
        turn._fit_context(messages, [])
        if turn._prepared is not None:
            return i
    raise AssertionError("no summary was prepared")


def test_the_summary_is_written_ahead_and_the_shrink_waits_for_nothing(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    events: list[dict[str, Any]] = []
    client = Client()
    turn = _turn(monkeypatch, client, events)
    side = SideClient(ModelTurn(content="Goal: build. Done: the first steps.", usage={"prompt": 900, "completion": 60, "total": 960}))
    turn._side_client = lambda: side
    messages = _start()
    started = _grow_until_prepared(turn, messages)
    turn._prepared["thread"].join(5)
    for i in range(started + 1, started + 6):
        messages += _step(i)
        turn._fit_context(messages, [])
        if turn.compactions:
            break

    assert client.calls == []                                             # the turn never waited for a summary
    assert side.calls and side.calls[0][0] == side_slot.SIDE_SLOT and side.closed
    compacted = [e for e in events if e["type"] == "context_compacted"]
    assert compacted and compacted[0].get("background") is True
    assert "Done: the first steps." in messages[1]["content"]
    assert any(e["type"] == "side_usage" and e["kind"] == "compaction" for e in events)


def test_a_background_summary_that_fails_hands_over_to_the_foreground_once(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    events: list[dict[str, Any]] = []
    client = Client([ModelTurn(content="Goal: build. Written in the foreground.")])
    turn = _turn(monkeypatch, client, events)
    turn._side_client = lambda: SideClient(RuntimeError("slot 1 refused"))
    messages = _start()
    started = _grow_until_prepared(turn, messages)
    turn._prepared["thread"].join(5)
    for i in range(started + 1, started + 6):
        messages += _step(i)
        turn._fit_context(messages, [])
        if turn.compactions:
            break

    assert len(client.calls) == 1 and "Written in the foreground." in messages[1]["content"]
    assert any(e["type"] == "side_summary_failed" for e in events)
    assert turn._prepare_off and turn._prepared is None


def test_a_summary_of_steps_the_context_no_longer_holds_is_not_used(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    client = Client([ModelTurn(content="Goal: build. Foreground summary.")])
    turn = _turn(monkeypatch, client)
    turn._side_client = lambda: SideClient(ModelTurn(content="Background summary of old steps."))
    messages = _start()
    _grow_until_prepared(turn, messages)
    turn._prepared["thread"].join(5)
    turn.compactions += 1                       # something else compacted the turn meanwhile
    messages += _step(90) + _step(91) + _step(92)
    turn._fit_context(messages, [])
    assert "Background summary" not in messages[1]["content"]


def test_a_turn_that_ends_cancels_its_unfinished_summary(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    gate = threading.Event()
    side = SideClient(ModelTurn(content="late"), gate)
    turn = _turn(monkeypatch, Client())
    turn._side_client = lambda: side
    _grow_until_prepared(turn, _start())
    job = turn._prepared
    gate.set()
    turn._drop_prepared()
    assert job["cancel"].is_set() and turn._prepared is None


def test_a_side_call_does_not_wait_for_the_conversations_call():
    endpoint = SimpleNamespace(base_url="http://127.0.0.1:8081/v1", local=True)
    holding, release = threading.Event(), threading.Event()

    def conversation():
        with admission.inference(endpoint):
            holding.set()
            release.wait(5)

    thread = threading.Thread(target=conversation)
    thread.start()
    holding.wait(5)
    began = time.time()
    with admission.side_slot(), admission.inference(endpoint, wait=False):
        waited = time.time() - began
    release.set()
    thread.join(5)
    assert waited < 1.0
    with pytest.raises(InterruptedError):     # without the side lane the same call would have to wait
        holding.clear()
        release.clear()
        thread = threading.Thread(target=conversation)
        thread.start()
        holding.wait(5)
        try:
            with admission.inference(endpoint, wait=False):
                pass
        finally:
            release.set()
            thread.join(5)


# ── session s12 review of dec4ba1: Stop, and the guards no test caught (mutations M2, M3, M5, M13) ──────────────

def _wait_for_prepared(turn, messages, started, stop_after=None):
    """Steps until the turn takes its prepared summary; the side call is held until the test lets it go. With
    ``stop_after``, Stop is pressed that many seconds into each step's context check (cancelled if the check ends
    first), so it arrives while the turn waits. Returns the job and whether its side call was still running when the
    wait ended: a wait that ends early leaves it running."""
    job = turn._prepared
    for i in range(started + 1, started + 12):
        messages += _step(i)
        timer = threading.Timer(stop_after, turn.cancel.set) if stop_after is not None else None
        if timer:
            timer.start()
        turn._fit_context(messages, [])
        if timer:
            timer.cancel()
        if turn._prepared is None:
            return job, job["thread"].is_alive()
    return job, None


def test_stop_is_heard_while_the_turn_waits_for_a_background_summary(monkeypatch):
    # Review round 2: Stop must end the wait itself, not only be checked before it. The side call is held (up to 5 s);
    # Stop comes 0.3 s into the waiting step. Before the fix the wait ran to the end of the side call.
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    events: list[dict[str, Any]] = []
    client = Client()
    turn = _turn(monkeypatch, client, events)
    gate = threading.Event()
    turn._side_client = lambda: SideClient(ModelTurn(content="late summary"), gate, hold=60)   # released in finally
    messages = _start()
    started = _grow_until_prepared(turn, messages)
    asked = len(client.calls)
    try:
        job, still_running = _wait_for_prepared(turn, messages, started, stop_after=0.3)
    finally:
        gate.set()
    assert still_running is True                                # the wait ended before the side call did
    assert job["cancel"].is_set() and job["error"] == "stopped"
    assert len(client.calls) == asked                           # and no summary is written in the foreground instead
    assert not any(e["type"] == "side_summary_failed" for e in events)
    assert not any(e["type"] == "context_compacted" and e.get("background") for e in events)


def test_the_wait_for_a_background_summary_has_a_limit(monkeypatch):
    # Review round 2: without the deadline a hung side call would hold the turn until the request timeout.
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    monkeypatch.setattr(loop_module, "PREPARED_WAIT_SECONDS", 0.3)
    events: list[dict[str, Any]] = []
    turn = _turn(monkeypatch, Client([ModelTurn(content="Goal: build. Foreground summary.")]), events)
    gate = threading.Event()
    turn._side_client = lambda: SideClient(ModelTurn(content="late summary"), gate, hold=60)   # released in finally
    messages = _start()
    started = _grow_until_prepared(turn, messages)
    try:
        job, still_running = _wait_for_prepared(turn, messages, started)
    finally:
        gate.set()
    assert still_running is True and job["cancel"].is_set() and job["error"] == "not ready in time"
    assert any(e["type"] == "side_summary_failed" for e in events)   # a real failure, shown as one


def test_no_summary_is_prepared_after_stop(monkeypatch):
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    turn = _turn(monkeypatch, Client())
    asked: list[int] = []
    turn._side_client = lambda: asked.append(1) or SideClient(ModelTurn(content="x"))
    turn.cancel.set()
    messages = _start()
    for i in range(30):
        messages += _step(i)
        turn._fit_context(messages, [])
    assert asked == [] and turn._prepared is None


def test_a_stale_background_summary_is_never_applied(monkeypatch):
    # M2: without the compactions check the stale summary was applied, then overwritten in the same call.
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    events: list[dict[str, Any]] = []
    turn = _turn(monkeypatch, Client([ModelTurn(content="Goal: build. Foreground summary.")]), events)
    turn._side_client = lambda: SideClient(ModelTurn(content="Background summary of old steps."))
    messages = _start()
    _grow_until_prepared(turn, messages)
    turn._prepared["thread"].join(5)
    turn.compactions += 1
    messages += _step(90) + _step(91) + _step(92)
    turn._fit_context(messages, [])
    assert not any(e["type"] == "context_compacted" and e.get("background") for e in events)


def test_a_background_summary_whose_first_kept_step_is_gone_is_not_used(monkeypatch):
    # M3: without the position guard the list collapsed to system, user and an orphaned tool result.
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    events: list[dict[str, Any]] = []
    turn = _turn(monkeypatch, Client([ModelTurn(content="Goal: build. Foreground summary.")]), events)
    turn._side_client = lambda: SideClient(ModelTurn(content="Background summary of old steps."))
    messages = _start()
    started = _grow_until_prepared(turn, messages)
    turn._prepared["thread"].join(5)
    messages[:] = [dict(m) for m in messages]                  # rebuilt: the step it starts from is no longer here
    for i in range(started + 1, started + 8):
        messages += _step(i)
        turn._fit_context(messages, [])
        if turn._prepared is None:
            break
    assert not any(e["type"] == "context_compacted" and e.get("background") for e in events)
    assert messages[-2]["role"] == "assistant" and messages[-2].get("tool_calls")
    assert messages[-1]["role"] == "tool" and messages[-1]["tool_call_id"] == messages[-2]["tool_calls"][0]["id"]
    assert len(messages) > 3


@pytest.mark.parametrize("fails", [False, True])
def test_a_turn_drops_its_background_summary_when_it_ends(monkeypatch, fails):
    # M5: the only test called _drop_prepared directly; this goes through run(), ending normally or not.
    turn = _turn(monkeypatch, Client())
    job = {"cancel": threading.Event(), "thread": threading.Thread(target=lambda: None), "usage": None}
    job["thread"].start()
    turn._prepared = job

    def _run(user_message, announce=True):
        if fails:
            raise RuntimeError("the turn failed")
        return SimpleNamespace(success=True, stop_reason="done")

    monkeypatch.setattr(turn, "_run", _run)
    monkeypatch.setattr(turn, "_keep_slot", lambda result: None)
    if fails:
        with pytest.raises(RuntimeError):
            turn.run("go", announce=False)
    else:
        turn.run("go", announce=False)
    assert job["cancel"].is_set() and turn._prepared is None


def test_no_background_summary_without_a_second_slot(monkeypatch):
    # M13: with the slot check removed, summaries went to a one-slot server, where llama.cpp wraps id_slot 1 to 0.
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: False)
    asked: list[int] = []
    turn = _turn(monkeypatch, Client())
    turn._side_client = lambda: asked.append(1) or SideClient(ModelTurn(content="x"))
    messages = _start()
    for i in range(30):
        messages += _step(i)
        turn._fit_context(messages, [])
        assert turn._prepared is None
    assert asked == []
