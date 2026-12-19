"""Offline regression coverage for cloud catalogs, credentials and native streams."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from config import config, ModelProvider
from agent import cloud_providers as cloud
from agent.lean.provider import ChatClient, Endpoint, resolve_endpoint, ProviderError


@pytest.mark.parametrize("provider", cloud.CLOUD_PROVIDERS)
def test_catalog_uses_provider_auth_and_lists_all_models(monkeypatch, provider):
    key = "test-key"
    seen = []
    def handle(request):
        seen.append(request)
        assert key not in str(request.url)
        if provider == "gemini":
            assert request.headers["x-goog-api-key"] == key
            return httpx.Response(200, json={"models": [{"name": "models/gemini-3.8-live", "supportedGenerationMethods": ["bidiGenerateContent"]}, {"name": "models/embedding-test", "supportedGenerationMethods": ["embedContent"]}]})
        if provider == "anthropic":
            assert request.headers["x-api-key"] == key
            assert request.headers["anthropic-version"] == "2023-06-01"
            return httpx.Response(200, json={"data": [{"id": "claude-test"}], "has_more": False})
        assert request.headers["authorization"] == f"Bearer {key}"
        return httpx.Response(200, json={"data": [{"id": "gpt-test" if provider == "openai" else "grok-test"}, {"id": "image-test"}]})
    real_client = httpx.Client
    monkeypatch.setattr(cloud.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw))
    result = cloud.list_cloud_models(provider, key)
    assert result["reachable"] and result["models"]
    assert len(result["catalog"]) == (1 if provider == "anthropic" else 2)
    assert "embedding-test" not in result["models"]
    assert "image-test" not in result["models"]


def test_specialized_live_and_media_models_are_not_general_chat_candidates():
    for provider, model in [("openai", "gpt-live-1"), ("gemini", "gemini-3.5-transcribe"),
                            ("gemini", "gemini-3.5-live-translate-preview"), ("gemini", "gemini-omni-1.1-flash")]:
        entry = cloud._model_entry(provider, {"id": model, "supportedGenerationMethods": ["generateContent", "bidiGenerateContent"]})
        assert not entry["chat"] and cloud.chat_model_issue(provider, model)
    assert cloud._model_entry("gemini", {"id": "gemini-3.8-live", "supportedGenerationMethods": ["bidiGenerateContent"]})["chat"]


@pytest.mark.parametrize("provider", ["gemini", "anthropic"])
def test_paginated_catalog(monkeypatch, provider):
    def handle(request):
        second = "pageToken" in request.url.params or "after_id" in request.url.params
        if provider == "gemini":
            return httpx.Response(200, json={"models": [{"name": f"models/gemini-{2 if second else 1}", "supportedGenerationMethods": ["generateContent"]}], **({} if second else {"nextPageToken": "p2"})})
        return httpx.Response(200, json={"data": [{"id": f"claude-{2 if second else 1}"}], "has_more": not second, "last_id": "claude-1"})
    real_client = httpx.Client
    monkeypatch.setattr(cloud.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw))
    assert len(cloud.list_cloud_models(provider, "test-key")["models"]) == 2


def test_keys_round_trip_through_secure_store_and_masking(tmp_path, monkeypatch):
    import config as module
    from api.routes.settings import _sanitize_incoming_settings
    monkeypatch.setattr(module, "SETTINGS_PATH", tmp_path / "settings.json")
    # Test the existing secret broker path, with an isolated durable root from conftest.
    patch = _sanitize_incoming_settings({"anthropic": {"api_key": " test-claude ", "model": " claude-custom "}, "xai": {"api_key": "test-grok", "model": "grok-custom"}, "default_cloud_provider": "xai"})
    module.write_runtime_override_payload(patch)
    stored = json.loads(module.SETTINGS_PATH.read_text())
    assert "test-claude" not in json.dumps(stored) and "test-grok" not in json.dumps(stored)
    restored = module.read_runtime_override_payload(include_secrets=True)
    assert restored["anthropic"]["api_key"] == "test-claude"
    assert restored["xai"]["api_key"] == "test-grok"
    assert _sanitize_incoming_settings({"xai": {"api_key": "***"}})["xai"] == {}
    instance = module.Config()
    assert instance.xai.model == "grok-custom" and instance.default_cloud_provider == "xai"
    assert instance.to_public_dict()["xai"]["api_key"] == "***"


def _http_client(provider, packets, handle=None):
    client = ChatClient(Endpoint(cloud.BASE_URLS[provider], "test-key", "model-test", provider, False))
    client._http.close()
    def respond(request):
        if handle:
            handle(request)
        return httpx.Response(200, text="\n".join("data: " + json.dumps(p) + "\n" for p in packets))
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    return client


def test_responses_stateless_tool_roundtrip_and_account_affinity():
    from agent.lean.responses_stream import response_input
    from agent.lean.provider import reasoning_effort_for, thinking_controls
    seen = []
    output = [
        {"type": "reasoning", "id": "rs_fixture", "summary": [], "encrypted_content": "opaque-fixture"},
        {"type": "function_call", "id": "fc_fixture", "call_id": "call_fixture", "name": "read_file", "arguments": '{"path":"README.md"}'},
    ]
    def handle(request):
        body = json.loads(request.content)
        seen.append(body)
        assert request.url.path == "/v1/responses"
        assert body["store"] is False and "previous_response_id" not in body
        assert "temperature" not in body and "max_tokens" not in body
        assert body["reasoning"] == {"effort": "max"}
        assert body["tools"][0]["strict"] is False
        packets = [
            {"type": "response.function_call_arguments.delta", "output_index": 1, "item_id": "fc_fixture", "delta": '{"path":'},
            {"type": "response.completed", "response": {"status": "completed", "output": output,
                                                        "usage": {"input_tokens": 30, "output_tokens": 10}}},
        ]
        return httpx.Response(200, text="\n".join("data: " + json.dumps(p) + "\n" for p in packets))
    endpoint = Endpoint(cloud.BASE_URLS["openai"], "test-key", "gpt-6.1-sol", "openai", False)
    client = ChatClient(endpoint, reasoning_effort=reasoning_effort_for(endpoint, True, "ultra"))
    client._http.close()
    client._http = httpx.Client(base_url=endpoint.base_url, transport=httpx.MockTransport(handle))
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object", "properties": {}}}}]
    messages = [{"role": "system", "content": "Echo permissions apply"}, {"role": "user", "content": "Read"}]
    try:
        turn = client.stream_turn(messages, tools=tools, temperature=0.2)
        assert turn.tool_calls[0].id == "call_fixture" and turn.usage["total"] == 40
        messages.extend([
            {"role": "assistant", "content": "", "provider_state": turn.provider_state,
             "tool_calls": [{"id": "call_fixture", "function": {"name": "read_file", "arguments": output[1]["arguments"]}}]},
            {"role": "tool", "tool_call_id": "call_fixture", "content": "fixture content"},
        ])
        client.stream_turn(messages, tools=tools)
        assert seen[1]["input"][2:4] == output
        assert seen[1]["input"][4] == {"type": "function_call_output", "call_id": "call_fixture", "output": "fixture content"}
        for changed in [Endpoint(endpoint.base_url, "other-account", endpoint.model, "openai", False),
                        Endpoint(endpoint.base_url, endpoint.api_key, "gpt-6-luna", "openai", False)]:
            serialized = json.dumps(response_input(messages, changed))
            assert "opaque-fixture" not in serialized and "function_call_output" in serialized
        assert cloud._model_entry("openai", {"id": endpoint.model})["transport"] == "responses"
        assert not thinking_controls("openai", endpoint.model, False)["toggle"]
        assert thinking_controls("openai", "gpt-6-luna", False)["toggle"]
        assert thinking_controls("gemini", "gemini-4-argon", False)["supported"]
        assert not thinking_controls("gemini", "gemini-4-argon", False)["toggle"]
    finally:
        client.close()


@pytest.mark.parametrize("final", [None, {"status": "incomplete", "output": [{"type": "function_call"}]}])
def test_responses_never_returns_partial_tool_calls(final):
    client = _http_client("openai", [
        {"type": "response.function_call_arguments.delta", "item_id": "fc", "output_index": 0, "delta": "{}"},
        *([{"type": "response.incomplete", "response": final}] if final else []),
    ])
    client.endpoint.model = "gpt-6-astra"
    try:
        with pytest.raises(ProviderError, match="no tool calls"):
            client.stream_turn([{"role": "user", "content": "test"}])
    finally:
        client.close()


def test_responses_text_images_usage_and_internal_state_do_not_leak_to_chat():
    from agent.lean.responses_stream import response_input
    endpoint = Endpoint(cloud.BASE_URLS["openai"], "test-key", "gpt-6-astra", "openai", False)
    adapted = response_input([{"role": "user", "content": [{"type": "text", "text": "look"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}]}], endpoint)
    assert adapted[0]["content"][1]["type"] == "input_image"
    deltas = []
    client = _http_client("openai", [{"type": "response.output_text.delta", "delta": "Hello"},
        {"type": "response.completed", "response": {"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hello", "annotations": []}]}]}}])
    client.endpoint.model = endpoint.model
    try:
        turn = client.stream_turn([{"role": "user", "content": "test"}], on_content=deltas.append)
        assert turn.content == "Hello" and deltas == ["Hello"] and turn.finish_reason == "stop"
    finally:
        client.close()
    def check(request):
        assert "provider_state" not in request.content.decode() and "opaque-fixture" not in request.content.decode()
    legacy = _http_client("openai", [{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}], check)
    try:
        legacy.stream_turn([{"role": "assistant", "content": "hello", "provider_state": {"items": ["opaque-fixture"]}}])
    finally:
        legacy.close()


def test_claude_native_stream_and_tool_history():
    from agent.lean.cloud_streams import anthropic_messages
    def handle(request):
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "test-key"
        body = json.loads(request.content)
        assert body["system"] == "Be helpful"
        assert body["messages"][0]["role"] == "user"
    packets = [{"type": "message_start", "message": {"usage": {"input_tokens": 10}}}, {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}, {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}}, {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "c1", "name": "web_search", "input": {}}}, {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"query":"Echo"}'}}, {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 4}}, {"type": "message_stop"}]
    client = _http_client("anthropic", packets, handle)
    messages = [{"role": "system", "content": "Be helpful"}, {"role": "user", "content": "Search"}]
    try:
        result = client.stream_turn(messages)
        assert result.content == "Hello" and result.tool_calls[0].name == "web_search"
        assert result.usage["total"] == 14
        _, history = anthropic_messages(messages + [{"role": "assistant", "provider_blocks": result.provider_blocks}, {"role": "tool", "tool_call_id": "c1", "content": "found"}])
        assert history[-1]["content"][0]["tool_use_id"] == "c1"
    finally:
        client.close()


def test_openai_reasoning_tokens():
    def handle(request):
        body = json.loads(request.content)
        assert "max_tokens" not in body and body["max_completion_tokens"] > 0
        assert "temperature" not in body
    client = _http_client("openai", [{"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}], handle)
    client.endpoint.model = "gpt-5.2"
    try:
        assert client.stream_turn([{"role": "user", "content": "hi"}], temperature=.1).content == "Hi"
    finally:
        client.close()


def test_claude_effort_uses_output_config_and_catalog_retains_reported_limits():
    from agent.lean.provider import reasoning_effort_for, thinking_controls
    def check(request):
        body = json.loads(request.content)
        assert body["output_config"] == {"effort": "xhigh"}
        assert "reasoning_effort" not in body and "thinking" not in body
    client = _http_client("anthropic", [{"type": "message_stop"}], check)
    client.endpoint.model = "claude-sonnet-5-5"
    client.reasoning_effort = reasoning_effort_for(client.endpoint, True, "extra_high")
    try:
        client.stream_turn([{"role": "user", "content": "fixture"}])
        assert thinking_controls("anthropic", client.endpoint.model, False)["effort"]
        assert not thinking_controls("anthropic", "claude-unknown", False)["supported"]
    finally:
        client.close()
    entry = cloud._model_entry("gemini", {"name": "models/gemini-4-argon", "supportedGenerationMethods": ["generateContent"],
                                        "inputTokenLimit": 1048576, "outputTokenLimit": 65536})
    assert entry["context_limit"] == 1048576 and entry["output_limit"] == 65536 and entry["validated"] is False


def test_claude_unbound_thinking_block_retries_once_with_drop_block():
    seen = []
    error = {"type": "error", "error": {"type": "invalid_request_error", "message":
             "messages.25.content.0: Invalid `signature` in `thinking` block. The block is bound to a different conversation."}}
    def respond(request):
        seen.append((json.loads(request.content), request.headers.get("anthropic-beta", "")))
        if len(seen) == 1:
            return httpx.Response(400, json=error)
        return httpx.Response(200, text="data: " + json.dumps({"type": "message_stop"}) + "\n")
    client = _http_client("anthropic", [])
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    client.endpoint.model = "claude-opus-5-5"
    try:
        client.stream_turn([{"role": "user", "content": "fixture"}])
        assert len(seen) == 2 and "thinking" not in seen[0][0]
        assert seen[1][0]["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
        assert "thinking-binding-controls-2026-08-01" in seen[1][1]
        # The setting isn't stored server-side, so later requests on this client keep sending it.
        client.stream_turn([{"role": "user", "content": "again"}])
        assert len(seen) == 3 and "block_binding" in seen[2][0]["thinking"]
    finally:
        client.close()


def test_claude_other_400s_are_not_retried():
    calls = []
    def respond(request):
        calls.append(1)
        return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens too large"}})
    client = _http_client("anthropic", [])
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(Exception):
            client.stream_turn([{"role": "user", "content": "fixture"}])
        assert len(calls) == 1
    finally:
        client.close()


def test_gemini_tool_signature():
    client = _http_client("gemini", [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "search", "arguments": "{}"}, "extra_content": {"google": {"thought_signature": "sig"}}}]}, "finish_reason": "tool_calls"}]}])
    try:
        assert client.stream_turn([]).tool_calls[0].extra_content["google"]["thought_signature"] == "sig"
    finally:
        client.close()


def test_opt_in_local_reasoning_history_is_bound_to_the_exact_endpoint(monkeypatch):
    from agent.lean.provider import _chat_history
    monkeypatch.setattr(config, "model_capability_profiles", {"lmstudio:fixture-reasoner": {"reasoning_history": "reasoning_content"}})
    seen = []
    client = ChatClient(Endpoint("http://localhost:1234/v1", "not-needed", "fixture-reasoner", "lmstudio", True))
    client._http.close()
    packets = [{"choices": [{"delta": {"reasoning_content": "retained fixture", "tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": "lookup", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}]
    def handle(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="\n".join("data: " + json.dumps(p) + "\n" for p in packets))
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(handle))
    messages = [{"role": "user", "content": "fixture"}]
    try:
        turn = client.stream_turn(messages)
        messages.extend([{"role": "assistant", "content": "", "provider_state": turn.provider_state,
                          "tool_calls": [{"id": "c1", "function": {"name": "lookup", "arguments": "{}"}}]},
                         {"role": "tool", "tool_call_id": "c1", "content": "OK"}])
        client.stream_turn(messages)
        assert seen[1]["messages"][1]["reasoning_content"] == "retained fixture"
        assert "provider_state" not in json.dumps(seen)
        changed = Endpoint("http://localhost:9999/v1", "not-needed", "fixture-reasoner", "lmstudio", True)
        assert "retained fixture" not in json.dumps(_chat_history(messages, changed))
        monkeypatch.setattr(config, "model_capability_profiles", {})
        assert "retained fixture" not in json.dumps(_chat_history(messages, client.endpoint))
    finally:
        client.close()


def test_explicit_local_template_toggle_is_not_an_openai_effort_parameter(monkeypatch):
    from agent.lean.provider import thinking_controls, reasoning_effort_for
    meta = {"thinking_control": "chat_template"}
    monkeypatch.setattr(config, "model_capability_profiles", {"vllm:fixture-template": meta})
    client = ChatClient(Endpoint("http://localhost:8000/v1", "not-needed", "fixture-template", "vllm", True))
    client._http.close()
    seen = []
    def handle(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"fixture"},"finish_reason":"stop"}]}\n')
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(handle))
    try:
        controls = thinking_controls("vllm", "fixture-template", True, meta)
        assert controls["supported"] and controls["toggle"] and not controls["effort"]
        for enabled in (False, True):
            client.reasoning_effort = reasoning_effort_for(client.endpoint, enabled, "high")
            client.stream_turn([{"role": "user", "content": "fixture"}])
            assert seen[-1]["chat_template_kwargs"]["enable_thinking"] is enabled
            assert "reasoning_effort" not in seen[-1]
        assert not thinking_controls("lmstudio", "zai-org/GLM-5.3-GGUF", True)["toggle"]
        monkeypatch.setattr(config, "model_capability_profiles", {"vllm:fixture-template": {
            "thinking_supported": True, "thinking_toggle_supported": False,
            "reasoning_effort_map": {"medium": "high", "ultra": "max"}}})
        assert reasoning_effort_for(client.endpoint, True, "medium") == "high"
        assert reasoning_effort_for(client.endpoint, True, "ultra") == "max"
        assert reasoning_effort_for(client.endpoint, False, "ultra") == "low"
    finally:
        client.close()


@pytest.mark.parametrize("finish", [None, "length"])
def test_truncated_compatible_stream_does_not_return_tool_calls(finish):
    client = _http_client("gemini", [{"choices": [{"delta": {"tool_calls": [
        {"id": "c1", "index": 0, "function": {"name": "lookup", "arguments": '{"query":"partial'}}]},
        "finish_reason": finish}]}])
    try:
        with pytest.raises(ProviderError, match="no tool calls"):
            client.stream_turn([{"role": "user", "content": "fixture"}])
    finally:
        client.close()


@pytest.mark.parametrize("provider", ["gemini", "openai", "xai"])
def test_unindexed_parallel_calls_keep_ids_names_arguments_and_signatures(provider):
    packets = [
        {"choices": [{"delta": {"tool_calls": [
            {"id": "call_alpha", "function": {"name": "memory_save", "arguments": '{"fact":"OK"}'}, "extra_content": {"google": {"thought_signature": "sig"}}},
            {"id": "call_beta", "function": {"name": "sports_live", "arguments": '{"query":"OK"}'}},
        ]}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"id": "call_gamma", "function": {"name": "weather_live", "arguments": '{"location":"OK"}'}},
        ]}, "finish_reason": "tool_calls"}]},
    ]
    client = _http_client(provider, packets)
    try:
        calls = client.stream_turn([{"role": "user", "content": "Check"}]).tool_calls
        assert [(c.id, c.name, c.parsed_arguments()) for c in calls] == [
            ("call_alpha", "memory_save", ({"fact": "OK"}, "")),
            ("call_beta", "sports_live", ({"query": "OK"}, "")),
            ("call_gamma", "weather_live", ({"location": "OK"}, "")),
        ]
        assert calls[0].extra_content["google"]["thought_signature"] == "sig"
        assert calls[1].extra_content == {}
    finally:
        client.close()


def test_indexed_interleaved_fragments_and_unindexed_id_continuation():
    packets = [{"choices": [{"delta": {"tool_calls": calls}}]} for calls in [
        [{"index": 0, "id": "a", "function": {"name": "web_", "arguments": '{"query":"'}},
         {"index": 1, "id": "b", "function": {"name": "calculate", "arguments": '{"expression":"'}}],
        [{"index": 1, "function": {"arguments": '1+1"}'}},
         {"index": 0, "function": {"name": "search", "arguments": 'Echo'}}],
        [{"id": "a", "function": {"name": "web_search", "arguments": '"}'}}],
    ]]
    packets.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    client = _http_client("openai", packets)
    try:
        calls = client.stream_turn([]).tool_calls
        assert [(c.id, c.name, c.parsed_arguments()[0]) for c in calls] == [
            ("a", "web_search", {"query": "Echo"}),
            ("b", "calculate", {"expression": "1+1"}),
        ]
    finally:
        client.close()


def test_ambiguous_tool_fragment_fails_before_tool_execution():
    client = _http_client("gemini", [{"choices": [{"delta": {"tool_calls": [
        {"id": "a", "function": {"name": "first", "arguments": "{"}},
        {"id": "b", "function": {"name": "second", "arguments": "{"}},
        {"function": {"arguments": "}"}},
    ]}}]}])
    try:
        with pytest.raises(ProviderError, match="cannot safely associate"):
            client.stream_turn([])
    finally:
        client.close()


@pytest.mark.parametrize("model,expected", [("gemini-2.5-pro", "low"), ("gemini-2.5-flash", "none"), ("gemini-3.5-flash", "low")])
def test_gemini_thinking_off_respects_models_that_require_thinking(model, expected):
    from agent.lean.provider import reasoning_effort_for
    assert reasoning_effort_for(Endpoint(cloud.BASE_URLS["gemini"], "test-key", model, "gemini", False), False, "medium") == expected


def test_live_socket_is_kept_for_tool_result_then_closed(monkeypatch):
    import websockets.sync.client
    class Socket:
        def __init__(self):
            self.packets = iter([{"setupComplete": {}}, {"toolCall": {"functionCalls": [{"id": "c1", "name": "search", "args": {"q": "Echo"}}]}}, {"serverContent": {"outputTranscription": {"text": "Found it"}}}, {"serverContent": {"turnComplete": True}}])
            self.sent = []
            self.closed = False
        def send(self, message):
            self.sent.append(json.loads(message))
        def recv(self, timeout):
            return json.dumps(next(self.packets))
        def close(self):
            self.closed = True
    socket = Socket()
    monkeypatch.setattr(websockets.sync.client, "connect", lambda url, **kw: socket)
    client = ChatClient(Endpoint(cloud.BASE_URLS["gemini"], "test-key", "gemini-3.8-live", "gemini", False))
    try:
        first = client.stream_turn([{"role": "user", "content": "Search"}], tools=[{"type": "function", "function": {"name": "search", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}])
        assert first.tool_calls[0].id == "c1" and not socket.closed
        second = client.stream_turn([{"role": "tool", "tool_call_id": "c1", "content": "Result"}])
        assert second.content == "Found it" and socket.closed
        assert socket.sent[0]["setup"]["outputAudioTranscription"] == {}
        assert socket.sent[0]["setup"]["tools"][0]["functionDeclarations"][0]["parameters"]["type"] == "OBJECT"
        assert socket.sent[-1]["toolResponse"]["functionResponses"][0]["name"] == "search"
    finally:
        client.close()


def test_generic_switch_model_is_preserved(monkeypatch, tmp_path):
    from api.routes import settings as routes
    from agent.state import StateStore
    store = StateStore(tmp_path)
    monkeypatch.setattr(routes, "get_state_store", lambda: store)
    monkeypatch.setattr(routes, "_is_lmstudio_only_enabled", lambda: False)
    monkeypatch.setattr(routes, "_ensure_session_model_binding", lambda session: store.ensure_session_model_binding(session, provider_id="openai", model_id="old"))
    monkeypatch.setattr(routes, "_cancel_active_queries_for_session", lambda session: 0)
    monkeypatch.setattr(routes, "_cancel_incompatible_session_work", lambda *a, **k: 0)
    result = asyncio.run(routes.switch_provider(routes.SwitchProviderRequest(provider="gemini", model="gemini-custom", session_id="cloud-test", expected_revision=1)))
    assert result["model"] == "gemini-custom"


def test_an_echo_code_conversation_may_use_an_api_model(monkeypatch, tmp_path):
    """Native Code runs local and API models in EchoSpeak's own harness (52071b8, 30 October 2026), so the switch
    API's code-thread hook refuses no provider. It used to reserve Code for coding-plan runtimes; this test kept
    that old rule and failed from then on."""
    from agent import echo_code
    from agent.state import StateStore
    from api.routes import settings as routes
    store = StateStore(tmp_path)
    monkeypatch.setattr(routes, "get_state_store", lambda: store)
    monkeypatch.setattr(routes, "_is_lmstudio_only_enabled", lambda: False)
    monkeypatch.setattr(routes, "_assert_provider_available", lambda provider: None)
    monkeypatch.setattr(routes, "_cancel_active_queries_for_session", lambda session: 0)
    monkeypatch.setattr(routes, "_cancel_incompatible_session_work", lambda *a, **k: 0)
    monkeypatch.setattr(echo_code, "is_code_thread", lambda session_id: session_id == "code-thread")
    for provider in ("openai", "anthropic", "gemini", "xai"):
        assert echo_code.code_provider_problem("code-thread", provider) == ""
    monkeypatch.setattr(routes, "_ensure_session_model_binding",
                        lambda session: store.ensure_session_model_binding(session, provider_id="openai", model_id="old"))
    result = asyncio.run(routes.switch_provider(routes.SwitchProviderRequest(
        provider="gemini", model="gemini-code", session_id="code-thread", expected_revision=1)))
    assert result["model"] == "gemini-code"


def test_new_provider_secrets_are_redacted_and_not_inherited(monkeypatch):
    from agent.lean import policy
    from agent.child_env import child_env
    monkeypatch.setattr(config.anthropic, "api_key", "private-claude-test-key")
    monkeypatch.setattr(config.xai, "api_key", "private-grok-test-key")
    monkeypatch.setattr(policy, "_SECRET_CACHE", {"at": 0, "values": []})
    assert "private-" not in policy.redact_secrets("private-claude-test-key private-grok-test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "private-claude-test-key")
    monkeypatch.setenv("XAI_API_KEY", "private-grok-test-key")
    assert "ANTHROPIC_API_KEY" not in child_env() and "XAI_API_KEY" not in child_env()


def test_model_lists_report_the_saved_model_so_pickers_restore_it(monkeypatch):
    """Switching providers in the composer restores that provider's saved model, even
    when its catalog is empty (no key yet) or unreachable."""
    from api.routes import settings as routes

    monkeypatch.setattr(routes, "_is_lmstudio_only_enabled", lambda: False)
    monkeypatch.setattr(routes, "list_cloud_models", lambda provider: {"provider": provider, "models": [], "reachable": False})
    monkeypatch.setattr(config.openai, "model", "gpt-4o-mini", raising=False)
    cloud_out = asyncio.run(routes.list_provider_models(provider="openai"))
    assert cloud_out["saved_model"] == "gpt-4o-mini" and cloud_out["models"] == []

    import agent.model_runtime as runtime
    monkeypatch.setattr(runtime, "list_local_models", lambda provider, base, timeout=4.0: ["qwen/qwen3.5-9b"])
    monkeypatch.setattr(config.local, "provider", ModelProvider.LM_STUDIO, raising=False)
    monkeypatch.setattr(config.local, "model_name", "google/gemma-4-e4b", raising=False)
    assert asyncio.run(routes.list_provider_models(provider="lmstudio"))["saved_model"] == "google/gemma-4-e4b"
    # Another local app than the configured one has no saved model of its own.
    assert asyncio.run(routes.list_provider_models(provider="ollama"))["saved_model"] == ""


def test_anthropic_catalog_limits_are_mapped():
    entry = cloud._model_entry("anthropic", {"id": "claude-x", "display_name": "Claude X", "max_input_tokens": 1000000, "max_tokens": 128000})
    assert entry["context_limit"] == 1000000 and entry["output_limit"] == 128000
    nulls = cloud._model_entry("anthropic", {"id": "claude-y", "max_input_tokens": None, "max_tokens": None})
    assert "context_limit" not in nulls and "output_limit" not in nulls
    gemini = cloud._model_entry("gemini", {"name": "models/g", "inputTokenLimit": 2000, "outputTokenLimit": 100, "supportedGenerationMethods": ["generateContent"]})
    assert gemini["context_limit"] == 2000 and gemini["output_limit"] == 100


def test_cloud_context_budget_uses_catalog_window_not_64k_fallback(monkeypatch):
    from agent.lean import settings
    monkeypatch.setattr(cloud, "_DISCOVERED_LIMITS", {})
    monkeypatch.setattr(cloud, "_CATALOG_TRIED", set())
    calls = []
    def fake_list(provider, api_key=None):
        calls.append(provider)
        cloud._remember_limits(provider, [{"id": "claude-x", "context_limit": 1000000, "output_limit": 128000}])
        return {}
    monkeypatch.setattr(cloud, "list_cloud_models", fake_list)
    monkeypatch.setattr(config, "model_capability_profiles", {}, raising=False)
    monkeypatch.setattr(settings, "_setting", lambda name, default=None: 0 if name == "lean_context_tokens" else default)
    endpoint = Endpoint("https://api.anthropic.com/v1", "k", "claude-x", "anthropic", False)
    assert settings.context_tokens(endpoint) == 1000000
    assert settings.context_tokens(endpoint) == 1000000
    assert calls == ["anthropic"]  # catalog fetched once, then cached
    unknown = Endpoint("https://api.anthropic.com/v1", "k", "claude-unknown", "anthropic", False)
    assert settings.context_tokens(unknown) >= 64000  # unknown model keeps the old fallback, no refetch
    assert calls == ["anthropic"]


def test_anthropic_messages_replays_thinking_only_for_current_turn():
    from agent.lean.cloud_streams import anthropic_messages
    thinking = {"type": "thinking", "thinking": "plan", "signature": "sig"}
    call = {"type": "tool_use", "id": "t1", "name": "file_read", "input": {}}
    messages = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "", "provider_blocks": [thinking, call]},
        {"role": "tool", "tool_call_id": "t1", "content": "ok"},
        {"role": "assistant", "content": "done", "provider_blocks": [{"type": "redacted_thinking", "data": "x"}, {"type": "text", "text": "done"}]},
        {"role": "user", "content": "continue"},
        {"role": "assistant", "content": "", "provider_blocks": [dict(thinking, signature="sig2"), dict(call, id="t2")]},
        {"role": "tool", "tool_call_id": "t2", "content": "ok"},
    ]
    _, turns = anthropic_messages(messages)
    types = [[b["type"] for b in t["content"]] for t in turns]
    assert types[1] == ["tool_use"]  # finished turn: thinking stripped
    assert types[3] == ["text"]  # redacted thinking stripped too
    assert types[5] == ["thinking", "tool_use"]  # turn in progress: untouched
    assert turns[5]["content"][0]["signature"] == "sig2"
