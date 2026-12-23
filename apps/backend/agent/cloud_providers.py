"""Cloud endpoints and account-scoped model discovery; no keys leave the backend."""
from __future__ import annotations

from typing import Any
import re
import threading
import httpx
from config import config

CLOUD_PROVIDERS = ("openai", "gemini", "anthropic", "xai")
CLOUD_LABELS = {"openai": "OpenAI", "gemini": "Google Gemini", "anthropic": "Claude", "xai": "Grok"}
BASE_URLS = {"openai": "https://api.openai.com/v1", "gemini": "https://generativelanguage.googleapis.com/v1beta/openai", "anthropic": "https://api.anthropic.com/v1", "xai": "https://api.x.ai/v1"}
_GEMINI_SPECIALIZED = ("imagen", "veo", "embedding", "tts", "lyria", "image", "transcribe", "translate", "omni-", "robotics")


# The effort values each Claude model takes (platform.claude.com/docs/en/build-with-claude/effort, 22 December 2026).
_CLAUDE_EFFORTS = (
    (r"(?:fable|mythos)-5(?:-[12])?|(?:opus|sonnet)-5(?:-[56])?|haiku-5-5|opus-4-[78]", ("low", "medium", "high", "xhigh", "max")),
    (r"mythos-preview|(?:opus|sonnet)-4-6", ("low", "medium", "high", "max")),
    (r"opus-4-5", ("low", "medium", "high")),
)
# OpenAI models that take the effort "none" (their pages under developers.openai.com/api/docs/models, same day).
# The others don't list it: GPT-6 Astra, 6.1 Sol and both 6.2 models refuse it, and an unknown one gets "low" instead.
_OPENAI_CAN_STOP = re.compile(r"gpt-(?:5\.[1256]|5\.4(?:-mini|-nano)?|5\.6-(?:sol|luna|terra)|6-sol|6-luna|6\.1-terra)(?:-\d{4}-\d\d-\d\d)?")


def anthropic_efforts(model: str) -> tuple[str, ...]:
    """The effort values this Claude model documents; none for an unknown release, which keeps its default."""
    return next((efforts for names, efforts in _CLAUDE_EFFORTS
                 if re.fullmatch(rf"claude-(?:{names})(?:-\d{{8}})?", str(model).lower())), ())


def anthropic_effort_supported(model: str) -> bool:
    return bool(anthropic_efforts(model))


def anthropic_effort(model: str, effort: str, otherwise: str) -> str:
    """Echo's extra_high, max and ultra as this Claude model's own value, or `high` where it has no such level."""
    wanted = {"extra_high": "xhigh", "max": "max", "ultra": "max"}.get(effort, otherwise)
    return wanted if wanted in anthropic_efforts(model) else "high"


def openai_can_stop_thinking(model: str) -> bool:
    return bool(_OPENAI_CAN_STOP.fullmatch(str(model).lower()))

def cloud_config(provider: Any):
    return getattr(config, str(getattr(provider, "value", provider)))

def cloud_headers(provider: str, key: str) -> dict[str, str]:
    if provider == "gemini":
        return {"x-goog-api-key": key}
    if provider == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        workspace = str(config.anthropic.workspace_id or "").strip()
        if workspace:
            headers["anthropic-workspace-id"] = workspace
        return headers
    return {"Authorization": f"Bearer {key}"}

def default_cloud_provider() -> str:
    selected = str(config.default_cloud_provider or "openai")
    ready = [p for p in CLOUD_PROVIDERS if cloud_config(p).api_key.strip()]
    # An explicit selection must not silently route a chat to another company.
    return selected if selected in CLOUD_PROVIDERS else (ready[0] if ready else "openai")

