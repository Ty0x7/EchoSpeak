"""Native Claude Messages and Gemini Live adapters for the existing tool loop."""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import closing
from typing import Any
from agent.lean import settings
from agent.lean.provider import ModelTurn, ToolCall, ToolCallCutOff, ProviderError, end_reason

log = logging.getLogger(__name__)

# Claude docs, "Fix a thinking block bound to a different conversation": the exact 400 the API returns when
# content before a replayed thinking block changed. drop_block needs this beta header on every request.
_THINKING_BINDING_ERROR = "bound to a different conversation"
_THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"


def _drop_unbound_thinking(body: dict, headers: dict) -> None:
    """Ask the API to drop thinking blocks whose earlier history changed, instead of rejecting the request."""
    body["thinking"] = {**body.get("thinking", {"type": "adaptive"}),
                        "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    betas = [b.strip() for b in headers.get("anthropic-beta", "").split(",") if b.strip()]
    if _THINKING_BINDING_BETA not in betas:
        headers["anthropic-beta"] = ",".join(betas + [_THINKING_BINDING_BETA])


def _anthropic_open(client, body: dict, headers: dict):
    return client._http.send(client._http.build_request("POST", "/messages", json=body, headers=headers), stream=True)


def _content_parts(content: Any, *, google: bool = False) -> list[dict]:
    if isinstance(content, str):
        if not content:
            return []
        return [{"text": content}] if google else [{"type": "text", "text": content}]
    parts = []
    for item in content or []:
        if item.get("type") == "text" and item.get("text"):
            parts.append({"text": item["text"]} if google else {"type": "text", "text": item["text"]})
        elif item.get("type") == "image_url":
            url = (item.get("image_url") or {}).get("url", "")
            if url.startswith("data:") and ";base64," in url:
                mime, data = url[5:].split(";base64,", 1)
                parts.append({"inlineData": {"mimeType": mime, "data": data}} if google else {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            elif url and not google:
                parts.append({"type": "image", "source": {"type": "url", "url": url}})
            elif url:
                raise ValueError("Gemini Live image input requires an attached image, not a remote image URL.")
    return parts


_THINKING_TYPES = ("thinking", "redacted_thinking")


def anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system, turns = [], []
    toolset_calls: dict[str, str] = {}  # tool_use id -> toolset name, for the matching results
    # Signed thinking is bound to the exact history before it. Finished turns get compacted and
    # summarised later, so replay thinking only for the turn in progress (after the last user message).
    current_turn = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    for index, message in enumerate(messages):
        role = message.get("role")
        if role in ("system", "developer"):
            system.extend(p["text"] for p in _content_parts(message.get("content")) if p.get("type") == "text")
            continue
        if role == "tool":
            role = "user"
            content = message.get("content")
            result = {"type": "tool_result", "tool_use_id": message["tool_call_id"],
                      # A screenshot rides inside its own result (observations.hydrate inline_tool).
                      "content": _content_parts(content) if isinstance(content, list) else str(content or "")}
            if message["tool_call_id"] in toolset_calls:
                result["toolset_name"] = toolset_calls[message["tool_call_id"]]
            parts = [result]
        else:
            role = "assistant" if role == "assistant" else "user"
            blocks = message.get("provider_blocks") or []
            if blocks and index < current_turn:
                blocks = [b for b in blocks if b.get("type") not in _THINKING_TYPES]
            parts = list(blocks) or _content_parts(message.get("content"))
            toolset_calls.update({b["id"]: b["toolset_name"] for b in parts if b.get("type") == "tool_use" and b.get("toolset_name")})
            if not blocks:
                for call in message.get("tool_calls") or []:
                    function = call["function"]
                    parts.append({"type": "tool_use", "id": call["id"], "name": function["name"], "input": json.loads(function.get("arguments") or "{}")})
        if not parts:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(parts)
        else:
            turns.append({"role": role, "content": list(parts)})
    return "\n\n".join(system), turns


# Models that take Claude's native computer toolset (Claude docs, computer use tool).
_NATIVE_COMPUTER_MODELS = re.compile(r"claude-(?:(?:fable|mythos|opus|sonnet|haiku)-5|opus-4-8)", re.I)
COMPUTER_TOOLSET = {"type": "computer_toolset_20260801",
                    # Raw button down/up would leave a button pressed between steps; left_click_drag covers it.
                    "configs": {"left_mouse_down": {"enabled": False}, "left_mouse_up": {"enabled": False}}}


def native_computer(model: str, names: set[str]) -> bool:
    """Claude gets its own computer toolset instead of computer_action, when it supports one."""
    from config import config
    return ("computer_action" in names and bool(_NATIVE_COMPUTER_MODELS.search(model or ""))
            and bool(getattr(config, "computer_native_tools", True)))


def anthropic_tools(model: str, tools: list[dict]) -> list[dict]:
    names = {t["function"]["name"] for t in tools}
    native = native_computer(model, names)
    # The toolset's own screenshot replaces take_screenshot and vision_qa; read_image stays for files.
    skip = {"computer_action", "take_screenshot", "vision_qa"} if native else set()
    rendered = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                 "input_schema": t["function"].get("parameters", {"type": "object"})}
                for t in tools if t["function"]["name"] not in skip]
    return rendered + ([COMPUTER_TOOLSET] if native else [])


def anthropic_turn(client, messages, tools, on_reasoning, on_content, cancel, max_tokens):
    system, turns = anthropic_messages(messages)
    limit = settings.max_output_tokens(client.endpoint)
    body = {"model": client.endpoint.model, "messages": turns, "stream": True, "max_tokens": min(int(max_tokens or limit), limit)}
    from agent.cloud_providers import anthropic_effort_supported
    if client.reasoning_effort and anthropic_effort_supported(client.endpoint.model):
        # The loop asks for the rest of a cut reply with "none"; Claude has no such effort and would refuse the request.
        body["output_config"] = {"effort": "low" if client.reasoning_effort == "none" else client.reasoning_effort}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = anthropic_tools(client.endpoint.model, tools)
    turn = ModelTurn()
    blocks: dict[int, dict] = {}
    arguments: dict[int, str] = {}
    prompt_tokens = 0
    from agent.cloud_providers import cloud_headers
    headers = cloud_headers("anthropic", client.endpoint.api_key)
    if getattr(client, "_anthropic_drop_unbound_thinking", False):
        _drop_unbound_thinking(body, headers)
    response = _anthropic_open(client, body, headers)
    if response.status_code >= 400:
        detail = response.read().decode(errors="replace").replace(client.endpoint.api_key, "[redacted]")
        response.close()
        if response.status_code != 400 or _THINKING_BINDING_ERROR not in detail or "block_binding" in body.get("thinking", {}):
            raise ProviderError(response.status_code, detail, "anthropic")
        # History before a signed thinking block changed (trimming, compaction, an edited turn), so the API
        # can't verify it. Let it drop such blocks instead of failing every later request in this chat.
        # The setting isn't stored server-side, so the client keeps sending it from now on.
        log.warning("Anthropic rejected a replayed thinking block (bound to a different conversation); retrying with drop_block")
        client._anthropic_drop_unbound_thinking = True
        _drop_unbound_thinking(body, headers)
        response = _anthropic_open(client, body, headers)
        if response.status_code >= 400:
            detail = response.read().decode(errors="replace").replace(client.endpoint.api_key, "[redacted]")
            response.close()
            raise ProviderError(response.status_code, detail, "anthropic")
    with closing(response):
        seen = client.partial = {"prompt": 0, "completion": 0, "chars": 0}
        for line in response.iter_lines():
            if cancel is not None and cancel.is_set():
                turn.finish_reason = "cancelled"
                return turn
            if not line.startswith("data:"):
                continue
            chunk = json.loads(line[5:])
            kind = chunk.get("type")
            index = int(chunk.get("index") or 0)
            if kind == "error":
                client.error_arrived()
                raise ProviderError(502, str(chunk.get("error", {}).get("message", "Stream failed")), "anthropic")
            if kind == "message_start":
                usage = chunk.get("message", {}).get("usage", {})
                prompt_tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                seen["prompt"] = prompt_tokens
            elif kind == "content_block_start":
                blocks[index] = dict(chunk["content_block"])
            elif kind == "content_block_delta":
                delta = chunk.get("delta", {})
                seen["chars"] += sum(len(str(delta.get(k) or "")) for k in ("text", "thinking", "partial_json"))
                block = blocks.setdefault(index, {})
                if delta.get("type") == "text_delta":
                    text = delta.get("text", "")
                    block["text"] = block.get("text", "") + text
                    turn.content += text
                    if on_content:
                        on_content(text)
                elif delta.get("type") == "thinking_delta":
                    text = delta.get("thinking", "")
                    block["thinking"] = block.get("thinking", "") + text
                    turn.reasoning += text
                    if on_reasoning:
                        on_reasoning(text)
                elif delta.get("type") == "signature_delta":
                    block["signature"] = block.get("signature", "") + delta.get("signature", "")
                elif delta.get("type") == "input_json_delta":
                    arguments[index] = arguments.get(index, "") + delta.get("partial_json", "")
            elif kind == "message_delta":
                turn.finish_reason = end_reason(chunk.get("delta", {}).get("stop_reason"))
                completion = seen["completion"] = int(chunk.get("usage", {}).get("output_tokens") or 0)
                turn.usage = {"prompt": prompt_tokens, "completion": completion, "total": prompt_tokens + completion}
            elif kind == "message_stop":
                break
    if turn.finish_reason == "length" and (cut := [b["name"] for _, b in sorted(blocks.items()) if b.get("type") == "tool_use"]):
        raise ToolCallCutOff(cut)       # nothing is run from half a call, even where what arrived reads as a whole one
    for index in sorted(blocks):
        block = blocks[index]
        if block.get("type") == "tool_use":
            raw = arguments.get(index) or json.dumps(block.get("input") or {})
            block["input"] = json.loads(raw)
            turn.tool_calls.append(ToolCall(block["id"], block["name"], raw))
        turn.provider_blocks.append(block)
    return turn


def _google_schema(value):
    # Live's Schema dialect rejects OpenAI-only keywords.
    if isinstance(value, dict):
        return {k: (v.upper() if k == "type" and isinstance(v, str) else _google_schema(v)) for k, v in value.items() if k not in ("additionalProperties", "$schema", "strict")}
    if isinstance(value, list):
        return [_google_schema(v) for v in value]
    return value


def _google_turns(messages):
    turns, names = [], {}
    for m in messages:
        role = m.get("role")
        if role in ("system", "developer"):
            continue
        if role == "tool":
            parts = [{"functionResponse": {"id": m["tool_call_id"], "name": names.get(m["tool_call_id"], "tool"), "response": {"result": str(m.get("content") or "")}}}]
        else:
            parts = _content_parts(m.get("content"), google=True)
            for call in m.get("tool_calls") or []:
                names[call["id"]] = call["function"]["name"]
                parts.append({"functionCall": {"id": call["id"], "name": call["function"]["name"], "args": json.loads(call["function"].get("arguments") or "{}")}})
        if parts:
            turns.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return turns


def gemini_live_turn(client, messages, tools, on_reasoning, on_content, cancel, max_tokens):
    from websockets.sync.client import connect
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    deadline = time.monotonic() + getattr(client, "live_timeout", settings.request_timeout_seconds())
    turn = ModelTurn()
    setup = None
    reconnects = 0
    audio_bytes = 0

    def audio(packet):
        nonlocal audio_bytes
        audio_bytes += len(packet.get("data", ""))
        if audio_bytes > 32_000_000:
            raise ProviderError(413, "Live audio exceeded the per-turn buffer limit.", "gemini")
        turn.audio.append(packet)
        if client.on_audio:
            client.on_audio(packet)

    def reconnect():
        nonlocal reconnects
        handle = getattr(client, "_live_resume_handle", "")
        if not handle or reconnects >= 2 or setup is None:
            raise ProviderError(503, "Live session could not resume safely. Speak again; completed tools will not be replayed.", "gemini")
        reconnects += 1
        if getattr(client, "live_input", None) is not None:
            client.live_input.pause()
        client._live.close()
        client._live = connect("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent", additional_headers={"x-goog-api-key": client.endpoint.api_key}, open_timeout=10, close_timeout=2, max_size=16 * 1024 * 1024)
        resumed = {**setup, "sessionResumption": {"handle": handle}}
        client._live.send(json.dumps({"setup": resumed}))

    def receive():
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                return None
            if getattr(client, "live_input", None) is not None:
                client.live_input.pump(client._live)
            try:
                packet = json.loads(client._live.recv(timeout=0.5))
            except TimeoutError:
                continue
            except ConnectionClosed:
                reconnect()
                continue
            resumption = packet.get("sessionResumptionUpdate") or {}
            if resumption.get("resumable") and resumption.get("newHandle"):
                client._live_resume_handle = resumption["newHandle"]
            if packet.get("goAway"):
                reconnect()
                continue
            if "setupComplete" in packet and reconnects and getattr(client, "live_input", None) is not None:
                client.live_input.ready()
            if packet.get("error"):
                error = packet["error"]
                client.error_arrived()
                raise ProviderError(int(error.get("code") or 400), str(error.get("message") or "Live API error"), "gemini")
            return packet
        raise ProviderError(504, "Gemini Live timed out. Try again or select a standard Gemini chat model.", "gemini")

    try:
        if client._live is None:
            client._live_resume_handle = ""
            client._live_completed_calls = set()
            client._live = connect("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent", additional_headers={"x-goog-api-key": client.endpoint.api_key}, open_timeout=15, close_timeout=2, max_size=16 * 1024 * 1024)
            setup = {"model": f"models/{client.endpoint.model}", "generationConfig": {"responseModalities": ["AUDIO"], "maxOutputTokens": int(max_tokens or settings.max_output_tokens())}, "outputAudioTranscription": {}, "inputAudioTranscription": {}, "sessionResumption": {}, "contextWindowCompression": {"slidingWindow": {}}}
            client._live_setup = setup
            system = "\n\n".join(p["text"] for m in messages if m.get("role") in ("system", "developer") for p in _content_parts(m.get("content"), google=True) if "text" in p)
            if system:
                setup["systemInstruction"] = {"parts": [{"text": system}]}
            if tools:
                setup["tools"] = [{"functionDeclarations": [{"name": t["function"]["name"], "description": t["function"].get("description", ""), "parameters": _google_schema(t["function"].get("parameters", {"type": "object"}))} for t in tools]}]
            client._live.send(json.dumps({"setup": setup}))
            while True:
                packet = receive()
                if packet is None:
                    turn.finish_reason = "cancelled"
                    return turn
                if "setupComplete" in packet:
                    break
            history = _google_turns(messages)
            if getattr(client, "live_input", None) is not None:
                if history:
                    client._live.send(json.dumps({"clientContent": {"turns": history, "turnComplete": False}}))
                client.live_input.ready()
            else:
                client._live.send(json.dumps({"clientContent": {"turns": history, "turnComplete": True}}))
        else:
            setup = getattr(client, "_live_setup", None)
            pending = getattr(client, "_live_pending", {})
            responses = [{"id": m["tool_call_id"], "name": pending[m["tool_call_id"]], "response": {"result": str(m.get("content") or "")}} for m in messages if m.get("role") == "tool" and m.get("tool_call_id") in pending]
            if {r["id"] for r in responses} != set(pending):
                raise ValueError("Gemini Live tool results were missing. Retry this turn.")
            client._live_pending = {}
            completed = getattr(client, "_live_completed_calls", set())
            completed.update(pending)
            client._live_completed_calls = completed
            # The pending tool batch can include screenshots. Deliver the actual
            # image before completing the tool responses that resume generation.
            if messages and messages[-1].get("role") == "user" and isinstance(messages[-1].get("content"), list):
                parts = _content_parts(messages[-1]["content"], google=True)
                if any("inlineData" in part for part in parts):
                    client._live.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": parts}], "turnComplete": False}}))
            client._live.send(json.dumps({"toolResponse": {"functionResponses": responses}}))
        seen = client.partial = {"prompt": 0, "completion": 0, "chars": 0}
        while True:
            packet = receive()
            if packet is None:
                turn.finish_reason = "cancelled"
                return turn
            usage = packet.get("usageMetadata") or {}
            if usage:
                turn.usage = {"prompt": int(usage.get("promptTokenCount") or 0), "completion": int(usage.get("responseTokenCount") or 0), "total": int(usage.get("totalTokenCount") or 0)}
                seen.update(prompt=turn.usage["prompt"], completion=turn.usage["completion"])
            server = packet.get("serverContent") or {}
            transcript = (server.get("inputTranscription") or {}).get("text") or ""
            if transcript and getattr(client, "live_input", None) is not None:
                client.live_input.transcript(transcript)
            calls = (packet.get("toolCall") or {}).get("functionCalls") or []
            if calls:
                if any(c["id"] in getattr(client, "_live_completed_calls", set()) for c in calls):
                    raise ProviderError(409, "Live session repeated an already completed tool call. Stopped to avoid duplicate actions.", "gemini")
                turn.tool_calls = [ToolCall(c["id"], c["name"], json.dumps(c.get("args") or {})) for c in calls]
                client._live_pending = {c.id: c.name for c in turn.tool_calls}
                turn.finish_reason = "tool_calls"
                return turn
            if server.get("interrupted"):
                audio({"kind": "interrupted"})
                turn.content, turn.reasoning = "", ""
            text = (server.get("outputTranscription") or {}).get("text") or ""
            transcribed = bool(text)
            for part in (server.get("modelTurn") or {}).get("parts") or []:
                inline = part.get("inlineData") or {}
                if inline.get("data") and str(inline.get("mimeType", "")).startswith("audio/pcm"):
                    audio({"kind": "pcm", "data": inline["data"], "mime_type": inline.get("mimeType", "audio/pcm;rate=24000")})
                    seen["chars"] += 1      # no text to estimate from, but the reply has begun
                if part.get("thought"):
                    thought = part.get("text", "")
                    turn.reasoning += thought
                    seen["chars"] += len(thought)
                    if thought and on_reasoning:
                        on_reasoning(thought)
                elif not transcribed:
                    text += part.get("text", "")
            if text:
                turn.content += text
                seen["chars"] += len(text)
                if on_content:
                    on_content(text)
            if server.get("turnComplete"):
                turn.finish_reason = "stop"
                return turn
    except InvalidStatus as exc:
        raise ProviderError(exc.response.status_code, "Live API handshake rejected", "gemini") from None
    except ConnectionClosed as exc:
        detail = str(exc).replace(client.endpoint.api_key, "[redacted]")
        raise ProviderError(400, f"Gemini Live connection closed: {detail}", "gemini") from None
    finally:
        # Keep the socket only while the existing tool loop executes its calls.
        if not turn.tool_calls and not getattr(client, "live_keep_open", False) and client._live is not None:
            client._live.close()
            client._live = None
