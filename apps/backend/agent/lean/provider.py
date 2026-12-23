"""Streaming client for EchoSpeak's cloud and local chat providers.

OpenAI-compatible hosts share a streaming parser. Claude Messages and Gemini
Live use native adapters while retaining the same chat and tool-loop contract.
"""

from __future__ import annotations

from agent.admission import admitted

import json
import hashlib
import re
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx
from loguru import logger

from config import ModelProvider, config
from agent.lean import settings
from agent.whole_text import whole_messages


class _RepeatedProse:
    """Detect a sustained cycle of distinct prose paragraphs across stream chunks."""

    repetitions = 8
    max_period = 4
    fence = re.compile(r"^ {0,3}(`{3,}|~{3,})")

    def __init__(self) -> None:
        self.line = ""
        self.paragraph: list[str] = []
        self.recent: deque[str] = deque(maxlen=self.repetitions * self.max_period)
        self.open_fence = ""

    def feed(self, text: str) -> bool:
        *lines, self.line = (self.line + text).split("\n")
        for line in lines:
            marker = self.fence.match(line)
            if self.open_fence:
                if marker and marker[1].startswith(self.open_fence) and not line[marker.end():].strip():
                    self.open_fence = ""
                continue
            if marker:
                self.open_fence = marker[1]
            if marker or line.startswith(("    ", "\t")) or line.lstrip().startswith((">", "|", '"', "“")):
                self.paragraph.clear()
                self.recent.clear()
            elif line.strip():
                self.paragraph.append(line)
            elif self.paragraph:
                paragraph = " ".join(" ".join(self.paragraph).split())
                self.paragraph.clear()
                if not paragraph[0].isalpha() or paragraph[-1] not in ".!?":
                    self.recent.clear()
                    continue
                self.recent.append(paragraph)
                recent = list(self.recent)
                # Period 1 is the same paragraph verbatim; longer periods are a cycle of paragraphs.
                for period in range(1, self.max_period + 1):
                    cycle = recent[-period:]
                    if len(cycle) == period and recent[-period * self.repetitions:] == cycle * self.repetitions:
                        return True
        return False


@dataclass
class Endpoint:
    base_url: str
    api_key: str
    model: str
    provider: str
    local: bool
    # The name sent to the server when it differs from ``model``: a local model served at the window the
    # owner chose (agent/context_windows.py). ``model`` stays the identity for lookups and display.
    wire: str = ""
    # The window the owner chose for a local Ollama model; the variant that serves it is made on the first model
    # call (ChatClient._prepare_window), not when the endpoint is resolved, so resolving never touches the server.
    want_context: int = 0

    @property
    def wire_model(self) -> str:
        return self.wire or self.model

    @property
    def served_name(self) -> str:
        """The name the server knows this model by at the chosen window: the variant once made, or the one it will be
        (so a restarted backend reads the window of the variant already loaded), else the model itself."""
        if self.wire:
            return self.wire
        if self.want_context and self.provider == "ollama" and self.local:
            from agent import context_windows
            return context_windows.variant_name(self.model, context_windows.effective(self.base_url, self.model,
                                                                                      self.want_context))
        return self.model


def provider_affinity(endpoint: Endpoint, transport: str) -> dict:
    """Internal protocol state must never follow a different account or model."""
    return {"transport": transport, "provider": endpoint.provider,
            "base_url": endpoint.base_url.rstrip("/"), "model": endpoint.model,
            "credential": hashlib.sha256(endpoint.api_key.encode()).hexdigest()}


# Profiles for the local models documented in docs/local-models/, used only when the owner's settings
# (model_capability_profiles) have no entry for that model. Each effort map names only values the model's
# chat template accepts, so every Effort choice reaches the model (measured 11 Dec 2026).
BUILTIN_LOCAL_PROFILES: dict[str, dict[str, Any]] = {
    # Template: xhigh, medium, low; the server allows xhigh and medium. Medium (the app default) sends medium (owner
    # decision 12 Dec 2026, docs/local-models/bonsai.md); High and above send xhigh.
    "localai:Ternary-Bonsai-2.5-27B": {
        "thinking_supported": True, "thinking_toggle_supported": True, "vision": True,
        "reasoning_effort_map": {"minimal": "medium", "low": "medium", "medium": "medium", "high": "xhigh",
                                 "extra_high": "xhigh", "max": "xhigh", "ultra": "xhigh"}},
    # Template: xhigh, high, low, off ("medium" is rejected). Served by its own router (docs/local-models/qwen4.md).
    "localai:Qwen4-35B-A3B": {
        "base_url": "http://127.0.0.1:8081", "thinking_supported": True, "thinking_toggle_supported": True,
        "vision": False,
        "reasoning_effort_map": {"minimal": "low", "low": "low", "medium": "high", "high": "high",
                                 "extra_high": "xhigh", "max": "xhigh", "ultra": "xhigh"},
        # Card C1-12 (owner, 15 Dec 2026): Low is offered as a named speed choice; Medium still sends high.
        # Held-out set, 3 runs: Low took 16% less time and half the tokens, 19/21 passes as with High.
        "reasoning_effort_notes": {"low": "Faster: about 16% less time in our 7-task lab test (3 runs); same 19/21 passes"}},
}


def effort_notes(provider: str, model: str) -> dict[str, str]:
    """Short hints the Effort picker shows beside a level, from the model's profile (empty for most models)."""
    notes = capability_profile(provider, model).get("reasoning_effort_notes")
    if not isinstance(notes, dict):
        return {}
    return {str(k): v[:120] for k, v in notes.items() if isinstance(v, str) and v.strip()}


