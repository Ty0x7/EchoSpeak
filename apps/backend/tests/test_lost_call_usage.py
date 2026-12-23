"""A paid model call that is cut off, fails partway or reports no usage still counts towards the owner's limit.

The loop counted a call from the usage on its finished reply. A reply cut off inside a tool call, or a stream that
broke, raises instead, so the tokens were billed and never counted: a limit could be passed without a word.
Everything here is simulated: a scripted model, and the real client over a mock transport. Nothing reaches a provider.
"""
from __future__ import annotations

import json
import threading

import httpx
import pytest

from agent.lean import loop, settings
from agent.lean.cloud_spend import CloudMeter
from agent.lean.provider import ChatClient, Endpoint, ModelTurn, ProviderError, ToolCallCutOff
from tests.test_stuck_not_budget import CLOUD, Model, call, tool, turn_for, word

USAGE = {"prompt": 9_000, "completion": 1_000}


@pytest.fixture(autouse=True)
def fixed_limits(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0.0, 0.0))
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 1_000)
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: 200_000)


# ── the loop, with a scripted model ─────────────────────────────────────
def _cut_calls(meter, last=40, endpoint=CLOUD):
    """Every second call to the model is cut off inside its tool call; the others work."""
    def script(n):
        if n % 2:
            raise ToolCallCutOff(["work"])
        return call(n, "work", n=n) if n < last else ModelTurn(content="Done.")

    model = Model(script, usage=USAGE, endpoint=endpoint)
    turn, events = turn_for(model, [tool("work", lambda a: f"new {word(a['n'])}", n=0)], cloud=meter, system_prompt="s" * 30_600)
    return model, turn, events


def test_calls_that_are_cut_off_count_towards_the_limit(monkeypatch):
    monkeypatch.setattr(loop, "CUT_CALL_RETRIES", 1_000)
    meter = CloudMeter(100_000)
    model, turn, _ = _cut_calls(meter)
    result = turn.run("Do the work")
    # Each cut call sent about 9,000 tokens and wrote its whole 1,000. Before: only half the calls were counted, and
    # the turn went on to about twice the limit.
    assert result.stop_reason == "cloud_limit" and meter.calls == model.n
    assert meter.total <= 100_000 + 1_000                                 # the last reply's output, as for any call
    assert model.n in (9, 10, 11)


def test_they_add_no_stop_where_no_limit_is_set(monkeypatch):
    monkeypatch.setattr(loop, "CUT_CALL_RETRIES", 1_000)
    meter = CloudMeter(0)
    model, turn, events = _cut_calls(meter)
    assert turn.run("Do the work").text.startswith("Done.")
    assert meter.calls == model.n == 40 and any(f"in {model.n} calls" in e.get("note", "") for e in events)
    assert not any(tokens for tokens, _calls in meter._idle.values())      # never taken for waste


def test_a_local_model_is_not_counted_and_its_work_budget_is_not_charged(monkeypatch):
    monkeypatch.setattr(loop, "CUT_CALL_RETRIES", 1_000)
    local = Endpoint("http://127.0.0.1:9/v1", "", "fixture", "localai", True)
    meter = CloudMeter(1_000)
    _model, turn, events = _cut_calls(meter, endpoint=local)
    assert turn.run("Do the work").text == "Done." and meter.calls == 0
    assert not [e for e in events if e["type"] in {"cloud_usage", "side_usage"}]
    assert turn.usage["prompt"] == 20 * 9_000                            # what was reported, and no estimate


# ── the real client over a mock transport ───────────────────────────────
def _row(delta=None, finish=None, **extra):
    return "data: " + json.dumps({"choices": [{"delta": delta or {}, "finish_reason": finish}], **extra}) + "\n\n"


HALF_CALL = _row({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "work", "arguments": '{"n": "' + "x" * 680}}]})
REPORTED = "data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 9_000, "completion_tokens": 700, "total_tokens": 9_700}}) + "\n\n"


class Dropped(httpx.SyncByteStream):
    def __init__(self, text):
        self.text = text

    def __iter__(self):
        yield self.text.encode()
        raise httpx.ReadError("connection dropped")