def provider_error(provider: str, status: int, detail: str = "") -> str:
    label = CLOUD_LABELS.get(provider, provider)
    key = str(cloud_config(provider).api_key or "") if provider in CLOUD_PROVIDERS else ""
    from agent.lean.policy import redact_secrets
    safe = redact_secrets(detail.replace(key, "[redacted]") if key else detail)
    category = cloud_error_category(status, safe)
    remedies = {
        "authentication": "API key rejected. Check the saved key and any account/IP restrictions.",
        "billing": "API credits or spending limit exhausted. Check API billing; retrying will not restore access.",
        "region": "API access is unavailable in this region. Check the provider's supported regions.",
        "permission": "Access denied. Check API key permissions and this account's access to the selected model.",
        "rate_limit": "Request rate limit reached. Wait briefly and reduce request frequency.",
        "model": "Model or endpoint unavailable. Refresh models and use an API model supported by this chat transport.",
        "overloaded": "Provider temporarily unavailable or overloaded. Try again shortly.",
        "request": "Request rejected. Check the selected model and its supported parameters.",
        "context": ("The request is longer than the model's context window. EchoSpeak trims the conversation and "
                    "tries again; if it still doesn't fit, serve the model with a larger window (16K or more)."),
    }
    message = remedies.get(category, "Provider request failed.")
    if provider == "gemini" and "access_token_type_unsupported" in safe.lower():
        message = "Google rejected the saved credential type. Save a Gemini Developer API key from Google AI Studio, then refresh the model catalog and select an API model ID."
    return f"{label}: {message} (HTTP {status})." + (f" Details: {safe[:500]}" if safe else "")


def cloud_error_category(status: int, detail: str = "") -> str:
    low = detail.lower()
    if any(word in low for word in ("unsupported_country", "unsupported region", "country, region", "location is not supported")):
        return "region"
    if status == 402 or any(word in low for word in ("insufficient_quota", "billing_hard_limit", "credit balance", "exceeded your current quota", "spending limit", "billing_not_enabled")):
        return "billing"
    if status == 401 or any(word in low for word in ("api key not valid", "invalid_api_key", "reported as leaked", "unauthenticated")):
        return "authentication"
    if status == 403:
        return "permission"
    if status == 429:
        return "rate_limit"
    if status == 404 or any(word in low for word in ("model_not_found", "not supported in the v1", "not supported on this endpoint")):
        return "model"
    if status in (408, 500, 502, 503, 504, 529):
        return "overloaded"
    from agent.lean.provider import is_context_overflow
    if is_context_overflow(detail):
        return "context"  # a request longer than the model's window (#336), not a wrong model or parameter
    return "request"


def chat_model_issue(provider: str, model: str) -> str:
    low = model.lower()
    if not model or model == "default":
        return "Select an exact API model ID first."
    if len(model) > 200 or any(ch.isspace() for ch in model):
        return "Use an API model ID, rather than its display name."
    if provider in {"openai", "xai"} and not _model_entry(provider, {"id": model})["chat"]:
        return "This is a specialized model or requires a different endpoint; select a supported chat model."
    if provider == "gemini" and any(word in low for word in _GEMINI_SPECIALIZED):
        return "Choose a general text or conversational Live model for chat; this model requires a specialized media/task endpoint."
    return ""

def _model_entry(provider: str, item: dict) -> dict:
    model = str(item.get("id") or item.get("name") or "").removeprefix("models/")
    low = model.lower()
    methods = item.get("supportedGenerationMethods") or []
    live = provider == "gemini" and ("bidiGenerateContent" in methods or "live" in low or "native-audio" in low)
    chat = True
    reason = ""
    if provider == "gemini":
        chat = live or "generateContent" in methods
        if any(s in low for s in _GEMINI_SPECIALIZED):
            chat = False
    elif provider == "openai":
        chat = not any(s in low for s in ("embedding", "whisper", "tts", "dall-e", "image", "realtime", "audio", "moderation", "transcribe", "sora", "search", "codex", "-pro", "gpt-live")) and low.startswith(("gpt-", "chatgpt-", "o1", "o3", "o4"))
    elif provider == "xai":
        chat = not any(s in low for s in ("image", "video", "imagine", "embed", "voice"))
    if not chat:
        reason = "Specialized model; unavailable in the chat picker"
    # Gemini names its limits inputTokenLimit/outputTokenLimit; Anthropic's Models API uses
    # max_input_tokens/max_tokens (either may be null). First present value wins.
    limits: dict[str, int] = {}
    for source, target in (("inputTokenLimit", "context_limit"), ("max_input_tokens", "context_limit"),
                           ("outputTokenLimit", "output_limit"), ("max_tokens", "output_limit")):
        value = item.get(source)
        if target not in limits and isinstance(value, int) and not isinstance(value, bool) and value > 0:
            limits[target] = value
    return {"id": model, "name": item.get("displayName") or item.get("display_name") or model, "chat": chat, "live": live,
            "transport": "gemini_live" if live else chat_transport(provider, model),
            "validated": False, "reason": reason, **limits}