def capability_profile(provider: str, model: str) -> dict[str, Any]:
    """The owner's profile for this model, else the built-in one, else {}."""
    registry = dict(getattr(config, "model_capability_profiles", {}) or {})
    found = registry.get(f"{provider}:{model}") or registry.get(model)
    if isinstance(found, dict):
        return found
    builtin = BUILTIN_LOCAL_PROFILES.get(f"{provider}:{model}")
    if builtin:
        return dict(builtin)
    # Cloud models: the limits their own catalog reported (Anthropic max_input_tokens,
    # Gemini inputTokenLimit), so the trim budget is the real window, not the 64000 fallback.
    from agent.cloud_providers import discovered_limits
    return discovered_limits(provider, model)


def _loopback_url(url: Any) -> str:
    from urllib.parse import urlsplit
    text = str(url or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not (host in ("localhost", "::1") or host.startswith("127.")):
        return ""
    return text


def profile_base_url(provider: str, model: str) -> str:
    """A loopback server declared for this one local model ("base_url" in its profile), else ""."""
    return _loopback_url(capability_profile(provider, model).get("base_url"))


def declared_local_endpoints(provider: str = "") -> list[tuple[str, str]]:
    """(model, base_url) for every local model profile that names its own loopback server."""
    keys = set(BUILTIN_LOCAL_PROFILES) | {k for k in (getattr(config, "model_capability_profiles", {}) or {}) if ":" in k}
    rows = []
    for key in sorted(keys):
        prov, _, model = key.partition(":")
        if provider and prov != provider:
            continue
        url = profile_base_url(prov, model)
        if url:
            rows.append((model, url))
    return rows


def _chat_history(messages: list[dict], endpoint: Endpoint) -> list[dict]:
    profile = capability_profile(endpoint.provider, endpoint.model)
    preserve = endpoint.local and profile.get("reasoning_history") == "reasoning_content"
    expected = provider_affinity(endpoint, "chat_completions")
    output = []
    for message in messages:
        row = {k: v for k, v in message.items() if k not in ("provider_blocks", "provider_state", "reasoning_content")}
        state = message.get("provider_state") or {}
        if preserve and row.get("role") == "assistant" and all(state.get(k) == v for k, v in expected.items()):
            if isinstance(state.get("reasoning_content"), str):
                row["reasoning_content"] = state["reasoning_content"]
        output.append(row)
    return output


def thinking_controls(provider: str, model: str, local: bool, metadata: Optional[dict] = None) -> dict:
    """Controls the current adapter can actually apply; unknown models stay disabled."""
    model = model.casefold()
    from agent.cloud_providers import anthropic_effort_supported, openai_can_stop_thinking
    anthropic = provider == "anthropic" and anthropic_effort_supported(model)
    live = provider == "gemini" and any(x in model for x in ("live", "native-audio"))
    openai = provider == "openai" and model.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))
    gemini = provider == "gemini" and ("2.5" in model or "-3" in model or model.startswith("gemini-4-argon")) and not live
    local_reasoner = local and any(x in model for x in ("qwen3", "qwen-3", "qwq", "deepseek-r1", "gpt-oss", "gemma-4", "gemma4", "glm-4.5", "glm-4.6", "glm-5"))
    if re.search(r"qwen3[-_.]coder[-_.]next", model):
        local_reasoner = False  # Official card: non-thinking, unlike Qwen3 general models.
    metadata = metadata or {}
    template_toggle = local and metadata.get("thinking_control") == "chat_template"
    supported = openai or gemini or anthropic or (local and bool(metadata.get("thinking_supported", local_reasoner or template_toggle)))
    toggle = supported and not (openai and not openai_can_stop_thinking(model)) and not (gemini and ("-3" in model or "pro" in model or model.startswith("gemini-4-argon")))
    if local and (any(x in model for x in ("qwq", "deepseek-r1", "gpt-oss", "-thinking")) or re.search(r"glm[-_.]5[._-]3(?:\b|[-_.])", model)):
        toggle = False
    if local and "thinking_toggle_supported" in metadata:
        toggle = supported and bool(metadata["thinking_toggle_supported"])
    if anthropic:
        toggle = False  # Effort only; do not claim a universal Claude thinking-off mode.
    return {"supported": supported, "toggle": toggle, "effort": supported and not template_toggle,
            "reason": "This host exposes a thinking on/off switch, not numeric effort." if template_toggle else
                      "This adapter exposes Claude effort; a thinking-off control is not available here." if anthropic else
                      "Thinking stays on for this model; you can change effort." if supported and not toggle else
                      "Thinking controls are unavailable for this model on its current adapter." if not supported else ""}


def reasoning_effort_for(endpoint: Endpoint, thinking_enabled: bool, effort: str) -> str:
    """Map the composer's Think toggle and Effort picker onto the request."""
    effort = str(effort or "medium").lower()
    level = {"minimal": "low", "low": "low", "medium": "medium", "high": "high",
             "extra_high": "high", "max": "high", "ultra": "high"}.get(effort, "medium")
    if endpoint.local:
        metadata = capability_profile(endpoint.provider, endpoint.model)
        controls = thinking_controls(endpoint.provider, endpoint.model, True, metadata)
        if not controls["supported"]:
            return ""
        effort_map = metadata.get("reasoning_effort_map")
        mapped = effort_map.get(effort) if isinstance(effort_map, dict) else None
        if isinstance(mapped, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", mapped):
            level = mapped
        return level if thinking_enabled else ("none" if controls["toggle"] else "low")
    model = endpoint.model.lower()
    from agent.cloud_providers import anthropic_effort, anthropic_effort_supported
    if endpoint.provider == "anthropic" and anthropic_effort_supported(model):
        return anthropic_effort(model, effort, level) if thinking_enabled else "low"
    # Cloud: only reasoning models accept the parameter.
    if endpoint.provider == "openai" and (model.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))):
        if model.startswith(("gpt-6", "gpt-5.6")):
            level = {"extra_high": "xhigh", "max": "max", "ultra": "max"}.get(effort, level)
        return level if thinking_enabled else ("none" if thinking_controls("openai", model, False)["toggle"] else "low")
    if endpoint.provider == "gemini" and ("2.5" in model or "-3" in model or model.startswith("gemini-4-argon")):
        # Pro 2.5 and Gemini 3 cannot disable thinking, including side/review calls.
        return level if thinking_enabled else ("low" if "-3" in model or "pro" in model or model.startswith("gemini-4-argon") else "none")
    return ""


