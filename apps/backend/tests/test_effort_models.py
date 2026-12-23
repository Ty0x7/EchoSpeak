"""Each cloud model is sent only an effort it accepts, and one agent's effort never reaches another agent's call.

Which model takes which value comes from the providers' own pages (read 22 December 2026), not from the names:
https://platform.claude.com/docs/en/build-with-claude/effort
https://developers.openai.com/api/docs/guides/reasoning and the page of each model under /api/docs/models/
Scripted requests over a mock transport; nothing reaches a provider.
"""
from __future__ import annotations

import json
import threading

import httpx
import pytest

from agent import privacy
from agent.lean import settings
from agent.lean.provider import ChatClient, Endpoint, reasoning_effort_for, thinking_controls
from agent.model_adapters import resolve_reasoning_effort
from tests.test_stuck_not_budget import turn_for

FIVE_LEVELS = ["claude-fable-5-2", "claude-mythos-5-2", "claude-fable-5-1", "claude-mythos-5-1", "claude-fable-5", "claude-mythos-5",
               "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-6", "claude-sonnet-5-5", "claude-sonnet-5",
               "claude-haiku-5-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-5-6-20261201"]
NO_XHIGH = ["claude-mythos-preview", "claude-opus-4-6", "claude-sonnet-4-6"]
THREE_LEVELS = ["claude-opus-4-5", "claude-opus-4-5-20251101"]
CAN_STOP = ["gpt-5.1", "gpt-5.2", "gpt-5.4", "gpt-5.4-mini", "gpt-5.4-nano", "gpt-5.5", "gpt-5.5-2026-04-23", "gpt-5.6", "gpt-5.6-sol",
            "gpt-5.6-luna", "gpt-5.6-terra", "gpt-6-sol", "gpt-6-luna", "gpt-6.1-terra"]