def chat_transport(provider: str, model: str) -> str:
    """Route only documented families; compatible hosts keep their own contract."""
    if provider == "openai" and str(model).lower().startswith("gpt-6"):
        return "responses"
    return "anthropic_messages" if provider == "anthropic" else "chat_completions"


_DISCOVERED_LIMITS: dict[str, dict[str, int]] = {}
_CATALOG_TRIED: set[str] = set()
_LIMITS_LOCK = threading.Lock()


def _remember_limits(provider: str, entries: Any) -> None:
    with _LIMITS_LOCK:
        for entry in entries:
            limits = {k: entry[k] for k in ("context_limit", "output_limit") if entry.get(k)}
            if entry.get("id") and limits:
                _DISCOVERED_LIMITS[f"{provider}:{entry['id']}"] = limits


def discovered_limits(provider: str, model: str, fetch: bool = True) -> dict[str, int]:
    """Token limits the provider's own model catalog reported for this model, else {}.

    Without this, cloud models fell through to settings.context_tokens' 64000 fallback
    (shown as "62K") and the trimmer rewrote history a 1M-window model never needed trimmed.
    The catalog is fetched at most once per provider per process; failures are not retried.
    """
    if provider not in CLOUD_PROVIDERS or not model:
        return {}
    key = f"{provider}:{model}"
    with _LIMITS_LOCK:
        found = _DISCOVERED_LIMITS.get(key)
        tried = provider in _CATALOG_TRIED
        if found is None and fetch and not tried:
            _CATALOG_TRIED.add(provider)
    if found is None and fetch and not tried:
        try:
            list_cloud_models(provider)
        except Exception:  # never let a catalog problem break a turn
            pass
        with _LIMITS_LOCK:
            found = _DISCOVERED_LIMITS.get(key)
    return dict(found or {})


def list_cloud_models(provider: str, api_key: str | None = None) -> dict:
    key = str(api_key if api_key and api_key != "***" else cloud_config(provider).api_key).strip()
    result = {"provider": provider, "models": [], "catalog": [], "reachable": False, "message": ""}
    if not key or key == "***":
        result["message"] = f"Save your {CLOUD_LABELS[provider]} API key to load its available models."
        return result
    headers = cloud_headers(provider, key)
    url = f"{BASE_URLS[provider]}/models"
    if provider == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
    entries: dict[str, dict] = {}
    params: dict = {"pageSize": 1000} if provider == "gemini" else ({"limit": 1000} if provider == "anthropic" else {})
    try:
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            seen: set[str] = set()
            for _ in range(100):
                response = client.get(url, headers=headers, params=params)
                if response.status_code >= 400:
                    result["message"] = provider_error(provider, response.status_code, response.text.replace(key, "[redacted]"))
                    return result
                data = response.json()
                for item in data.get("models" if provider == "gemini" else "data", []):
                    entry = _model_entry(provider, item)
                    if entry["id"]:
                        entries[entry["id"]] = entry
                token = data.get("nextPageToken") if provider == "gemini" else (data.get("last_id") if data.get("has_more") else None)
                if not token:
                    break
                if token in seen:
                    raise ValueError("Repeated model catalog page")
                seen.add(token)
                params["pageToken" if provider == "gemini" else "after_id"] = token
            else:
                raise ValueError("Model catalog exceeded pagination limit")
        _remember_limits(provider, entries.values())
        result.update(catalog=sorted(entries.values(), key=lambda m: m["id"]), models=sorted(m["id"] for m in entries.values() if m["chat"]), reachable=True)
        result["message"] = f"Catalog reachable · {len(entries)} models listed · {len(result['models'])} chat candidates. Selected-model response not tested."
    except (httpx.HTTPError, ValueError, TypeError):
        result["message"] = f"Couldn't load {CLOUD_LABELS[provider]} models. Check your internet connection and API key, then refresh."
    return result


