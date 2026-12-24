"""Owner-requested downloads through the user's existing local model runtime."""
from __future__ import annotations

import threading
import time
import uuid
from urllib.parse import urlsplit

import httpx
from config import config

# One model per size of PC, best first (sizes and licences read from ollama.com and huggingface.co, December 2026).
# card_gb: the graphics card it needs; ram_alone_gb: the memory that will do without one; ram_gb: always needed.
# A "16 GB" PC reports a little less, so the numbers sit just under the size on the box.
STARTERS = [
    {"label": "Qwen 3.5 9B", "size_gb": 6.6, "licence": "Apache 2.0", "card_gb": 7.5, "ram_gb": 11, "ram_alone_gb": 999,
     "about": "Good at everyday questions, web research and working with files.",
     "ollama": "qwen3.5:9b", "lmstudio": "qwen/qwen3.5-9b"},
    {"label": "Qwen 3.5 4B", "size_gb": 3.4, "licence": "Apache 2.0", "card_gb": 3.5, "ram_gb": 7, "ram_alone_gb": 14,
     "about": "Good at everyday questions and short jobs. Long jobs can go wrong.",
     "ollama": "qwen3.5:4b", "lmstudio": "qwen/qwen3.5-4b"},
    {"label": "Qwen 3.5 2B", "size_gb": 2.7, "licence": "Apache 2.0", "card_gb": 0, "ram_gb": 7, "ram_alone_gb": 7,
     "about": "Small enough for this PC. Fine for simple questions, not for long jobs.",
     "ollama": "qwen3.5:2b", "lmstudio": "qwen/qwen3.5-2b"},
]
PRESETS = {provider: [m[provider] for m in STARTERS] for provider in ("ollama", "lmstudio")}
FIRST_ANSWER_SECONDS = 180.0    # a first answer includes reading the model from disk, which is slow on an older PC



def test_response(provider: str, model: str = "", base_url: str = ""):
    from agent.lean.provider import ChatClient, Endpoint, resolve_endpoint
    from agent.lean.policy import redact_secrets
    endpoint = resolve_endpoint(provider, model)
    if base_url:
        base = base_url.rstrip("/").removesuffix("/v1")
        endpoint = Endpoint(base + "/v1", endpoint.api_key, endpoint.model, provider, True)
    if not endpoint.model or endpoint.model == "default":
        return {"ok": False, "check": "generation", "model": endpoint.model, "error_code": "configuration", "message": "Select and load a local model first."}
    client = ChatClient(endpoint)
    client._http.timeout = httpx.Timeout(FIRST_ANSWER_SECONDS, connect=5)
    cancel = threading.Event()
    timer = threading.Timer(FIRST_ANSWER_SECONDS, cancel.set)
    timer.start()
    try:
        result = client.stream_turn([{"role": "user", "content": "Reply with just OK."}], max_tokens=256, cancel=cancel)
        ok = bool(result.content.strip()) and not cancel.is_set()
        return {"ok": ok, "check": "generation", "model": endpoint.model, "error_code": "" if ok else "empty_response", "message": f"{endpoint.model} responded through EchoSpeak's chat adapter. Tool use was not tested." if ok else "The selected model did not produce a response in time."}
    except Exception as exc:
        return {"ok": False, "check": "generation", "model": endpoint.model, "error_code": "generation_failed", "message": redact_secrets(str(exc))[:500]}
    finally:
        timer.cancel()
        client.close()
_LOCK = threading.RLock()
_JOBS: dict[str, dict] = {}


def runtime_connection(provider: str):
    if provider not in PRESETS:
        raise ValueError("Choose LM Studio or Ollama.")
    configured = str(getattr(config.local, "base_url", "") or "")
    selected = str(getattr(config.local.provider, "value", config.local.provider))
    base = configured if selected == provider else ("http://localhost:11434" if provider == "ollama" else "http://localhost:1234")
    p = urlsplit(base)
    if p.scheme not in {"http", "https"} or p.hostname not in {"localhost", "127.0.0.1", "::1"} or p.username or p.password or p.query or p.fragment:
        raise ValueError("Model installation requires a loopback runtime address.")
    base = base.rstrip("/").removesuffix("/v1")
    key = str(getattr(config.local, "api_key", "") or "") if selected == provider else ""
    return base, ({"Authorization": "Bearer " + key} if key else {})


def reachable(provider: str) -> bool:
    """Is this program answering on this PC? LM Studio needs its v1 API, which downloads use."""
    try:
        base, headers = runtime_connection(provider)
        with httpx.Client(timeout=1.5, trust_env=False, follow_redirects=False) as c:
            return c.get(base + ("/api/tags" if provider == "ollama" else "/api/v1/models"), headers=headers).is_success
    except (httpx.HTTPError, ValueError):
        return False


def current_job():
    """The newest download, so setup that was closed half-way shows it again."""
    with _LOCK:
        return dict(next(reversed(_JOBS.values()))) if _JOBS else None