def resolve_endpoint(provider: str, model_id: str = "") -> Endpoint:
    """Map EchoSpeak's provider config onto an OpenAI-compatible endpoint."""
    from agent.model_runtime import resolve_local_provider_base_url

    from agent.cloud_providers import CLOUD_PROVIDERS, BASE_URLS, cloud_config
    resolved = ModelProvider(str(provider))
    if resolved.value in CLOUD_PROVIDERS:
        c = cloud_config(resolved)
        return Endpoint(
            base_url=BASE_URLS[resolved.value],
            api_key=str(c.api_key or "").strip(),
            model=str(model_id or c.model or "").strip().removeprefix("models/"),
            provider=resolved.value,
            local=False,
        )
    if resolved == ModelProvider.LLAMA_CPP:
        raise RuntimeError(
            "The in-process llama.cpp provider has no HTTP endpoint. "
            "Serve the model with llama-server or LM Studio instead."
        )
    from agent.model_runtime import first_local_model

    configured_url = str(config.local.base_url or "")
    base = resolve_local_provider_base_url(resolved, configured_url)
    base = base.rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    model = model_id if model_id and model_id != "default" else str(config.local.model_name or "")
    if not model or model == "default":
        # Nothing chosen yet (fresh install): use whatever the app has loaded.
        model = first_local_model(resolved, configured_url) or model
    own = profile_base_url(resolved.value, model)
    if not own and resolved != ModelProvider.OLLAMA and model and model != "default":
        # No address written for it: ask which of the known local servers lists it.
        from agent.model_runtime import model_server_url
        own = model_server_url(resolved.value, model, configured_url)
    if own:
        # A model with its own server (another runtime, another port) keeps that address whatever the
        # shared local URL says (e.g. Qwen4-35B-A3B on 8081 beside Bonsai on 8080).
        base = own if own.endswith("/v1") else f"{own}/v1"
    want = 0
    if resolved == ModelProvider.OLLAMA and model and model != "default":
        # The owner's chosen window, really served: Ollama's /v1 ignores a per-request size.
        want = max(0, int(getattr(config.local, "context_length", 0) or 0))
    return Endpoint(
        base_url=base,
        api_key="not-needed",
        model=model,
        provider=resolved.value,
        local=True,
        want_context=want,
    )


class ThinkTagScrubber:
    """Split inline ``<think>`` / ``<thought>`` blocks out of streamed text.

    Tags can be split across chunks (``"<thi"`` + ``"nk>"``), so the scrubber
    holds back any trailing partial tag until the next chunk resolves it.
    """

    OPEN = ("<think>", "<thought>", "<reasoning>")
    CLOSE = ("</think>", "</thought>", "</reasoning>")

    def __init__(self) -> None:
        self.in_think = False
        self.pending = ""

    def feed(self, text: str) -> tuple[str, str]:
        """Return (visible, reasoning) for this chunk."""
        data = self.pending + (text or "")
        self.pending = ""
        visible: list[str] = []
        reasoning: list[str] = []
        while data:
            tags = self.CLOSE if self.in_think else self.OPEN
            lower = data.lower()
            hits = [(lower.find(tag), tag) for tag in tags if lower.find(tag) >= 0]
            if hits:
                index, tag = min(hits)
                (reasoning if self.in_think else visible).append(data[:index])
                data = data[index + len(tag):]
                self.in_think = not self.in_think
                continue
            # No complete tag. Hold back a suffix that could start one.
            hold = 0
            for tag in tags:
                for size in range(len(tag) - 1, 0, -1):
                    if lower.endswith(tag[:size]):
                        hold = max(hold, size)
                        break
            if hold:
                self.pending = data[-hold:]
                data = data[:-hold]
            (reasoning if self.in_think else visible).append(data)
            data = ""
        return "".join(visible), "".join(reasoning)

    def flush(self) -> tuple[str, str]:
        rest, self.pending = self.pending, ""
        return ("", rest) if self.in_think else (rest, "")


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str
    extra_content: dict[str, Any] = field(default_factory=dict)

    def parsed_arguments(self) -> tuple[dict[str, Any], str]:
        """Return (arguments, error). Small models sometimes emit loose JSON."""
        raw = (self.arguments or "").strip()
        if not raw:
            return {}, ""
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            repaired = _repair_json(raw)
            if repaired is None:
                return {}, f"Arguments were not valid JSON: {raw[:200]}"
            value = repaired
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return {}, "Arguments must be a JSON object."
        if not isinstance(value, dict):
            return {}, "Arguments must be a JSON object."
        return value, ""


def _repair_json(raw: str) -> Optional[Any]:
    candidates = [raw]
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start:end + 1])
    for text in candidates:
        fixed = re.sub(r",\s*([}\]])", r"\1", text)
        for attempt in (fixed, fixed.replace("'", '"')):
            try:
                return json.loads(attempt)
            except json.JSONDecodeError:
                continue
    return None


@dataclass
class ModelTurn:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    # An error the server sent inside an HTTP 200 stream (it ends the stream; there is no finish_reason).
    stream_error: str = ""
    # Set by the chat-completions stream when it ended with neither a finish reason nor a cancel: the reply
    # broke off or the server couldn't produce it (e.g. a tool call its parser rejected). Other adapters leave it False.
    incomplete: bool = False
    # The stream just ended, on a server that marks the end of its replies (_MARKS_THE_END): the reply was cut there.
    broke_off: bool = False
    provider_blocks: list[dict[str, Any]] = field(default_factory=list)
    provider_state: dict[str, Any] = field(default_factory=dict)
    audio: list[dict[str, Any]] = field(default_factory=list)