ALWAYS_THINK = ["o3", "o4-mini", "gpt-5", "gpt-5-mini", "gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.3-astra"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(privacy, "require", lambda *_a, **_k: None)
    monkeypatch.setattr(settings, "max_output_tokens", lambda endpoint=None: 1_000)
    monkeypatch.setattr(settings, "context_tokens", lambda endpoint=None: 200_000)


def _endpoint(provider, model):
    return Endpoint("https://simulated.invalid/v1", "k", model, provider, False)


REPLY = {"/v1/messages": [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
                          {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}, {"type": "message_stop"}],
         "/v1/responses": [{"type": "response.output_text.delta", "delta": "Hi"},
                           {"type": "response.completed", "response": {"status": "completed", "output": []}}],
         "/v1/chat/completions": [{"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}]}


def _client(provider, model, effort="", respond=None):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        answer = respond(sent[-1]) if respond else None
        return answer or httpx.Response(200, text="".join(f"data: {json.dumps(row)}\n\n" for row in REPLY[request.url.path]))

    client = ChatClient(_endpoint(provider, model), reasoning_effort=effort)
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(handle))
    return client, sent


def _effort(body):
    return (body.get("output_config") or body.get("reasoning") or {"effort": body.get("reasoning_effort")})["effort"]


# ── Claude ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("models, extra_high, most", [(FIVE_LEVELS, "xhigh", "max"), (NO_XHIGH, "high", "max"), (THREE_LEVELS, "high", "high")])
def test_every_claude_model_with_effort_gets_the_chosen_one(models, extra_high, most):
    for model in models:
        endpoint = _endpoint("anthropic", model)
        sent = {effort: reasoning_effort_for(endpoint, True, effort) for effort in ("low", "medium", "high", "extra_high", "max", "ultra")}
        assert sent == {"low": "low", "medium": "medium", "high": "high", "extra_high": extra_high, "max": most, "ultra": most}, model
        assert reasoning_effort_for(endpoint, False, "max") == "low"
        controls = thinking_controls("anthropic", model, False)
        assert controls["supported"] and controls["effort"] and not controls["toggle"]
        assert resolve_reasoning_effort("max", "anthropic", model)["reasoning_effort"] == most
        assert resolve_reasoning_effort("extra_high", "anthropic", model)["reasoning_effort"] == extra_high


@pytest.mark.parametrize("model", ["claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-1", "claude-opus-5-9", "claude-unknown"])
def test_a_claude_model_without_documented_effort_is_sent_none_at_all(model):
    client, sent = _client("anthropic", model, "high")
    client.stream_turn([{"role": "user", "content": "Hi"}])
    assert reasoning_effort_for(client.endpoint, True, "high") == "" and "output_config" not in sent[0]


# ── OpenAI ──────────────────────────────────────────────────────────────
def test_openai_models_are_known_to_think_always_or_not():
    for model in CAN_STOP + ALWAYS_THINK:
        can = model in CAN_STOP
        assert thinking_controls("openai", model, False)["toggle"] is can, model
        assert reasoning_effort_for(_endpoint("openai", model), False, "high") == ("none" if can else "low"), model
        assert resolve_reasoning_effort("high", "openai", model)["supports_disable"] is can, model


# ── what is on the wire when the loop asks for a call without thinking ──────────
@pytest.mark.parametrize("provider, model, expected", [
    *[("anthropic", m, "low") for m in ("claude-opus-5-6", "claude-sonnet-5-5", "claude-opus-4-6")],
    *[("openai", m, "low") for m in ALWAYS_THINK], *[("openai", m, "none") for m in CAN_STOP],
    ("gemini", "gemini-3.5-flash", "low"), ("gemini", "gemini-2.5-flash", "none")])
def test_a_call_without_thinking_uses_an_effort_the_model_accepts(provider, model, expected):
    client, sent = _client(provider, model, "medium")
    client.reasoning_effort = "none"                # as the loop does for a retry, the rest of an answer or a summary
    client.stream_turn([{"role": "user", "content": "Hi"}])
    assert [_effort(body) for body in sent] == [expected]


def test_an_unknown_model_that_refuses_an_effort_is_asked_again_without_it():
    client, sent = _client("openai", "gpt-5.9-new", "medium", lambda body: httpx.Response(
        400, text="Unsupported value: reasoning_effort") if "reasoning_effort" in body else None)
    assert client.stream_turn([{"role": "user", "content": "Hi"}]).content == "Hi"
    assert ["reasoning_effort" in body for body in sent] == [True, False]


@pytest.mark.parametrize("local", [False, True], ids=["unknown cloud model", "local model"])
def test_a_refused_effort_is_remembered_by_every_agent_on_the_client(local):
    client, sent = _client("openai", "gpt-5.9-new", "medium", lambda body: httpx.Response(
        400, text="Unsupported value: reasoning_effort") if "reasoning_effort" in body else None)
    if local:
        client.endpoint = Endpoint("http://127.0.0.1:9/v1", "", "deepseek-r1", "lmstudio", True)

    def ask(effort=""):
        def run():
            if effort:
                client.reasoning_effort = effort
            assert client.stream_turn([{"role": "user", "content": "Hi"}]).content == "Hi"
        agent = threading.Thread(target=run)
        agent.start()
        agent.join(5)

    for _ in range(3):
        ask()
    assert ["reasoning_effort" in body for body in sent] == [True, False, False, False]
    # A different value may still be accepted: it is tried once, and remembered the same way.
    ask("high"), ask("high")
    assert [body.get("reasoning_effort") for body in sent[4:]] == ["high", None, None]
    # Another model on the same client has refused nothing.
    client.endpoint = _endpoint("openai", "gpt-5.5")
    assert client.reasoning_effort == "medium"


def test_a_local_model_is_still_asked_to_stop_thinking():
    client = ChatClient(Endpoint("http://127.0.0.1:9/v1", "", "deepseek-r1", "lmstudio", True), reasoning_effort="medium")
    client.reasoning_effort = "none"
    assert client.reasoning_effort == "none"


# ── agents answering side by side share one client ──────────────────────
def test_one_agents_call_without_thinking_leaves_the_other_agents_effort_alone():
    first_asked, second_asked = threading.Event(), threading.Event()

    def respond(body):
        if "FIRST" in json.dumps(body["messages"]):
            first_asked.set()
            second_asked.wait(5)            # the first agent's call is still running when the second one's goes out
        else:
            second_asked.set()

    client, sent = _client("openai", "gpt-5.5", "high", respond)
    first, _ = turn_for(client, [])
    second, _ = turn_for(client, [])
    first._no_think_next = True             # a retry, or the rest of a cut-off answer
    running = threading.Thread(target=first.run, args=("FIRST",))
    running.start()
    assert first_asked.wait(5)
    other = threading.Thread(target=second.run, args=("SECOND",))
    other.start()
    other.join(5)
    running.join(5)
    efforts = {"FIRST" if "FIRST" in json.dumps(body["messages"]) else "SECOND": _effort(body) for body in sent}
    assert efforts == {"FIRST": "none", "SECOND": "high"}
    assert client.reasoning_effort == "high"
