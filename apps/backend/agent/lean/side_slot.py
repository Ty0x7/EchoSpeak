"""A second slot on a local llama.cpp server for side calls, so they leave the conversation's cache alone.

A llama.cpp server keeps what it has read for each slot. With one slot, a side call (the summary that shrinks a long
turn's context, the chat summary after a turn) takes the conversation's slot, and the conversation's next call reads
its whole prompt again unless the server's host-memory prompt cache still holds it: Bonsai's preset turns that cache
off, and Qwen4's 2 GB cache holds about 15,000 tokens of its state (session s12). With two slots, the conversation is
pinned to slot 0 and side calls to slot 1.

``layout(endpoint)`` asks the server how many slots it has and how far each slot can grow. ``side_ready`` is true only
when a side call cannot squeeze the conversation: either each slot has its own memory (``kv-unified`` off) and the
conversation's window fits one slot, or the slots share one memory (``kv-unified`` on) with room for the window plus a
side call. Nothing is sent for a server with one slot, or for any provider other than a loopback llama.cpp server.
Every probe is best effort: a failure means one slot, as before.

**Off unless ``LOCAL_SIDE_SLOT=1``** (session s12 review): a side call skips the one-local-call gate
(admission.SIDE_GATE) but its request still runs the GPU handoff, which can unload another runtime that is
replying under that gate. Don't turn it on beside a second local runtime until the side call stops running the
handoff (or the gate is held per runtime). The layout is read only from a router's own arguments: a numeric
``--parallel`` and ``--ctx-size``, and one shared memory unless they say ``--no-kv-unified`` (llama.cpp's automatic
``--parallel`` shares it, and an environment variable can set it without showing). Anything else counts as one slot;
``/props`` is never asked, because on a router it loads the model.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

CONVERSATION_SLOT = 0
SIDE_SLOT = 1
# A side call's own prompt and reply: summaries send at most ~4,000 tokens of steps (14,000 characters) and earlier
# summary, and ask for at most 900 tokens.
SIDE_TOKENS = 6144
_TTL = 60.0
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("LOCAL_SIDE_SLOT", "").strip().lower() in {"1", "true", "on", "yes"}


def _loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")


def _root(endpoint: Any) -> str:
    return str(getattr(endpoint, "base_url", "") or "").rstrip("/").removesuffix("/v1").rstrip("/")


def _model(endpoint: Any) -> str:
    return str(getattr(endpoint, "wire_model", "") or getattr(endpoint, "model", "") or "")


def applies(endpoint: Any) -> bool:
    return (enabled() and bool(getattr(endpoint, "local", False)) and _loopback(_root(endpoint))
            and str(getattr(endpoint, "provider", "") or "") == "localai")


def _get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=3) as reply:
        return json.load(reply)


def _arg(args: list[str], name: str) -> str | None:
    for index, value in enumerate(args):
        if value == name:
            following = args[index + 1] if index + 1 < len(args) else ""
            return "" if following.startswith("--") else following
        if value.startswith(name + "="):
            return value.split("=", 1)[1]
    return None


def _flag(args: list[str], name: str, *, default: bool) -> bool:
    """A boolean server option as the router renders it: --name, --name=value, --name value or --no-name."""
    if f"--no-{name}" in args:
        return False
    value = _arg(args, f"--{name}")
    if value is None:
        return default
    return value == "" or value.lower() not in {"false", "off", "0", "no"}


def layout(endpoint: Any) -> dict:
    """{"slots", "slot_ctx", "unified", "cache_idle"} for the endpoint's server, or {} when it can't be told."""
    if not applies(endpoint):
        return {}
    root, model = _root(endpoint), _model(endpoint)
    key = f"{root}|{model}"
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    found: dict = {}
    try:
        # A router reports each model's arguments (its preset) without waking it.
        for row in (_get(root + "/models").get("data") or []):
            if str(row.get("id") or "") != model:
                continue
            args = [str(a) for a in ((row.get("status") or {}).get("args") or [])]
            parallel, ctx = _arg(args, "--parallel") or _arg(args, "-np"), _arg(args, "--ctx-size") or _arg(args, "-c")
            if parallel and ctx and parallel.isdigit() and ctx.isdigit():
                slots, total = int(parallel), int(ctx)
                # Separate memory only when the arguments say so: the automatic --parallel, --kv-unified, or an
                # environment variable the arguments don't show all mean one shared memory.
                shared = "-no-kvu" not in args and _flag(args, "kv-unified", default=True)
                # The router's default: a new task saves an idle slot to the prompt cache and, under one shared
                # memory, clears it. A side call would then push the conversation out of slot 0 after all.
                found = {"slots": slots, "slot_ctx": total if shared else total // max(1, slots), "unified": shared,
                         "cache_idle": _flag(args, "cache-idle-slots", default=True)}
            break
        # Nothing else is asked: a single-model server's /props can't say whether its slots share memory, and on a
        # router /props?model= loads the model. A server whose layout can't be read counts as one slot.
    except (OSError, ValueError, AttributeError, TypeError):
        found = {}
    with _lock:
        _cache[key] = (now, found)
    return found


def side_ready(endpoint: Any, window: int) -> bool:
    """A side call can run in slot 1 without squeezing a conversation of ``window`` tokens in slot 0."""
    found = layout(endpoint)
    if int(found.get("slots") or 1) < 2:
        return False
    if found.get("unified"):
        return not found.get("cache_idle", True) and int(found["slot_ctx"]) >= window + SIDE_TOKENS
    return int(found["slot_ctx"]) >= window


def reset() -> None:
    with _lock:
        _cache.clear()