# What providers call "the reply reached its limit": Claude's API, Google's own name, the Responses API, some gateways.
# The loop knows one word for it, `length`; a name it doesn't know would pass half an answer off as a finished one.
_LIMIT_NAMES = {"length", "max_tokens", "max_output_tokens", "model_length", "model_context_window_exceeded"}


def end_reason(value: Any) -> str:
    """A provider's finish reason, with every name for the output limit turned into `length`."""
    reason = str(value or "")
    return "length" if reason.lower() in _LIMIT_NAMES else reason


# Servers (address and model) that have marked the end of a reply since EchoSpeak started, with a finish reason or
# [DONE]. Some never do, and their whole replies look like broken ones; so a stream that just ends, with no error,
# counts as cut only on a server that is known to mark the end.
_MARKS_THE_END: set[tuple[str, str]] = set()

_TEXT_TOOL_PATTERNS = (
    # <tool_call>, and the near-misses deepseek-r1:8b writes in prompted mode (<toolcall>, <tool-call>, <function_call>).
    re.compile(r"<(tool_call|toolcall|tool-call|function_call)>\s*(\{.*?\})\s*</\1>", re.S),
    re.compile(r"<\|tool_call\|>\s*(\{.*?\})\s*(?:<\|/tool_call\|>|$)", re.S),
    # A fenced JSON object; only a known tool with an arguments object counts (example JSON in an answer doesn't).
    re.compile(r"```(?:json|tool_call)?\s*(\{.*?\})\s*```", re.S),
)
_NAME_KEYS = ("name", "tool", "tool_name", "function", "command")
_ARGS_KEYS = ("arguments", "parameters", "args", "input")


# Other shapes small local models print instead of calling a tool natively:
#   <|tool_call>call:file_write{path:<|"|>a.html<|"|>, content:<|"|>…<|"|>}<tool_call|>   (Gemma's own format)
#   <execute_tool>file_write(path="a.html", content="…")</execute_tool>
#   <tool_code>print(default_api.web_search(query="…"))</tool_code>, or ```tool_code … ```
#   |TOOL| terminal {"command": "npm test"}
# These are explicit tool syntax, so an unknown tool name still becomes a call:
# the agent gets "unknown tool" back and can correct itself, and the raw syntax
# never reaches the chat.
_GEMMA_CALL = re.compile(r"<\|tool_call>\s*call:([\w.\-]+)\s*\{(.*?)\}\s*(?:<tool_call\|>|<\|tool_call\|>|$)", re.S)
_PY_CALL_BLOCKS = (
    re.compile(r"<execute_tool>(.*?)(?:</execute_tool>|$)", re.S),
    re.compile(r"<tool_code>(.*?)(?:</tool_code>|$)", re.S),
    re.compile(r"```tool_code\s*(.*?)```", re.S),
)
_PIPE_TOOL = re.compile(r"\|TOOL\|\s*([\w.\-]+)\s*(\{.*\})", re.S)
# DeepSeek's own format (how its template renders past calls, so the model may write it back):
#   <｜tool▁call▁begin｜>function<｜tool▁sep｜>file_read\n```json\n{"path": "a"}\n```<｜tool▁call▁end｜>
_DEEPSEEK_CALL = re.compile(r"<｜tool▁call▁begin｜>\s*\w*\s*<｜tool▁sep｜>\s*([\w.\-]+)\s*(?:```(?:json)?\s*)?(\{.*?\})\s*(?:```)?\s*"
                            r"(?:<｜tool▁call▁end｜>|$)", re.S)
_DEEPSEEK_WRAPPER = re.compile(r"<｜tool▁calls▁(?:begin|end)｜>|<｜end▁of▁sentence｜>")
_LIQUID_TOOL = re.compile(r"<\|tool_call_start\|>(.*?)<\|tool_call_end\|>", re.S)
_NAME_ALIASES = {"terminal_run": "terminal", "run_terminal": "terminal", "shell": "terminal", "run_command": "terminal"}
_ARG_ALIASES = {"file_path": "path", "filepath": "path", "filename": "path"}


def _canonical_tool(name: str, known_tools: set[str]) -> str:
    name = re.sub(r"^(?:default_api|functions|tools)\.", "", str(name or "").strip())
    if name in known_tools:
        return name
    alias = _NAME_ALIASES.get(name)
    if alias and alias in known_tools:
        return alias
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    for candidate in known_tools:
        if re.sub(r"[^a-z0-9]", "", candidate.lower()) == key:
            return candidate
    return name