def _serve(monkeypatch, *replies, provider="xai", model="simulated", meter=None):
    from agent import privacy
    monkeypatch.setattr(privacy, "require", lambda *_a, **_k: None)
    asked = []

    def respond(request):
        asked.append(request)
        reply = replies[min(len(asked), len(replies)) - 1]
        if isinstance(reply, int):
            return httpx.Response(reply, text="overloaded")
        return httpx.Response(200, stream=reply) if isinstance(reply, Dropped) else httpx.Response(200, text=reply)

    client = ChatClient(Endpoint("https://simulated.invalid/v1", "k", model, provider, False))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    meter = meter or CloudMeter(0)
    turn, events = turn_for(client, [tool("work", lambda a: "built", n=0)], cloud=meter, system_prompt="s" * 30_600)
    return turn.run("Do the work"), meter, turn, events, asked


DONE = _row({"content": "Done."}, "stop") + REPORTED + "data: [DONE]\n\n"


def test_what_the_provider_reported_for_a_cut_call_is_what_counts(monkeypatch):
    _, meter, turn, events, _ = _serve(monkeypatch, HALF_CALL + _row(finish="length") + REPORTED, DONE)
    assert (meter.sent, meter.received, meter.calls) == (18_000, 1_400, 2)          # before: 9,000 and 700 in 1 call
    assert turn.usage["prompt"] == 18_000 and turn.usage["total"] == 19_400
    assert [e["estimated"] for e in events if e["type"] == "side_usage"] == [False]


def test_a_cut_call_with_no_report_is_estimated_at_its_whole_output(monkeypatch):
    _, meter, _, events, _ = _serve(monkeypatch, HALF_CALL + _row(finish="length"), DONE)
    assert meter.calls == 2 and 17_500 < meter.sent < 19_500 and meter.received == 1_700
    assert [e["estimated"] for e in events if e["type"] == "side_usage"] == [True]


def test_a_stream_that_drops_is_estimated_from_what_arrived(monkeypatch):
    result, meter, _, _, _ = _serve(monkeypatch, Dropped(_row({"content": "y" * 3_400})))
    assert not result.success and meter.calls == 1 and 8_500 < meter.sent < 10_500 and meter.received == 1_000


def test_a_reply_that_reports_no_usage_is_estimated(monkeypatch):
    _, meter, _, _, _ = _serve(monkeypatch, _row({"content": "y" * 3_400}, "stop") + "data: [DONE]\n\n")
    assert meter.calls == 1 and meter.sent > 8_500 and meter.received == 1_000


def test_a_request_the_provider_refused_costs_nothing(monkeypatch):
    _, meter, _, _, asked = _serve(monkeypatch, 503, 503, DONE)
    assert len(asked) == 3 and (meter.sent, meter.received, meter.calls) == (9_000, 700, 1)


def _events(*rows):
    return "".join("data: " + json.dumps(row) + "\n\n" for row in rows)


def test_the_claude_and_responses_streams_count_what_they_saw_before_failing(monkeypatch):
    failed = _events({"type": "message_start", "message": {"usage": {"input_tokens": 1_000, "cache_read_input_tokens": 7_000}}},
                     {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "y" * 3_400}},
                     {"type": "error", "error": {"message": "overloaded"}})
    _, meter, _, _, _ = _serve(monkeypatch, failed, provider="anthropic")
    assert (meter.sent, meter.received, meter.calls) == (8_000, 1_000, 1)
    failed = _events({"type": "response.output_text.delta", "delta": "y" * 34},
                     {"type": "response.failed", "response": {"usage": {"input_tokens": 8_000, "output_tokens": 50}}})
    _, meter, _, _, _ = _serve(monkeypatch, failed, provider="openai", model="gpt-6-simulated")
    assert (meter.sent, meter.received, meter.calls) == (8_000, 50, 1)


def test_a_failed_summary_call_counts_too():
    class Fails(Model):
        partial = None

        def stream_turn(self, messages, **kwargs):
            self.partial = {"prompt": 700, "completion": 0, "chars": 340}
            raise ProviderError(502, "stream dropped")

    meter = CloudMeter(0)
    turn, _ = turn_for(Fails(None, endpoint=CLOUD), [], cloud=meter)
    turn._history_in_messages, turn.cancel = 0, threading.Event()
    steps = [m for n in range(8) for m in ({"role": "assistant", "content": f"step {n}"},
                                           {"role": "tool", "name": "work", "content": "x" * 400})]
    assert not turn._compact_turn([{"role": "system", "content": "s"}, {"role": "user", "content": "go"}, *steps], keep_steps=3)
    assert (meter.sent, meter.received, meter.calls) == (700, 100, 1)


