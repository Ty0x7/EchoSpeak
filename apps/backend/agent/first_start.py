"""What the first start needs to know about this PC, and the one model it suggests.

It only looks: programs on this computer are asked what they have, nothing is downloaded, loaded or saved, and nothing
reaches the internet. The desktop setup draws it (api/routes/onboarding.py); a terminal first start can use the same
answer.
"""
from __future__ import annotations

import os
import platform
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

PROGRAMS = {
    "ollama": {"name": "Ollama", "url": "https://ollama.com/download"},
    "lmstudio": {"name": "LM Studio", "url": "https://lmstudio.ai/download"},
}
SPARE_DISK_GB = 5.0       # left free after a download, so the PC keeps working
SMALLEST_CARD_GB = 3.5    # below this a graphics card doesn't help a chat model


def _ram_gb() -> float:
    try:
        if os.name == "nt":
            import ctypes

            class Memory(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in
                    ("total", "available", "page", "available_page", "virtual", "available_virtual", "extended")]
            memory = Memory()
            memory.length = ctypes.sizeof(memory)
            return memory.total / 2**30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) else 0.0
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (AttributeError, OSError, ValueError):
        return 0.0


def _card() -> Optional[dict[str, Any]]:
    """The largest graphics card: NVIDIA from its own tool, AMD from Linux. None when none was found."""
    from agent.generation_setup import gpus

    found = [{"name": row["name"], "gb": row["vram_mb"] / 1024} for row in gpus()]
    for path in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        try:
            found.append({"name": "AMD graphics card", "gb": int(path.read_text()) / 2**30})
        except (OSError, ValueError):
            continue
    best = max(found, key=lambda row: row["gb"], default=None)
    return {"name": best["name"], "gb": round(best["gb"], 1)} if best and best["gb"] >= SMALLEST_CARD_GB else None


def computer() -> dict[str, Any]:
    try:
        disk = shutil.disk_usage(Path.home()).free / 1e9
    except OSError:
        disk = 0.0
    return {"system": platform.system(), "card": _card(), "ram_gb": round(_ram_gb(), 1), "disk_free_gb": round(disk, 1)}


def _installed(program: str) -> bool:
    home = Path.home()
    if program == "ollama":
        local = os.environ.get("LOCALAPPDATA")
        return bool(shutil.which("ollama") or (local and (Path(local) / "Programs/Ollama/ollama.exe").is_file()))
    return bool(shutil.which("lms")) or (home / ".lmstudio").is_dir() or (home / ".cache/lm-studio").is_dir()


def programs() -> list[dict[str, Any]]:
    """Ollama and LM Studio: on this PC, and answering."""
    from agent.local_model_setup import reachable

    with ThreadPoolExecutor(max_workers=2) as pool:
        running = dict(zip(PROGRAMS, pool.map(reachable, PROGRAMS)))
    return [{"id": key, **row, "running": running[key], "installed": running[key] or _installed(key)}
            for key, row in PROGRAMS.items()]


def models_here() -> list[dict[str, Any]]:
    """Chat models that local programs already have, whichever program it is."""
    from agent.context_windows import visible_models
    from agent.model_runtime import _LOCAL_PROVIDER_DEFAULT_URLS, local_model_rows, model_server_url
    from config import ModelProvider, config

    order = [ModelProvider.LM_STUDIO, ModelProvider.OLLAMA, ModelProvider.LOCALAI, ModelProvider.VLLM]

    def ask(provider):
        base = str(config.local.base_url or "") if config.local.provider == provider else ""
        try:
            rows = local_model_rows(provider, base, 1.5)
            if provider == ModelProvider.OLLAMA:    # without the copies EchoSpeak makes for a larger window
                rows = {name: rows[name] for name in visible_models(list(rows))}
            return provider, base or _LOCAL_PROVIDER_DEFAULT_URLS[provider], rows
        except Exception:  # noqa: BLE001  one odd server never hides the others
            return provider, base, {}

    with ThreadPoolExecutor(max_workers=len(order)) as pool:
        answers = list(pool.map(ask, order))
    names = {"localai": "a local server", "vllm": "vLLM", **{key: row["name"] for key, row in PROGRAMS.items()}}
    return [{"provider": provider.value, "program": names[provider.value], "base_url": base, "model": model,
             "server": model_server_url(provider.value, model, base) or base,     # some models have a server of their own
             "size_gb": round(int(row.get("size") or 0) / 1e9, 1), "loaded": bool(row.get("loaded"))}
            for provider, base, rows in answers for model, row in rows.items()]