def _clean_args(args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        return {}
    out = dict(args)
    for alias, target in _ARG_ALIASES.items():
        if alias in out and target not in out:
            out[target] = out.pop(alias)
    return out


def _gemma_args(body: str) -> dict[str, Any]:
    """Parse Gemma's `key:<|"|>text<|"|>, key2:42` argument list."""
    args: dict[str, Any] = {}
    pos = 0
    key_re = re.compile(r"\s*,?\s*([A-Za-z_][\w]*)\s*:\s*")
    while pos < len(body):
        match = key_re.match(body, pos)
        if not match:
            break
        key, pos = match.group(1), match.end()
        if body.startswith('<|"|>', pos):
            end = body.find('<|"|>', pos + 5)
            end = len(body) if end < 0 else end
            args[key] = body[pos + 5:end]
            pos = end + 5
            continue
        end = body.find(",", pos)
        raw = (body[pos:] if end < 0 else body[pos:end]).strip()
        pos = len(body) if end < 0 else end
        try:
            args[key] = json.loads(raw)
        except json.JSONDecodeError:
            args[key] = raw.strip("'\"")
    return args


_PY_KWARG = re.compile(
    r"([A-Za-z_]\w*)\s*=\s*(\"\"\"(?:.|\n)*?\"\"\"|'''(?:.|\n)*?'''|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[-\w.]+)"
)


def _py_calls(source: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse `name(key="value", ...)` calls; tolerate a missing closing paren."""
    import ast

    text = source.strip()
    try:
        tree = ast.parse(text)
        found = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in {"print", ""}:
                continue
            kwargs = {}
            for kw in node.keywords:
                if kw.arg:
                    try:
                        kwargs[kw.arg] = ast.literal_eval(kw.value)
                    except (ValueError, SyntaxError):
                        kwargs[kw.arg] = ast.unparse(kw.value)
            found.append((name, kwargs))
        if found:
            return found
    except SyntaxError:
        pass
    # Not valid Python (two calls on one line, a missing paren): read the
    # arguments in order so calls inside string values are never picked up.
    found = []
    call_start = re.compile(r"([A-Za-z_][\w.]*)\s*\(")
    separator = re.compile(r"[\s,]*")
    pos = 0
    while True:
        match = call_start.search(text, pos)
        if not match:
            break
        name, pos = match.group(1).split(".")[-1], match.end()
        if name == "print":
            continue
        kwargs = {}
        while True:
            pos = separator.match(text, pos).end()
            kw = _PY_KWARG.match(text, pos)
            if not kw:
                break
            try:
                kwargs[kw.group(1)] = ast.literal_eval(kw.group(2))
            except (ValueError, SyntaxError):
                kwargs[kw.group(1)] = kw.group(2).strip("'\"")
            pos = kw.end()
        found.append((name, kwargs))
    return found


def extract_text_tool_calls(content: str, known_tools: set[str]) -> tuple[list[ToolCall], str]:
    """Recover tool calls a model wrote as text when native calling slipped."""
    calls: list[ToolCall] = []
    cleaned = content or ""

    def add(name: str, args: Any) -> None:
        calls.append(ToolCall(
            id=f"call_{uuid.uuid4().hex[:12]}",
            name=_canonical_tool(name, known_tools),
            arguments=json.dumps(_clean_args(args)),
        ))

    # Liquid's documented default is a Python list of keyword calls. Parse only
    # literal data, never execute Python or recursively interpret nested calls.
    for match in list(_LIQUID_TOOL.finditer(cleaned)):
        import ast
        batch = []
        try:
            tree = ast.parse(match.group(1).strip(), mode="eval").body
            if not isinstance(tree, ast.List) or not tree.elts or len(tree.elts) > 32:
                raise ValueError("Expected a bounded list of function calls")
            for node in tree.elts:
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.args:
                    raise ValueError("Expected named tools and keyword arguments")
                if any(kw.arg is None for kw in node.keywords) or len({kw.arg for kw in node.keywords}) != len(node.keywords):
                    raise ValueError("Expanded or duplicate arguments are unsupported")
                kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords}
                json.dumps(kwargs)  # Reject non-JSON literal types such as sets/bytes.
                batch.append((node.func.id, kwargs))
        except (SyntaxError, ValueError, TypeError, RecursionError):
            # Feed the same argument-error path as malformed native calls. Never
            # execute a partially recovered batch when another member is invalid.
            calls.append(ToolCall(f"call_{uuid.uuid4().hex[:12]}", "invalid_tool_call", "Invalid Liquid tool-call syntax"))
        else:
            for name, args in batch:
                add(name, args)
        cleaned = cleaned.replace(match.group(0), "")

    for index, pattern in enumerate(_TEXT_TOOL_PATTERNS):
        for match in list(pattern.finditer(cleaned)):
            payload = _repair_json(match.group(match.lastindex or 1))
            if isinstance(payload, dict) and isinstance(payload.get("function"), dict):
                payload = payload["function"]  # {"function": {"name": …, "arguments": …}}
            if not isinstance(payload, dict):
                continue
            name_key = next((k for k in _NAME_KEYS if isinstance(payload.get(k), str) and payload.get(k).strip()), "")
            name = str(payload.get(name_key) or "").strip()
            args_key = next((k for k in _ARGS_KEYS if k in payload), "")
            # A ```json``` block may just be example JSON in an answer: only a known tool with arguments counts.
            # "command" names the tool only beside an arguments object ({"command": "ls"} is a terminal argument).
            if index == 2 and (_canonical_tool(name, known_tools) not in known_tools or not args_key):
                continue
            if name_key == "command" and not args_key:
                continue
            if not name:
                continue
            args = payload.get(args_key, {}) if args_key else {}
            if isinstance(args, str):
                args = _repair_json(args) or {}
            add(name, args)
            cleaned = cleaned.replace(match.group(0), "")
    for match in list(_GEMMA_CALL.finditer(cleaned)):
        add(match.group(1), _gemma_args(match.group(2)))
        cleaned = cleaned.replace(match.group(0), "")
    for pattern in _PY_CALL_BLOCKS:
        for match in list(pattern.finditer(cleaned)):
            for name, args in _py_calls(match.group(1)):
                add(name, args)
            cleaned = cleaned.replace(match.group(0), "")
    for match in list(_PIPE_TOOL.finditer(cleaned)):
        add(match.group(1), _repair_json(match.group(2)) or {})
        cleaned = cleaned.replace(match.group(0), "")
    for match in list(_DEEPSEEK_CALL.finditer(cleaned)):
        add(match.group(1), _repair_json(match.group(2)) or {})
        cleaned = cleaned.replace(match.group(0), "")
    if calls:
        cleaned = _DEEPSEEK_WRAPPER.sub("", cleaned)
    return calls, cleaned.strip()


class ChatClient:
    """Streams one model turn and reports reasoning/text deltas as they arrive."""

    def __init__(self, endpoint: Endpoint, *, reasoning_effort: str = "") -> None:
        from agent.cloud_providers import cloud_headers
        self.endpoint = endpoint
        # "none" turns thinking off (LM Studio honors it for Gemma/Qwen);
        # low/medium/high set its depth. Dropped automatically if rejected.
        self._effort, self._call_effort = reasoning_effort, threading.local()
        self._refused_efforts: set[tuple[str, str]] = set()     # (model, effort), learned once for every thread
        self._live = None
        self._costs = threading.local()
        self.on_audio = None
        timeout = settings.request_timeout_seconds()
        self._http = httpx.Client(
            base_url=endpoint.base_url,
            timeout=httpx.Timeout(timeout, connect=15.0),
            headers=(cloud_headers("anthropic", endpoint.api_key) if endpoint.provider == "anthropic" else {"Authorization": f"Bearer {endpoint.api_key or 'not-needed'}"}) | {"Content-Type": "application/json"},
        )

    @property
    def partial(self) -> Optional[dict[str, int]]:
        """What this thread's current call has cost so far ("prompt" and "completion" as the provider reports them,
        "chars" that arrived), for a call that ends without a reply. None until the provider accepts it: a refusal
        costs nothing. Per thread, because agents answering side by side in a group share one client."""
        return getattr(self._costs, "partial", None)

    @partial.setter
    def partial(self, value: Optional[dict[str, int]]) -> None:
        self._costs.partial = value

    def error_arrived(self) -> None:
        """The stream sent an error. If nothing came before it, the provider never began a reply and bills nothing."""
        if self.partial is not None and not any(self.partial.values()):
            self.partial = None

    def close(self) -> None:
        if self._live is not None:
            self._live.close()
            self._live = None
        try:
            self._http.close()
        except Exception:
            pass

    @property
    def reasoning_effort(self) -> str:
        """The effort of this thread's calls. Per thread, because agents answering side by side in a group share one
        client, and the loop changes it for a single call ("none": no new thinking phase). A cloud model that always
        thinks would refuse "none" and gets its lowest effort. One the server already refused is not sent again: ""."""
        effort = getattr(self._call_effort, "value", self._effort)
        if effort == "none" and not self.endpoint.local:
            controls = thinking_controls(self.endpoint.provider, self.endpoint.model, False)
            effort = "low" if controls["supported"] and not controls["toggle"] else "none"
        return "" if (self.endpoint.model, effort) in self._refused_efforts else effort

    @reasoning_effort.setter
    def reasoning_effort(self, value: str) -> None:
        self._call_effort.value = value

    def _prepare_window(self) -> None:
        """Serve the owner's chosen window: point the request at the model variant that has it (once)."""
        endpoint = self.endpoint
        if endpoint.local:
            # The whole turn owns the inference gate, including the handoff and stream.
            from agent.lean import gpu_handoff
            gpu_handoff.before_call(endpoint)
        if endpoint.wire or not endpoint.want_context or endpoint.provider != "ollama" or not endpoint.local:
            return
        from agent import context_windows
        endpoint.wire = context_windows.served_model(endpoint.base_url, endpoint.model, endpoint.want_context)
        if not endpoint.wire:
            endpoint.want_context = 0   # couldn't be made: use the server's own window, and don't retry every call

    @admitted
    def stream_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Optional[list[dict[str, Any]]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_content: Optional[Callable[[str], None]] = None,
        cancel: Optional[threading.Event] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        detect_repetition: bool = True,
        tool_choice: Optional[str] = None,
    ) -> ModelTurn:
        from agent.lean.observations import hydrate
        # The one way out to every provider. Half a character, e.g. from the model's own reply, can't be sent as UTF-8.
        messages = whole_messages(messages)
        has_visual = any(message.get("observations") for message in messages)
        profile = capability_profile(self.endpoint.provider, self.endpoint.model)
        # A text-only model never gets pixels: the turn goes on with a note that says so, so the
        # agent can tell the user it can't look at the screenshot (owner, 15 Dec 2026), not an error.
        if has_visual and profile.get("vision") is False:
            self._text_only = True
        raw_messages = messages
        # A model that is text-only, or already refused an image in this chat, gets text notes instead.
        messages = hydrate(messages, images=not getattr(self, "_text_only", False),
                           inline_tool=self.endpoint.provider == "anthropic")
        prefetched = getattr(self, "_prefetched_turn", None)
        if prefetched is not None:
            self._prefetched_turn = None
            from agent.live_voice import schema_fingerprint
            if schema_fingerprint(tools or []) != self._prefetched_schema:
                raise ProviderError(409, "Voice tools changed during capture. Please speak again.", "gemini")
            if on_content and prefetched.content:
                on_content(prefetched.content)
            if on_reasoning and prefetched.reasoning:
                on_reasoning(prefetched.reasoning)
            if self.on_audio:
                for packet in prefetched.audio:
                    self.on_audio(packet)
            self.live_input = None
            self.live_keep_open = False
            if not prefetched.tool_calls and self._live is not None:
                self._live.close()
                self._live = None
            return prefetched
        from agent import privacy

        try:
            # Private/Offline mode: a model outside your machines would receive the whole conversation.
            privacy.require("models", self.endpoint.base_url)
        except privacy.PrivacyBlocked as exc:
            blocked = ProviderError(403, str(exc), self.endpoint.provider)
            blocked.args = (str(exc),)  # the privacy reason as it is, not dressed as an HTTP error
            raise blocked from None
        if not self.endpoint.local and not self.endpoint.api_key.strip():
            raise ProviderError(401, "No API key saved. Add it in Settings → Models.", self.endpoint.provider)
        if not self.endpoint.local and self.endpoint.model in ("", "default"):
            raise ProviderError(422, "Select an API model in Settings → Models.", self.endpoint.provider)
        if self.endpoint.provider == "anthropic":
            from agent.lean.cloud_streams import anthropic_turn
            return anthropic_turn(self, messages, tools, on_reasoning, on_content, cancel, max_tokens)
        if self.endpoint.provider == "gemini" and any(s in self.endpoint.model.lower() for s in ("live", "native-audio")):
            from agent.lean.cloud_streams import gemini_live_turn
            return gemini_live_turn(self, messages, tools, on_reasoning, on_content, cancel, max_tokens)
        from agent.cloud_providers import chat_transport
        if not self.endpoint.local and chat_transport(self.endpoint.provider, self.endpoint.model) == "responses":
            from agent.lean.responses_stream import responses_turn
            return responses_turn(self, messages, tools, on_reasoning, on_content, cancel, max_tokens)
        # Provider-specific metadata is only meaningful to its own adapter.
        messages = _chat_history(messages, self.endpoint)
        self._prepare_window()
        body: dict[str, Any] = {
            "model": self.endpoint.wire_model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": min(int(max_tokens or settings.max_output_tokens(self.endpoint)), settings.max_output_tokens(self.endpoint)),
        }
        reasoning_model = self.endpoint.provider == "openai" and self.endpoint.model.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))
        if self.endpoint.provider == "openai":
            body["max_completion_tokens"] = body.pop("max_tokens")
        if temperature is not None and not reasoning_model:
            body["temperature"] = temperature
        if tools:
            body["tools"] = tools
            # "none": the list stays in the prompt, where the server has already read it, and no tool may be called.
            body["tool_choice"] = "none" if tool_choice == "none" else "auto"
        if self.reasoning_effort:
            if self.endpoint.local and profile.get("thinking_control") == "chat_template":
                body["chat_template_kwargs"] = {"enable_thinking": self.reasoning_effort != "none"}
            else:
                body["reasoning_effort"] = self.reasoning_effort
        try:
            return self._stream(body, on_reasoning, on_content, cancel, detect_repetition)
        except ProviderError as exc:
            if has_visual and not getattr(self, "_text_only", False) and _rejects_images(exc):
                # Text-only local models (and some APIs) refuse image parts. Keep the turn
                # going with a note so the agent says it can't see, instead of failing.
                logger.info("Model rejected image input; retrying with text notes")
                self._text_only = True
                body["messages"] = _chat_history(hydrate(raw_messages, images=False), self.endpoint)
                return self._stream(body, on_reasoning, on_content, cancel, detect_repetition)
            if "reasoning_effort" in body and exc.status == 400 and "reason" in exc.detail.lower():
                logger.info("Provider rejected reasoning_effort; retrying without it")
                self._refused_efforts.add((self.endpoint.model, body.pop("reasoning_effort")))
                return self._stream(body, on_reasoning, on_content, cancel, detect_repetition)
            raise

    def _stream(
        self,
        body: dict[str, Any],
        on_reasoning: Optional[Callable[[str], None]],
        on_content: Optional[Callable[[str], None]],
        cancel: Optional[threading.Event],
        detect_repetition: bool = True,
    ) -> ModelTurn:
        turn = ModelTurn()
        scrubber = ThinkTagScrubber()
        partial_calls: dict[int, dict[str, Any]] = {}
        call_ids: dict[str, int] = {}
        call_indexes: dict[int, int] = {}
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        protocol_reasoning: list[str] = []
        # The interactive loop handles retraction and recovery. Side calls such
        # as compaction have no transcript to retract and use their own limits.
        repetition = _RepeatedProse() if self.endpoint.local and on_content and detect_repetition else None
        done = False

        def emit_reasoning(text: str) -> None:
            if text:
                reasoning_parts.append(text)
                if on_reasoning:
                    on_reasoning(text)

        def emit_content(text: str) -> None:
            if text:
                content_parts.append(text)
                if on_content:
                    on_content(text)

        with self._http.stream("POST", "/chat/completions", json=body) as response:
            if response.status_code >= 400:
                detail = response.read().decode("utf-8", errors="ignore")[:800]
                raise ProviderError(response.status_code, detail.replace(self.endpoint.api_key, "[redacted]") if self.endpoint.api_key else detail, self.endpoint.provider)
            seen = self.partial = {"prompt": 0, "completion": 0, "chars": 0}
            for line in response.iter_lines():
                if cancel is not None and cancel.is_set():
                    turn.finish_reason = "cancelled"
                    break
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    done = True
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    # Kept, not skipped: without it a broken reply looks like an empty one.
                    err = chunk["error"]
                    turn.stream_error = str(err.get("message") if isinstance(err, dict) else err)[:300]
                    self.error_arrived()
                    continue
                self.partial = seen
                usage = chunk.get("usage")
                if isinstance(usage, dict):
                    turn.usage = {
                        "prompt": int(usage.get("prompt_tokens") or 0),
                        "completion": int(usage.get("completion_tokens") or 0),
                        "total": int(usage.get("total_tokens") or 0),
                    }
                    seen.update(prompt=turn.usage["prompt"], completion=turn.usage["completion"])
                stalled = False
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if isinstance(delta.get("reasoning_content"), str):
                        protocol_reasoning.append(delta["reasoning_content"])
                    emit_reasoning(str(delta.get("reasoning_content") or delta.get("reasoning") or ""))
                    text = delta.get("content")
                    seen["chars"] += len(str(delta.get("reasoning_content") or delta.get("reasoning") or "")) + len(str(text or ""))
                    if isinstance(text, str) and text:
                        visible, hidden = scrubber.feed(text)
                        emit_reasoning(hidden)
                        emit_content(visible)
                        if repetition and not partial_calls and not delta.get("tool_calls"):
                            stalled |= repetition.feed(visible)
                    for fragment in delta.get("tool_calls") or []:
                        # OpenAI streams an index; Gemini can omit it entirely.
                        # Keep distinct IDs separate instead of treating every
                        # unindexed call as index zero and concatenating names/JSON.
                        call_id = str(fragment.get("id") or "")
                        wire_index = fragment.get("index")
                        wire_index = int(wire_index) if wire_index is not None else None
                        function = fragment.get("function") or {}
                        index = call_ids.get(call_id) if call_id else None
                        if index is None and wire_index in call_indexes:
                            candidate = call_indexes[wire_index]
                            prior_id = partial_calls[candidate]["id"]
                            if not call_id or not prior_id or call_id == prior_id:
                                index = candidate
                        if index is None:
                            if call_id or wire_index is not None or function.get("name"):
                                index = len(partial_calls)
                            elif len(partial_calls) == 1:
                                index = next(iter(partial_calls))
                            else:
                                raise ProviderError(502, "Tool-call fragment has no ID or index; cannot safely associate its arguments with a tool.", self.endpoint.provider)
                        slot = partial_calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        if wire_index is not None:
                            call_indexes[wire_index] = index
                        if call_id:
                            call_ids[call_id] = index
                            slot["id"] = call_id
                        if fragment.get("extra_content"):
                            slot["extra_content"] = {**slot.get("extra_content", {}), **fragment["extra_content"]}
                        if function.get("name"):
                            name = str(function["name"])
                            if name != slot["name"]:
                                slot["name"] += name
                        if function.get("arguments"):
                            slot["arguments"] += str(function["arguments"])
                            seen["chars"] += len(str(function["arguments"]))
                    if choice.get("finish_reason"):
                        turn.finish_reason = end_reason(choice["finish_reason"])
                if stalled and not partial_calls and not turn.finish_reason:
                    turn.finish_reason = "repeated_prose"
                    break

        visible, hidden = scrubber.flush()
        emit_reasoning(hidden)
        emit_content(visible)
        turn.content = "".join(content_parts)
        turn.reasoning = "".join(reasoning_parts)
        turn.incomplete = bool(turn.stream_error) or not turn.finish_reason
        server = (str(self.endpoint.base_url), str(self.endpoint.wire_model))
        if done or turn.finish_reason not in {"", "cancelled", "repeated_prose"}:
            _MARKS_THE_END.add(server)
        elif not turn.finish_reason:
            turn.broke_off = server in _MARKS_THE_END
        if partial_calls and turn.finish_reason == "length":
            # The model reached its output limit inside a tool call. The server is fine and the stream ended normally;
            # reporting it as an outage (HTTP 502, "overloaded") sent the owner to wait for a provider that was never
            # down (Qwen4, 13 December 2026). Nothing is run from half a call; the loop asks for the call again.
            raise ToolCallCutOff([str(partial_calls[index]["name"]).strip() or "a tool" for index in sorted(partial_calls)])
        if partial_calls and turn.finish_reason not in {"tool_calls", "stop", "cancelled"}:
            raise ProviderError(502, "Tool-call stream did not finish completely; no tool calls from this turn were executed.", self.endpoint.provider)
        for index in sorted(partial_calls):
            slot = partial_calls[index]
            if not slot["name"]:
                continue
            turn.tool_calls.append(ToolCall(
                id=slot["id"] or f"call_{uuid.uuid4().hex[:12]}",
                name=slot["name"].strip(),
                arguments=slot["arguments"],
                extra_content=slot.get("extra_content") or {},
            ))
        profile = capability_profile(self.endpoint.provider, self.endpoint.model)
        if self.endpoint.local and profile.get("reasoning_history") == "reasoning_content" and protocol_reasoning:
            turn.provider_state = {**provider_affinity(self.endpoint, "chat_completions"),
                                   "reasoning_content": "".join(protocol_reasoning)}
        logger.debug(
            "Lean model turn finish={} content={} reasoning={} tools={}",
            turn.finish_reason, len(turn.content), len(turn.reasoning),
            [call.name for call in turn.tool_calls],
        )
        return turn