# ── a stream that is only an error, and one client used by several agents ────────────────────────
ERROR_ONLY = [
    pytest.param("xai", "simulated", 'data: {"error": {"message": "overloaded"}}\n\ndata: [DONE]\n\n', id="chat-completions"),
    pytest.param("anthropic", "simulated", _events({"type": "ping"}, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}), id="claude"),
    pytest.param("openai", "gpt-6-simulated", _events({"type": "error", "message": "overloaded"}), id="responses"),
    pytest.param("openai", "gpt-6-simulated", _events(
        {"type": "response.created", "response": {"status": "in_progress", "usage": None}}, {"type": "response.in_progress", "response": {}},
        {"type": "response.failed", "response": {"status": "failed", "usage": None}}), id="responses-failed"),
]


@pytest.mark.parametrize("name, model, bad", ERROR_ONLY)
def test_a_stream_that_is_only_an_error_costs_nothing(monkeypatch, name, model, bad):
    result, meter, turn, events, asked = _serve(monkeypatch, bad, provider=name, model=model, meter=CloudMeter(30_000))
    # Before: the whole conversation, about 9,000 tokens, was counted on each of the three tries.
    assert len(asked) == 3 and not result.success and result.stop_reason != "cloud_limit"
    assert (meter.calls, meter.total, turn.usage["total"]) == (0, 0, 0)
    assert not [e for e in events if e["type"] == "side_usage"]


@pytest.mark.parametrize("name, model, bad", [
    ("xai", "simulated", _row({"content": "y" * 340}) + 'data: {"error": {"message": "overloaded"}}\n\n'),
    ("xai", "simulated", 'data: {"error": {"message": "slow down"}}\n\n' + _row({"content": "y" * 340})),
    ("anthropic", "simulated", _events({"type": "message_start", "message": {"usage": {"input_tokens": 9_000}}},
                                       {"type": "error", "error": {"message": "Overloaded"}})),
    ("openai", "gpt-6-simulated", _events({"type": "response.output_text.delta", "delta": "y" * 340}, {"type": "error", "message": "overloaded"}))])
def test_an_error_after_the_reply_began_still_counts(monkeypatch, name, model, bad):
    _, meter, _, _, asked = _serve(monkeypatch, bad, provider=name, model=model)
    assert meter.calls == len(asked) and meter.sent > 8_500 * len(asked)


def test_two_agents_on_one_client_each_read_the_cost_of_their_own_call(monkeypatch):
    from agent import privacy
    monkeypatch.setattr(privacy, "require", lambda *_a, **_k: None)
    began, other_done = threading.Event(), threading.Event()

    class Drops(httpx.SyncByteStream):
        def __iter__(self):
            yield _row({"content": "y" * 340}).encode()
            began.set()
            other_done.wait(5)
            raise httpx.ReadError("connection dropped")

    def respond(request):
        return httpx.Response(503, text="no") if b"second" in request.content else httpx.Response(200, stream=Drops())

    client = ChatClient(Endpoint("https://simulated.invalid/v1", "k", "simulated", "xai", False))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    cost = {}

    def ask(name):
        with pytest.raises((httpx.ReadError, ProviderError)):
            client.stream_turn([{"role": "user", "content": name}])
        cost[name] = client.partial and dict(client.partial)

    first = threading.Thread(target=ask, args=("first",))
    first.start()
    assert began.wait(5)
    second = threading.Thread(target=ask, args=("second",))
    second.start()
    second.join(5)
    other_done.set()
    first.join(5)
    # Before: the second call wiped what the first had received, so the first was never counted.
    assert cost == {"first": {"prompt": 0, "completion": 0, "chars": 340}, "second": None}


def test_the_count_says_when_part_of_it_is_an_estimate(monkeypatch):
    _, _, _, events, _ = _serve(monkeypatch, HALF_CALL + _row(finish="length"), DONE)
    assert any("in 2 calls, partly estimated." in e.get("note", "") for e in events)
    _, _, _, events, _ = _serve(monkeypatch, HALF_CALL + _row(finish="length") + REPORTED, DONE)
    assert any("in 2 calls." in e.get("note", "") for e in events) and "estimated" not in str([e.get("note") for e in events])


