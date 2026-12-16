"""Tools for models whose server never shows them the tool definitions.

The OpenAI-compatible `tools` field only reaches a model if its chat template renders it. Ollama's
deepseek-r1:8b template doesn't (it formats past calls and results, but never the definitions), so
the model got a system prompt about tools it could not see, and answered "The script printed
Total: 4,285.75" without running anything (harness evaluation, 15 Nov 2026).

Detected from evidence, for any model: the server's own prompt count after a call with tools. If it
matches the messages alone, the definitions weren't rendered. From then on, that endpoint's calls
carry a compact catalog and one calling convention in the system message, and the loop's existing
text-call parser (provider.extract_text_tool_calls) reads `<tool_call>{...}</tool_call>`.

The size check alone misfired on llama.cpp-served Qwen4 (owner turn, 15 Dec 2026): its tokenizer counts about 0.71
of EchoSpeak's character estimate, so 8,929 counted of 12,521 estimated looked like dropped definitions, though the
reply was a native call to one of the tools. The reply was discarded and every later call carried the catalog on
top of the native tools (~670 tokens a call) until the backend restarted.

One count can't tell a 0.71x tokenizer that rendered the tools from a ~1x tokenizer that dropped them: both explain
it. So the check decides only on evidence that the tokenizer's ratio can't explain away:

1. A native call to a tool that was sent: the model could only name it from the definitions. Rendered.
2. One call's count outside every plausible ratio: below MIN_RATIO x (estimate with tools) means missing, above
   MAX_RATIO x (estimate without) means rendered.
3. Otherwise, two calls with the same tools: their difference fits the ratio from the messages alone (the tools
   cancel out), and the count is compared with ratio x (messages) and ratio x (messages + tools): missing only
   when it lies nearer the first.

Until then there is no verdict: the reply is kept and no catalog is added. A "missing" verdict is measured again
after RECHECK_SECONDS instead of held for the backend's lifetime; a "rendered" one is kept.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

# Tool definitions must add at least this many estimated tokens to be measurable at all.
MIN_TOOL_TOKENS = 300
# The server's count over EchoSpeak's character estimate (chars / 3.4) on the same text, for any tokenizer seen:
# Qwen4 and Qwen 3.5 9B about 0.70, qwen3.5:9b on short prompts up to 1.2, digit-heavy text up to 1.3. A count
# below MIN_RATIO x the estimate with tools can't include them; above MAX_RATIO x the estimate without, it must.
# deepseek-r1:8b's dropped tools counted 0.587 of the estimate with them (2,699 of ~4,600), just under MIN_RATIO.
MIN_RATIO = 0.6
MAX_RATIO = 1.45
# Two calls fit the ratio only when their messages differ by at least this many estimated tokens.
MIN_FIT_TOKENS = 200
# A "missing" verdict is measured again after this long (one discarded reply each time on a template that really
# drops the tools); a "rendered" verdict is kept.
RECHECK_SECONDS = 900.0

_lock = threading.Lock()
_missing: dict[tuple[str, str], tuple[bool, float]] = {}  # endpoint -> (missing, when decided)
_samples: dict[tuple[str, str], tuple[int, int, int]] = {}  # endpoint -> last undecided (with, without, reported)


def _now() -> float:
    return time.monotonic()


def _verdict(endpoint: Any) -> Optional[bool]:
    """The current verdict for this endpoint, or None when unknown or due for a re-check. Call with _lock held."""
    entry = _missing.get(_key(endpoint))
    if entry is None:
        return None
    missing, when = entry
    if missing and _now() - when >= RECHECK_SECONDS:
        return None
    return missing


def _key(endpoint: Any) -> tuple[str, str]:
    return str(getattr(endpoint, "base_url", "") or "").rstrip("/"), str(getattr(endpoint, "model", "") or "")


def needed(endpoint: Any) -> bool:
    """This endpoint's template drops tool definitions, so they go in the prompt."""
    with _lock:
        return bool(_verdict(endpoint))


def known(endpoint: Any) -> bool:
    with _lock:
        return _verdict(endpoint) is not None


def observe(endpoint: Any, with_tools: int, without_tools: int, reported: int, *, native_calls: int = 0) -> bool:
    """Record whether this call's definitions were rendered. True when they newly turn out to be missing.

    `with_tools` / `without_tools` are EchoSpeak's estimates of the prompt with and without them;
    `reported` is the server's own prompt count for the call. `native_calls` counts the reply's native tool calls
    to tools that were sent. No verdict (False, nothing recorded) while the evidence can't decide.
    """
    if endpoint is None:
        return False
    key = _key(endpoint)
    with _lock:
        if _verdict(endpoint) is not None:
            return False
        if native_calls > 0:
            _missing[key] = (False, _now())
            _samples.pop(key, None)
            return False
        tool_tokens = with_tools - without_tools
        if reported <= 0 or tool_tokens < MIN_TOOL_TOKENS:
            return False
        if reported < MIN_RATIO * with_tools:
            missing: Optional[bool] = True
        elif reported > MAX_RATIO * without_tools:
            missing = False
        else:
            missing = None
            last = _samples.get(key)
            if last and last[0] - last[1] == tool_tokens and abs(without_tools - last[1]) >= MIN_FIT_TOKENS:
                ratio = (reported - last[2]) / (without_tools - last[1])  # the tools are in both counts or in neither
                if 0.3 <= ratio <= 3.0:
                    missing = reported < ratio * (without_tools + tool_tokens / 2)
        if missing is None:
            _samples[key] = (with_tools, without_tools, reported)
            return False
        _missing[key] = (missing, _now())
        _samples.pop(key, None)
        return missing


def _signature(schema: dict[str, Any]) -> str:
    fn = schema.get("function") or {}
    params = fn.get("parameters") or {}
    required = set(params.get("required") or [])
    names = [f"{name}{'*' if name in required else ''}" for name in (params.get("properties") or {})]
    description = " ".join(str(fn.get("description") or "").split())
    first = description.split(". ")[0][:180].rstrip(".")
    return f"- {fn.get('name')}({', '.join(names)}): {first}."


def catalog(tools: list[dict[str, Any]]) -> str:
    """The tools and how to call them, as text (required arguments marked *)."""
    lines = [
        "## Calling tools",
        "Your tools are listed here because this model doesn't receive them any other way. To use one, write a block "
        "exactly like this, with JSON arguments, and then stop writing:",
        '<tool_call>{"name": "file_read", "arguments": {"path": "notes.md"}}</tool_call>',
        "The result comes back in the next message. Use one block per call. Never write a tool's result yourself, and "
        "never say you ran, read or changed something unless a result in this conversation shows it.",
        "",
        "Tools (arguments marked * are required):",
    ]
    lines += [_signature(schema) for schema in tools]
    return "\n".join(lines)


def with_catalog(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A copy of the messages whose system message ends with the catalog (the stored history is untouched)."""
    if not tools or not messages or messages[0].get("role") != "system":
        return messages
    first = dict(messages[0])
    first["content"] = f"{first.get('content') or ''}\n\n{catalog(tools)}"
    return [first, *messages[1:]]


def reset() -> None:
    with _lock:
        _missing.clear()
        _samples.clear()


def describe(endpoint: Any) -> Optional[str]:
    """For traces and settings: how this endpoint receives tools, once known."""
    if not known(endpoint):
        return None
    return "prompted" if needed(endpoint) else "native"


__all__ = ["needed", "known", "observe", "catalog", "with_catalog", "reset", "describe"]