def _rejects_images(exc: "ProviderError") -> bool:
    """The provider refused image input (not a general failure)."""
    text = exc.detail.lower()
    return exc.status in {400, 415, 422, 500} and any(word in text for word in ("image", "vision", "multimodal", "mmproj"))


# A server's refusal of a request longer than its window (#336). llama-server answers HTTP 400 "request (8203 tokens)
# exceeds the available context size (8192 tokens)", type exceed_context_size_error; no context-length words in it.
_OVERFLOW_MARKERS = ("context length", "n_ctx", "context window", "too many tokens", "maximum context",
                     "exceeds the available context size", "exceed_context_size", "context size exceeded",
                     "prompt is too long", "input is too long")
_WINDOW_IN_REFUSAL = re.compile(r"available context size \((\d+) tokens\)|\"n_ctx\"\s*:\s*(\d+)"
                                r"|maximum context length is (\d+)", re.I)


def is_context_overflow(detail: str) -> bool:
    text = str(detail or "").lower()
    return any(marker in text for marker in _OVERFLOW_MARKERS)


class ProviderError(RuntimeError):
    def __init__(self, status: int, detail: str, provider: str = "") -> None:
        from agent.cloud_providers import provider_error
        super().__init__(provider_error(provider, status, detail) if provider else f"Model provider returned HTTP {status}: {detail}")
        self.status = status
        self.detail = detail

    @property
    def context_overflow(self) -> bool:
        return is_context_overflow(self.detail)

    @property
    def window(self) -> int:
        """The window the server says it has, when its refusal names one (llama-server: "exceeds the available
        context size (8192 tokens)", "n_ctx":8192; OpenAI-style: "maximum context length is 8192"), else 0."""
        found = _WINDOW_IN_REFUSAL.search(self.detail or "")
        return int(next(g for g in found.groups() if g)) if found else 0


class ToolCallCutOff(ProviderError):
    """The reply reached its output limit (finish_reason "length") while a tool call was still being written.

    Still a ProviderError, so a caller that knows nothing of it treats the turn as failed and runs no half call, as
    before. But it is not an outage and its text says so: the loop asks for the call again (agent/lean/loop.py).
    """

    def __init__(self, tools: list[str]) -> None:
        self.tools = list(tools) or ["a tool"]
        detail = (f"The reply reached the output limit inside a tool call ({', '.join(self.tools)}); no tool calls from "
                  "this turn were executed. The model server is working.")
        RuntimeError.__init__(self, detail)
        self.status = 502
        self.detail = detail
