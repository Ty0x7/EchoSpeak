"""Hand the GPU to the local model being called, when two local runtimes share one card.

On an 8 GB card a llama-server model (Ternary Bonsai 2.5 27B, ~6.5 GB) and an Ollama model (qwen3.5:9b, ~6 GB) can't
both be resident. llama-server started with ``--sleep-idle-seconds`` frees its VRAM when idle and reloads on the next
request (measured 27 Nov 2026: 7.7 GB -> 1.4 GB, ~3 s to wake), but a model Ollama still holds (keep_alive, 5 min by
default) leaves the waking server too little memory, and the request fails.

Both directions, immediately (``before_call``):
- calling an OpenAI-compatible server on this machine (LocalAI/vLLM/LM Studio providers, how llama-server is reached):
  ask the local Ollama to unload its models (``keep_alive: 0``). A llama-server woken without room aborts
  ("failed to reload model after sleeping"), so this is required, not tidy;
- calling Ollama: ask each llama-server in router mode on this machine (``LOCAL_GPU_PEERS``, default
  ``http://127.0.0.1:8080`` plus any loopback ``base_url`` a model profile declares) to unload its loaded models
  (``POST /models/unload``). It reloads on its next request;
- calling one llama-server router: ask the other routers to unload too (Bonsai needs the Prism fork and
  Qwen4-35B-A3B needs upstream llama.cpp, so they run as two routers that can't both be resident).

Callers run this inside the local inference gate (agent/admission.py, one local call at a time), so no EchoSpeak
generation is in flight on either runtime while the other is unloaded. Loopback only, throttled per target, best
effort: a failure leaves things as they were. ``LOCAL_GPU_HANDOFF=0`` turns it off.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Optional

OPENAI_COMPATIBLE = {"localai", "vllm", "lmstudio"}
THROTTLE_SECONDS = 20.0
_lock = threading.Lock()
_last: dict[str, float] = {}


def _loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")


def _server(url: str) -> str:
    """Which server an address means. "localhost" and "127.0.0.1" are the same one: taking them for two made a chat
    model unload itself before every step."""
    parts = urllib.parse.urlsplit(url)
    if not _loopback(url):
        return parts.netloc.lower()
    return f"this-pc:{parts.port or (443 if parts.scheme == 'https' else 80)}"


def _ollama_url() -> str:
    host = os.environ.get("OLLAMA_HOST", "").strip() or "127.0.0.1:11434"
    return host if "://" in host else f"http://{host}"


def enabled() -> bool:
    return os.environ.get("LOCAL_GPU_HANDOFF", "1").strip().lower() not in {"0", "false", "off", "no"}


def _peers() -> list[str]:
    raw = os.environ.get("LOCAL_GPU_PEERS")
    peers = [p.strip().rstrip("/") for p in (raw if raw is not None else "http://127.0.0.1:8080").split(",")
             if p.strip() and _loopback(p.strip())]
    if raw is not None:
        return peers  # an explicit list is the whole list
    try:  # routers declared for single models (a "base_url" in a capability profile) share the card too
        from agent.lean.provider import declared_local_endpoints
        declared = [url.removesuffix("/v1").rstrip("/") for _, url in declared_local_endpoints()]
    except Exception:
        declared = []
    for url in declared:
        if _loopback(url) and _server(url) not in map(_server, peers):
            peers.append(url)
    return peers


def _throttled(key: str) -> bool:
    now = time.monotonic()
    with _lock:
        if now - _last.get(key, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
            return True
        _last[key] = now
    return False


def _forget(prefix: str) -> None:
    with _lock:
        for key in [k for k in _last if k.startswith(prefix)]:
            _last.pop(key, None)


def _unload_router_peers(base: str, throttle: bool = True) -> list[str]:
    """Ask llama-server routers on loopback to unload their loaded models (not the server being called)."""
    own = _server(base)
    unloaded = []
    for peer in _peers():
        if _server(peer) == own or (throttle and _throttled("peer:" + peer)):
            continue
        try:
            with urllib.request.urlopen(peer + "/models", timeout=0.5) as reply:
                rows = json.load(reply).get("data") or []
        except (OSError, ValueError, AttributeError):
            continue
        for row in rows:
            status = row.get("status") if isinstance(row, dict) else None
            if not isinstance(status, dict) or status.get("value") != "loaded":
                continue  # not a router, or nothing loaded
            request = urllib.request.Request(peer + "/models/unload", method="POST",
                                             data=json.dumps({"model": row.get("id")}).encode(),
                                             headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=15):
                    unloaded.append(f"{peer}:{row.get('id')}")
            except (OSError, ValueError):
                continue
    return unloaded


def before_call(endpoint: Any) -> list[str]:
    """Free the GPU for the local runtime about to be called. Returns what was unloaded."""
    provider = str(getattr(endpoint, "provider", "") or "")
    base = str(getattr(endpoint, "base_url", "") or "")
    if not enabled() or not getattr(endpoint, "local", False) or not _loopback(base):
        return []
    if provider == "ollama":
        _forget("ollama:")  # a later call to llama-server must check Ollama again, however soon
        return _unload_router_peers(base.removesuffix("/v1").rstrip("/"))
    if provider not in OPENAI_COMPATIBLE:
        return []
    _forget("peer:")
    # Two llama-server routers (Bonsai on the Prism fork, Qwen4-35B-A3B on upstream) can't share an 8 GB card:
    # free the other ones. Not throttled, so a following call to Ollama still checks every router.
    unloaded = _unload_router_peers(base.removesuffix("/v1").rstrip("/"), throttle=False)
    ollama = _ollama_url()
    if not _loopback(ollama) or _server(ollama) == _server(base):
        return unloaded
    if _throttled("ollama:" + ollama):
        return unloaded
    try:
        with urllib.request.urlopen(ollama.rstrip("/") + "/api/ps", timeout=0.5) as reply:
            loaded = [str(m.get("name") or m.get("model") or "") for m in (json.load(reply).get("models") or [])]
    except (OSError, ValueError, AttributeError):
        return unloaded
    for name in filter(None, loaded):
        request = urllib.request.Request(ollama.rstrip("/") + "/api/generate", method="POST",
                                         data=json.dumps({"model": name, "keep_alive": 0}).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10):
                unloaded.append(name)
        except (OSError, ValueError):
            continue
    return unloaded


class CardBusy(RuntimeError):
    """A chat model is still on the graphics card."""


def _resident(states: tuple[str, ...] = ("loaded", "loading")) -> list[tuple[str, str, str]]:
    """Every chat model loaded now on a runtime EchoSpeak knows on this machine: (kind, address, model)."""
    peers = _peers()
    if os.environ.get("LOCAL_GPU_PEERS") is None:   # an explicit list is the whole list
        try:
            from config import config
            own = str(getattr(config.local, "base_url", "") or "").rstrip("/").removesuffix("/v1").rstrip("/")
            if own and _loopback(own) and _server(own) not in map(_server, peers):
                peers.append(own)
        except Exception:
            pass
    found = []
    for peer in peers:
        try:
            with urllib.request.urlopen(peer + "/models", timeout=2) as reply:
                rows = json.load(reply).get("data") or []
            found += [("router", peer, str(row.get("id"))) for row in rows
                      if isinstance(row, dict) and isinstance(row.get("status"), dict)
                      and row["status"].get("value") in states]
        except (OSError, ValueError, AttributeError):
            continue   # not running, or not a router
    ollama = _ollama_url().rstrip("/")
    if "loaded" in states and _loopback(ollama):   # Ollama lists only what is loaded
        try:
            with urllib.request.urlopen(ollama + "/api/ps", timeout=2) as reply:
                rows = json.load(reply).get("models") or []
            found += [("ollama", ollama, str(row.get("name") or row.get("model") or "")) for row in rows]
        except (OSError, ValueError, AttributeError):
            pass
    return found


def chat_models_loaded() -> bool:
    """Whether a chat model is on a runtime EchoSpeak knows, and none of them is still loading (its size isn't known)."""
    return enabled() and bool(_resident()) and not _resident(("loading",))


def free_card(*, cancel: Optional[threading.Event] = None, timeout: float = 30.0) -> list[str]:
    """Unload every known local chat runtime, and return only once each one reports nothing loaded.

    For work on the card that isn't a chat model (agent/local_images.py). The caller holds the local inference gate
    until its own work is off the card, so no EchoSpeak call loads a model meanwhile; the next call reloads it.
    Raises ``CardBusy`` when a model stays. A runtime that can't be asked (LM Studio, a llama-server that isn't a
    router) isn't seen here: the caller checks the free memory itself.
    """
    if not enabled():
        return []
    asked: list[tuple[str, str, str]] = []
    until = time.monotonic() + timeout
    while left := _resident():
        for item in left:
            if item in asked:
                continue
            kind, base, model = item
            path, body = (("/models/unload", {"model": model}) if kind == "router"
                          else ("/api/generate", {"model": model, "keep_alive": 0}))
            request = urllib.request.Request(base + path, method="POST", data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=15):
                    asked.append(item)
            except (OSError, ValueError):
                pass   # asked again on the next round, until the time is up
        if time.monotonic() > until:
            raise CardBusy("My chat model didn't leave the graphics card. Try again in a moment.")
        if cancel.wait(0.3) if cancel is not None else time.sleep(0.3):
            raise InterruptedError("Stopped")
    return [model for _, _, model in asked]


def resident_model(endpoint: Any) -> str:
    """Find an already loaded local model for optional work, without waking a runtime."""
    from agent.context_windows import is_variant, variant_name

    base = str(getattr(endpoint, "base_url", "") or "").rstrip("/").removesuffix("/v1")
    model = str(getattr(endpoint, "model", "") or "")
    provider = getattr(endpoint, "provider", "")
    if not base or not model or not _loopback(base):
        return ""
    try:
        if provider == "ollama":
            want = int(getattr(endpoint, "want_context", 0) or 0)
            names = {model, f"{model}:latest"}
            if want and not is_variant(model):
                names = {variant_name(model, want)}
            with urllib.request.urlopen(base + "/api/ps", timeout=1) as reply:
                rows = json.load(reply).get("models") or []
            for row in rows:
                name = row.get("name") or row.get("model")
                if name in names:
                    return name
        elif provider in OPENAI_COMPATIBLE:
            with urllib.request.urlopen(base + "/models", timeout=1) as reply:
                rows = json.load(reply).get("data") or []
            for row in rows:
                if row.get("id") == model and (row.get("status") or {}).get("value") == "loaded":
                    return model
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return ""


def reset() -> None:
    with _lock:
        _last.clear()