def cancel(job_id: str):
    """Stop a download. The program keeps what it has, so starting again continues there."""
    with _LOCK:
        if job_id not in _JOBS:
            raise ValueError("That download is no longer running.")
        if _JOBS[job_id]["status"] == "downloading":
            _JOBS[job_id]["status"] = "stopping"
        return dict(_JOBS[job_id])


class _Stopped(Exception):
    pass


def _plain(exc: Exception, program: str) -> str:
    """What went wrong with a download and what to do next, in plain words."""
    from agent.lean.policy import redact_secrets
    text = redact_secrets(str(exc))[:300]
    low = text.lower()
    if any(x in low for x in ("no such host", "lookup ", "dial tcp", "network is unreachable", "tls handshake", "no route")):
        return "No internet connection. Check it, then try again. The download continues where it stopped."
    if "no space" in low or "not enough space" in low:
        return "The disk is full. Free some space, then try again."
    if "newer version" in low or "requires a newer" in low:
        return f"{program} is too old for this model. Update {program}, then try again."
    if isinstance(exc, httpx.TransportError):
        return f"{program} stopped answering. Open {program}, then try again. The download continues where it stopped."
    return f"The download stopped. Try again, and it continues where it was. {program} said: {text}"


def get_job(job_id: str):
    with _LOCK:
        if job_id not in _JOBS:
            raise ValueError("Download job is unavailable; the runtime may still have its download.")
        return dict(_JOBS[job_id])


def start(provider: str, model: str):
    if model not in PRESETS.get(provider, []):
        raise ValueError("Choose one of the supported setup models.")
    from agent.privacy import require
    require("downloads")
    base, headers = runtime_connection(provider)
    with _LOCK:
        for job in _JOBS.values():
            if job["status"] in {"downloading", "stopping", "loading"}:
                if job["provider"] == provider and job["model"] == model:
                    return dict(job)
                raise ValueError("Wait for the current model download to finish.")
        job = {"id": uuid.uuid4().hex, "provider": provider, "model": model, "base_url": base,
               "status": "downloading", "progress": 0.0, "detail": "Starting the download…"}
        _JOBS[job["id"]] = job
        # Bound the in-memory owner UI history.
        for old in list(_JOBS)[:-20]:
            _JOBS.pop(old, None)
    threading.Thread(target=_download, args=(job, headers), daemon=True, name="local-model-download").start()
    return dict(job)


def _download(job, headers):
    program = "Ollama" if job["provider"] == "ollama" else "LM Studio"

    def update(**fields):
        with _LOCK:
            if job["status"] == "stopping":
                raise _Stopped
            job.update(fields)
    try:
        base, model = job["base_url"], job["model"]
        with httpx.Client(timeout=httpx.Timeout(1800, connect=10), headers=headers, trust_env=False, follow_redirects=False) as c:
            if job["provider"] == "ollama":
                import json
                with c.stream("POST", base + "/api/pull", json={"model": model, "stream": True}) as response:
                    response.raise_for_status()
                    success, biggest = False, 0
                    for line in response.iter_lines():
                        if not line:
                            continue
                        event = json.loads(line)
                        if event.get("error"):
                            raise ValueError(str(event["error"]))
                        total = event.get("total") or 0
                        # Ollama counts each part from zero again; the bar follows the biggest part, the model itself.
                        if total >= biggest:
                            biggest = total
                            update(detail="Downloading…", progress=min(1, event.get("completed", 0) / total) if total else 0)
                        else:
                            update(detail="Downloading…")
                        success = event.get("status") == "success"
                    if not success:
                        raise ValueError("Ollama ended the download before reporting success.")
            else:
                response = c.post(base + "/api/v1/models/download", json={"model": model})
                response.raise_for_status()
                data = response.json()
                deadline = time.monotonic() + 7200
                while data.get("status") not in {"completed", "already_downloaded"}:
                    if data.get("status") in {"failed", "paused"} or not data.get("job_id"):
                        raise ValueError("LM Studio paused or failed the download. Check its download manager.")
                    if time.monotonic() > deadline:
                        raise TimeoutError("Download is still in LM Studio. Check its download manager before trying again.")
                    update(detail="Downloading in LM Studio…", remote_job_id=data["job_id"])
                    time.sleep(2)
                    response = c.get(base + "/api/v1/models/download/status/" + data["job_id"])
                    response.raise_for_status()
                    data = response.json()
                update(status="loading", detail="Opening the model…")
                response = c.post(base + "/api/v1/models/load", json={"model": model, "context_length": int(config.local.context_length or 32768)})
                response.raise_for_status()
                data = response.json()
                if data.get("status") != "loaded":
                    raise ValueError("LM Studio did not confirm that the model loaded.")
                update(model=str(data.get("instance_id") or model))
        update(status="completed", progress=1.0, detail="Downloaded.")
    except _Stopped:
        with _LOCK:
            job.update(status="stopped", detail="Stopped. Start again, and it continues where it was.")
    except Exception as exc:
        with _LOCK:
            job.update(status="failed", detail=_plain(exc, program))