def room_gb(pc: dict[str, Any]) -> float:
    """How big a model file can be and still answer at a usable speed."""
    card = (pc.get("card") or {}).get("gb") or 0
    return max(card * 0.9, min(pc["ram_gb"] * 0.25, 4.0))


def best_here(models: list[dict[str, Any]], pc: dict[str, Any], saved: str = "") -> Optional[dict[str, Any]]:
    """The model already on this PC to start with: the saved one, a loaded one, else the biggest that fits."""
    room = room_gb(pc)

    def rank(row):
        fits = 0 < row["size_gb"] <= room
        return (row["model"] == saved, row["loaded"], fits, row["size_gb"] if fits else -row["size_gb"])

    return max(models, key=rank, default=None)


def best_download(pc: dict[str, Any]) -> tuple[Optional[dict[str, Any]], str]:
    """The one model to download on this PC, or None with the reason in plain words."""
    from agent.local_model_setup import STARTERS

    card, ram, disk = (pc.get("card") or {}).get("gb") or 0, pc["ram_gb"], pc["disk_free_gb"]
    fitting = [m for m in STARTERS if ram >= m["ram_gb"] and (card >= m["card_gb"] or ram >= m["ram_alone_gb"])]
    if not fitting:
        return None, "This PC has too little memory to run a useful model."
    with_room = [m for m in fitting if disk >= m["size_gb"] + SPARE_DISK_GB]
    if not with_room:
        need = min(m["size_gb"] for m in fitting) + SPARE_DISK_GB
        return None, f"A model needs about {need:.0f} GB of free disk space. This PC has {disk:.0f} GB free."
    return with_room[0], ""


def look(prefer_saved: bool = False) -> dict[str, Any]:
    """Everything the model screen shows. ``prefer_saved``: this person already chose, so their model comes first."""
    from agent.local_model_setup import current_job
    from agent.privacy import decide
    from config import config

    with ThreadPoolExecutor(max_workers=3) as pool:
        pc_answer, programs_answer, models_answer = pool.submit(computer), pool.submit(programs), pool.submit(models_here)
        pc, found, models = pc_answer.result(), programs_answer.result(), models_answer.result()
    download, problem = best_download(pc)
    runner = next((p for p in found if p["running"]), None) or next((p for p in found if p["installed"]), None) or found[0]
    allowed = decide("downloads")
    return {
        "pc": pc,
        "models": models,
        "best": best_here(models, pc, str(config.local.model_name or "") if prefer_saved else ""),
        "download": {**{k: download[k] for k in ("label", "size_gb", "licence", "about")},
                     "provider": runner["id"], "model": download[runner["id"]]} if download else None,
        "download_problem": problem or ("" if allowed.allowed else allowed.reason),
        "program": runner,
        "job": current_job(),
    }


def extras() -> list[dict[str, Any]]:
    """Optional parts this build really has, each with its size and whether it is on. A part that can't run here has no
    row. ``start`` is the existing route that downloads it and turns it on."""
    rows: list[dict[str, Any]] = []
    from agent import voice_setup
    from agent.embeddings import CATALOG, local_runtime_available, model_installed
    from api.routes.memory import _search_choice

    if local_runtime_available():
        choice, fast = _search_choice(), CATALOG["fast"]
        on = choice in {"lmstudio", "openai"} or (choice in CATALOG and model_installed(CATALOG[choice]))
        rows.append({"id": "search", "name": "Search by meaning", "on": on, "busy": False, "error": "",
                     "text": "Echo finds old chats and notes even when you use other words.",
                     "size_mb": 0 if model_installed(fast) else fast.size_mb,
                     "start": {"path": "/embeddings/search-model", "body": {"choice": "fast"}}})
    voice = voice_setup.status()
    if voice["runtime_available"]:
        base = next(m for m in voice["models"] if m["size"] == "base")
        rows.append({"id": "listening", "name": "Talk instead of typing", "busy": voice["download"]["running"],
                     "on": voice["provider"] == "faster-whisper-local" and any(m["active"] for m in voice["models"]),
                     "text": "Your voice is turned into text on this PC.", "error": voice["download"]["error"],
                     "size_mb": 0 if base["installed"] else base["mb"],
                     "start": {"path": "/media-runtime/voice/setup", "body": {"size": "base"}}})
    pictures = _pictures()
    return rows + ([pictures] if pictures else [])


def _pictures() -> Optional[dict[str, Any]]:
    """Making pictures on this PC, only when this build has it: agent/local_images.py answers with a row like the ones
    above from ``first_start_row()``, or None when this PC can't."""
    try:
        from agent import local_images  # type: ignore[attr-defined]
    except ImportError:
        return None
    row = getattr(local_images, "first_start_row", None)
    return row() if callable(row) else None