# ── Gemini Live, and a call that is refused before it is made ───────────
def _live(monkeypatch, *packets):
    import websockets.sync.client
    from agent import privacy
    monkeypatch.setattr(privacy, "require", lambda *_a, **_k: None)
    asked = []

    class Socket:
        def __init__(self, *_a, **_k):
            asked.append(self)
            self.rows = [{"setupComplete": {}}, *packets, {"error": {"code": 500, "message": "boom"}}]

        def send(self, *_a):
            pass

        def recv(self, timeout=None):
            return json.dumps(self.rows.pop(0))

        def close(self):
            pass

    monkeypatch.setattr(websockets.sync.client, "connect", Socket)
    client = ChatClient(Endpoint("https://simulated.invalid/v1", "k", "gemini-live-simulated", "gemini", False))
    meter = CloudMeter(0)
    turn, _ = turn_for(client, [], cloud=meter, system_prompt="s" * 30_600)
    turn.run("Do the work")
    return meter, len(asked)


@pytest.mark.parametrize("server, received", [
    ({"outputTranscription": {"text": "y" * 340}}, 100),
    ({"modelTurn": {"parts": [{"text": "y" * 340}]}}, 100),
    ({"modelTurn": {"parts": [{"text": "y" * 340, "thought": True}]}}, 100),
    ({"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm", "data": "AAAA"}}]}}, 0)], ids=["transcript", "text", "thought", "audio"])
def test_a_live_reply_that_began_and_then_failed_counts(monkeypatch, server, received):
    meter, asked = _live(monkeypatch, {"serverContent": server})
    assert meter.calls == asked >= 1 and meter.sent > 8_500 * asked and meter.received == received * asked


def test_a_live_session_that_only_answers_with_an_error_costs_nothing(monkeypatch):
    meter, asked = _live(monkeypatch)
    assert asked >= 1 and (meter.calls, meter.total) == (0, 0)


class _Work:
    """A work budget that refuses every model call once `spent` is set."""
    spent = False

    def check(self, _context):
        if self.spent:
            raise PermissionError("Work budget exhausted")

    def account(self, *_a):
        pass


def _after_one_paid_call(monkeypatch, *replies):
    """A turn whose last call cost 9,000 tokens in and 700 out, and whose budget is then used up."""
    from types import SimpleNamespace
    _, meter, turn, events, asked = _serve(monkeypatch, *replies)
    assert (meter.sent, meter.received, meter.calls) == (9_000, 700, 1)
    turn.work_context = SimpleNamespace(coordinator=_Work())
    turn._history_in_messages, turn.cancel = 0, threading.Event()
    return turn, meter, events, asked


STEPS = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}, *(
    m for n in range(8) for m in ({"role": "assistant", "content": f"step {n}"}, {"role": "tool", "name": "work", "content": "x" * 400}))]


def test_a_summary_that_is_refused_before_it_is_sent_costs_nothing(monkeypatch):
    turn, meter, events, asked = _after_one_paid_call(monkeypatch, DONE)
    turn.work_context.coordinator.spent = True
    assert not turn._compact_turn([dict(m) for m in STEPS], keep_steps=3)
    # Before: the cost of the call before it was still there, and was counted a second time.
    assert len(asked) == 1 and (meter.sent, meter.received, meter.calls) == (9_000, 700, 1)
    assert not [e for e in events if e["type"] == "side_usage"]


def test_a_summary_that_was_sent_counts_its_own_cost_once(monkeypatch):
    turn, meter, _, asked = _after_one_paid_call(monkeypatch, DONE, Dropped(_row({"content": "y" * 340})), DONE)
    assert not turn._compact_turn([dict(m) for m in STEPS], keep_steps=3)
    assert len(asked) == 2 and meter.calls == 2 and meter.received == 700 + 100 and 9_000 < meter.sent < 11_000
    turn._compact_failures = 0
    assert turn._compact_turn([dict(m) for m in STEPS], keep_steps=3)
    assert len(asked) == 3 and meter.calls == 3 and meter.received == 700 + 100 + 700


def test_a_step_that_is_refused_before_it_is_sent_costs_nothing(monkeypatch):
    turn, meter, _, asked = _after_one_paid_call(monkeypatch, DONE)
    work = turn.work_context.coordinator
    checks = []

    def check(_context):                    # the loop's own check passes; the one inside the call refuses
        checks.append(1)
        if len(checks) > 1:
            raise PermissionError("Work budget exhausted")

    work.check = check
    with pytest.raises(PermissionError):
        turn._call_model([{"role": "user", "content": "go"}], [], 2)
    assert len(asked) == 1 and (meter.sent, meter.received, meter.calls) == (9_000, 700, 1)