def test_cloud_model(provider: str, model: str = "", api_key: str | None = None) -> dict:
    """Check an isolated tool round-trip through chat, without real tool execution."""
    from agent.lean.provider import ChatClient, Endpoint, ProviderError, reasoning_effort_for
    import threading
    key = str(api_key if api_key and api_key != "***" else cloud_config(provider).api_key).strip()
    model = str(model or cloud_config(provider).model or "").strip().removeprefix("models/")
    result = {"ok": False, "check": "generation", "model": model, "error_code": "", "message": ""}
    issue = chat_model_issue(provider, model)
    if issue or not key or key == "***":
        return {**result, "error_code": "configuration", "message": issue or "Save an API key first."}
    endpoint = Endpoint(BASE_URLS[provider], key, model, provider, False)
    client = ChatClient(endpoint, reasoning_effort=reasoning_effort_for(endpoint, False, "medium"))
    names = {"echospeak_check_alpha", "echospeak_check_beta"}
    tools = [{"type": "function", "function": {
        "name": name, "description": "Harmless connection check returning OK. It does not access files, services or media.",
        "parameters": {"type": "object", "properties": {"token": {"type": "string", "enum": ["OK"]}}, "required": ["token"]},
    }} for name in sorted(names)]
    messages = [{"role": "user", "content": "Call both echospeak_check_alpha and echospeak_check_beta with token OK, preferably together. After both results, reply with just OK."}]
    # Bound both the HTTP timeout and Live adapter deadline without changing saved settings.
    client._http.timeout = httpx.Timeout(25, connect=10)
    client.live_timeout = 25
    cancel = threading.Event()
    timer = threading.Timer(25, cancel.set)
    timer.start()
    try:
        checked: set[str] = set()
        for _ in range(3):
            turn = client.stream_turn(messages, tools=tools, max_tokens=512, cancel=cancel)
            if cancel.is_set():
                break
            if not turn.tool_calls:
                if checked == names and turn.content.strip():
                    return {**result, "ok": True, "message": f"{CLOUD_LABELS[provider]} · {model} responded and completed a harmless tool round-trip through EchoSpeak's chat adapter. Files, commands and media were not tested."}
                break
            calls = []
            for call in turn.tool_calls:
                args, error = call.parsed_arguments()
                if call.name not in names or error or args != {"token": "OK"}:
                    return {**result, "error_code": "tool_compatibility", "message": "The model returned an invalid connection-check tool call. Chat tool compatibility is not validated; no real tools ran."}
                calls.append({"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}, **({"extra_content": call.extra_content} if call.extra_content else {})})
            messages.append({"role": "assistant", "content": turn.content or "", "tool_calls": calls, **({"provider_blocks": turn.provider_blocks} if turn.provider_blocks else {}), **({"provider_state": turn.provider_state} if turn.provider_state else {})})
            for call in turn.tool_calls:
                # Synthetic results only: never enter Toolbox, MCP or an action handler.
                messages.append({"role": "tool", "tool_call_id": call.id, "content": "OK"})
                checked.add(call.name)
        return {**result, "error_code": "tool_compatibility", "message": "The model did not finish the bounded text-and-tool check. Chat tool compatibility is not validated; no real tools ran."}
    except ProviderError as exc:
        return {**result, "error_code": cloud_error_category(exc.status, exc.detail), "message": str(exc).replace(key, "[redacted]")}
    except (httpx.HTTPError, TimeoutError, OSError):
        return {**result, "error_code": "network", "message": "Response test could not reach the provider or timed out. Check your connection."}
    finally:
        timer.cancel()
        client.close()
