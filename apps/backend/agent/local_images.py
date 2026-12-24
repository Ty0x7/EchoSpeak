"""Pictures made on this PC: one small engine program and pinned model files, with nothing to set up by hand.

Provider ``echo-local`` of ``agent/generation_service.py``. The engine is stable-diffusion.cpp (``sd-cli``, the Vulkan
build), started once per picture as a child process and gone afterwards, so all its memory comes back. A preview: off by
default (``local_pictures_enabled``) until finished pictures are checked too (``agent/image_safety.py``).

- Files: fixed addresses, one revision each, size and SHA-256 in this file. Nothing is downloaded without the person
  pressing the button for that model, and never in Offline mode or with Downloads switched off.
- The graphics card: ``generate`` holds the local model gate from before the chat models leave the card until the
  engine has exited, so no chat model loads in between and there is one swap each way.
- Linux with an NVIDIA card only, for now.
"""
from __future__ import annotations

import atexit
import json
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from agent.atomic_replace import replace as atomic_replace
from agent.child_env import child_env
from config import DATA_DIR, config

PROVIDER = "echo-local"
SIZE = 1024
ROOT = Path(DATA_DIR) / "models" / "pictures"
TIME_LIMIT = 600            # seconds for one picture
CARD_WAIT = 20              # seconds for the freed graphics memory to show up
FREE_CARD_MB = 5000         # free graphics memory to start with: an estimate, for models not measured yet
BESIDE_RAM_MB = 6000        # free normal memory to make a picture while a chat model stays loaded (measured: 4.6 GB used)
LEAST_RAM_MB = 3500         # less than this, with the chat model gone, and the whole PC would crawl
MIN_CARD_MB = 7000          # an "8 GB" card reports a little less
SPARE_BYTES = 2_000_000_000  # disk space left over after a download

STOPPED = "Stopped. No picture was saved."
MEMORY_IN_USE = "There isn't enough free memory on this PC. Close a few programs, then try again."
CARD_IN_USE = ("There isn't enough free graphics memory. Close the game or video app that's using it, then try again.")


class DownloadStopped(InterruptedError):
    """The person stopped the download, or it broke off. What was fetched is kept."""


@dataclass(frozen=True)
class PinnedFile:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    maker: str
    files: dict[str, str]        # engine option -> key in FILES
    options: tuple[str, ...]
    steps: int
    fits: str                    # on an 8 GB card, in plain words
    license: dict[str, str]      # name, url, summary; "confirm": what the person must say yes to; "notice": shown
                                 # with it; "page" and "policy": the maker's own; "copy": who made the file we fetch
    tested: bool = False         # made pictures with these files and this engine release
    suggest: bool = True         # may be used without being chosen; False: only ever the person's own choice
    card_mb: int = FREE_CARD_MB  # free graphics memory it needs to start
    budget: bool = False         # the engine may be told how much of the card to use (--max-vram, measured)


ENGINE_RELEASE = "master-1292-3375dd8"
ENGINE = PinnedFile(  # stable-diffusion.cpp, MIT licence
    "sd-master-3375dd8-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip",
    f"https://github.com/leejet/stable-diffusion.cpp/releases/download/{ENGINE_RELEASE}/"
    "sd-master-3375dd8-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip",
    48738791, "b6518365d93e3f3e4b9d2bc2c8be7f9856796ce2c9f5d1c1b17f0296879595fb")


def _hf(repo: str, revision: str, path: str, size: int, sha256: str) -> PinnedFile:
    return PinnedFile(path.rsplit("/", 1)[-1], f"https://huggingface.co/{repo}/resolve/{revision}/{path}", size, sha256)


FILES = {
    "z-image-turbo": _hf("unsloth/Z-Image-Turbo-GGUF", "b40f712c569ecfff42f2307dcc43399ae1d71318",
                         "z-image-turbo-Q4_K_M.gguf", 3850130496,
                         "4ab6bceb1f0b82c9e725f123848018eac662a6fc1d467c019e13e701afb7b55c"),
    "qwen3-4b": _hf("Qwen/Qwen3-4B-GGUF", "bc640142c66e1fdd12af0bd68f40445458f3869b",
                    "Qwen3-4B-Q4_K_M.gguf", 2497280256,
                    "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"),
    "flux1-vae": _hf("Comfy-Org/z_image_turbo", "6fc90a3b1b653e935a0d175e260736de25b84df5",
                     "split_files/vae/ae.safetensors", 335304388,
                     "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"),
    "flux3-klein": _hf("unsloth/flux-3-image-klein-GGUF", "12ef13ce920d53f45fe805093910c899668b9e76",
                       "flux-3-image-klein-Q6_K.gguf", 4799886240,
                       "a33abd53ee3484cb9aec0a81c4bc5227e0a0fc40a67e645834f3253195cf5ed8"),
    "qwen3-vl-4b": _hf("Qwen/Qwen3-VL-4B-Instruct-GGUF", "1cd86afb9a95c410a6038ab3b40d8b578c892266",
                       "Qwen3VL-4B-Instruct-Q4_K_M.gguf", 2497281664,
                       "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a"),
    "flux2-vae": _hf("Comfy-Org/Flux-2-Klein-4B", "5b3abca5c0dc1ecd4eaf3340868d09063fc1c965",
                     "split_files/vae/flux2-vae.safetensors", 336211292,
                     "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3"),
    "qwen-image-turbo": _hf("unsloth/Qwen-Image-2.1-Turbo-GGUF", "bd53e520a64472adaff780da0b2f2d7eb1605e30",
                            "qwen-image-2.1-turbo-Q4_K_M.gguf", 4199565120,
                            "8940e8b522af886e0c0f5afddf720e82dd223cb9a43580b5f61c4d740452ac20"),
    "qwen3-vl-8b": _hf("Qwen/Qwen3-VL-8B-Instruct-GGUF", "f982a07559d4a2f6c8744d840bf6fccab30eea96",
                       "Qwen3VL-8B-Instruct-Q4_K_M.gguf", 5027784800,
                       "67d1659bfe71b89d50b45a4ad1a9e5b997e5bb16ce5da66a6a6167abd569e9e2"),
    "qwen-image-vae": _hf("Comfy-Org/Qwen-Image-2.1", "aacf31a6d48e707f352ecba714cee0680da3479b",
                          "vae/qwen_image_2.1_vae_bf16.safetensors", 675509688,
                          "bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9"),
    "flux2-klein": _hf("unsloth/FLUX.2-klein-4B-GGUF", "a09d5bb51ac4000ccd9643d10e9db3ed14200508",
                       "flux-2-klein-4b-Q8_0.gguf", 4300644928,
                       "24a812e8f9b640e21c784164ea48571d8017ca22873696f4badeeabb006d509c"),
}

RECOMMENDED = "z-image-turbo"
MODELS = {m.id: m for m in (
    Model("z-image-turbo", "Z-Image-Turbo", "Alibaba's Tongyi lab",
          {"--diffusion-model": "z-image-turbo", "--llm": "qwen3-4b", "--vae": "flux1-vae"},
          ("--cfg-scale", "1.0", "--offload-to-cpu", "--attn-type", "off,diffusion=flash"), 8, "Should fit an 8 GB card.",
          {"name": "Apache 2.0", "url": "https://huggingface.co/Tongyi-MAI/Z-Image-Turbo",
           "summary": "Free, also for business use."},
          tested=True, card_mb=2200, budget=True),   # measured at 1024 x 1024: 1.9 GB is enough, 4.4 GB is 4 s faster
    Model("flux-3-image-klein", "FLUX.3 Image Klein", "Black Forest Labs",
          {"--diffusion-model": "flux3-klein", "--llm": "qwen3-vl-4b", "--vae": "flux2-vae"},
          ("--cfg-scale", "1.0", "--sampling-method", "euler"), 16, "Should fit an 8 GB card.",
          {"name": "FLUX Kommunity License",
           "url": "https://huggingface.co/unsloth/flux-3-image-klein-GGUF/blob/12ef13ce920d53f45fe805093910c899668b9e76/LICENSE.md",
           "page": "https://huggingface.co/black-forest-labs/flux-3-image-klein",
           "policy": "https://bfl.ai/legal/usage-policy",
           "summary": "Free for personal use. A business may use the pictures only while it earns less than US$5 million a "
                      "year, and must filter or review them and say they were made by AI where the law asks for it. Not for "
                      "military use, surveillance or anything illegal. The maker can end the licence. Its own page asks "
                      "people to accept these terms before downloading, so Echo asks you here.",
           "copy": "The copy Echo downloads is a smaller version made by Unsloth, not by Black Forest Labs.",
           "confirm": "I've read the licence and the usage policy, and I agree to them.",
           "notice": "This FLUX Model is licensed by Black Forest Labs Inc. under the FLUX Kommunity License. Copyright "
                     "Black Forest Labs Inc. IN NO EVENT SHALL BLACK FOREST LABS INC. BE LIABLE FOR ANY CLAIM, DAMAGES OR "
                     "OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN "
                     "CONNECTION WITH USE OF THIS MODEL."}),
    Model("qwen-image-2.1-turbo", "Qwen-Image-2.1-Turbo", "Alibaba's Qwen team",
          {"--diffusion-model": "qwen-image-turbo", "--llm": "qwen3-vl-8b", "--vae": "qwen-image-vae"},
          ("--cfg-scale", "1.0", "--sampling-method", "euler", "--sigmas", "qwen-image-2.1-turbo"), 8,
          "Tight on an 8 GB card: parts wait in normal memory, so it can be slow.",
          {"name": "Qwen Research License",
           "url": "https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo/blob/main/LICENSE",
           "summary": "Only for research or evaluation. Business use needs a separate licence from the maker.",
           "confirm": "I've read the licence and will use this model for research or evaluation only.",
           "notice": "Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi "
                     "Laboratory Technology Co., Ltd. All Rights Reserved."}, suggest=False),
    Model("flux-2-klein-4b", "FLUX.2 klein 4B", "Black Forest Labs",
          {"--diffusion-model": "flux2-klein", "--llm": "qwen3-4b", "--vae": "flux2-vae"},
          ("--cfg-scale", "1.0"), 4, "Should fit an 8 GB card.",
          {"name": "Apache 2.0", "url": "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B",
           "summary": "Free, also for business use."}),
)}

_LOCK = threading.RLock()
_CANCEL = threading.Event()
_IDLE = {"running": False, "model": "", "message": "", "error": "", "stopped": False}
_STATE: dict[str, Any] = dict(_IDLE)
_FILE: dict[str, Any] = {"downloaded": 0}   # the shared downloader's progress on the file it is on
_FETCHED = 0                                # bytes of this install's files that are finished
_TOTAL = 0                                  # bytes this install set out to have, without files that were already here
_MAKING = ""                                # the model a picture is being made with right now
_PROCESSES: set[subprocess.Popen] = set()


def enabled() -> bool:
    return bool(getattr(config, "local_pictures_enabled", False))


# ── what is here ────────────────────────────────────────────────────────

def _path(item: PinnedFile) -> Path:
    return ROOT / "files" / item.name


def _have(item: PinnedFile) -> bool:
    """Downloaded and checked: the downloader only gives a file its final name after its SHA-256 matched."""
    try:
        return json.loads(_checked(item).read_text(encoding="utf-8")) == [item.sha256, item.size, _path(item).stat().st_mtime_ns] \
            and _path(item).stat().st_size == item.size
    except (OSError, ValueError):
        return False


def _checked(item: PinnedFile) -> Path:
    return ROOT / "files" / (item.name + ".checked.json")


def _engine() -> Optional[Path]:
    path = ROOT / "engine" / ENGINE_RELEASE / "sd-cli"
    return path if path.is_file() else None


def _needed(model: Model) -> list[PinnedFile]:
    return [FILES[key] for key in model.files.values()]


def installed(model_id: str = "") -> bool:
    """This model (or, without one, any model) can make a picture right now."""
    models = [MODELS[model_id]] if model_id in MODELS else ([] if model_id else list(MODELS.values()))
    return _engine() is not None and any(all(_have(f) for f in _needed(m)) for m in models)


def installing(model_id: str = "") -> bool:
    return bool(_STATE["running"]) and (not model_id or _STATE["model"] == model_id)


def current_model() -> str:
    """The model the next picture is made with: the person's choice, else an installed one, else the recommended one."""
    chosen = str(getattr(config, "local_pictures_model", "") or "")
    if chosen in MODELS and installed(chosen):
        return chosen
    return next((m.id for m in MODELS.values() if m.suggest and installed(m.id)), RECOMMENDED)


def _remaining(model: Model) -> int:
    """Bytes still to download, counting what an earlier try left behind."""
    total = 0
    for item in ([] if _engine() else [ENGINE]) + [f for f in _needed(model) if not _have(f)]:
        path = _path(item)
        part = path.with_suffix(path.suffix + ".part")
        kept = next((p.stat().st_size for p in (path, part) if p.exists()), 0)
        total += max(0, item.size - kept)
    return total


def unsupported() -> str:
    """Why this PC can't do it yet, or "". """
    if platform.system() != "Linux" or platform.machine() not in {"x86_64", "AMD64"}:
        return "Making pictures on this PC works on Linux only for now."
    from agent.generation_setup import gpus
    if max((gpu["vram_mb"] for gpu in gpus()), default=0) < MIN_CARD_MB:
        return "Making pictures on this PC needs an NVIDIA graphics card with 8 GB of memory for now."
    return ""


def _free_bytes() -> int:
    folder = ROOT
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder).free


def _install_state() -> dict[str, Any]:
    with _LOCK:
        state = dict(_STATE)
        return {**state, "downloaded": min(_TOTAL, _FETCHED + int(_FILE["downloaded"])), "total": _TOTAL}


def status() -> dict[str, Any]:
    """Everything a screen needs to offer local pictures (``GET /creations/pictures``). Reads only; starts nothing."""
    from agent import picture_loras

    reason = unsupported()
    return {
        "loras": picture_loras.rows(), "found_loras": picture_loras.find() if enabled() else [],
        "enabled": enabled(), "preview": True, "supported": not reason, "reason": reason,
        "current": current_model(), "free_bytes": _free_bytes(), "install": _install_state(),
        "models": [{
            "id": m.id, "label": m.label, "maker": m.maker, "installed": installed(m.id),
            "recommended": m.id == RECOMMENDED, "tested": m.tested, "fits": m.fits, "download_bytes": _remaining(m),
            "removable_bytes": sum(_on_disk(f) for f in _own_files(m)),
            "license": {"confirm": "", "notice": "", "page": "", "policy": "", "copy": "", **m.license},
        } for m in MODELS.values()],
    }


# ── install ─────────────────────────────────────────────────────────────

def _gb(count: float) -> str:
    return f"{count / 1e9:.1f}"


def download_line() -> str:
    state = _install_state()
    if state["total"] and state["downloaded"] >= state["total"]:
        return "Checking the picture maker"
    return f"Downloading the picture maker: {_gb(state['downloaded'])} of {_gb(state['total'])} GB"


def start_install(model_id: str, *, accept_license: bool = False) -> dict[str, Any]:
    """Download and check the engine and one model. Only ever called because the person pressed the button."""
    global _FETCHED, _TOTAL
    from agent import privacy

    model = MODELS.get(model_id)
    if model is None:
        raise ValueError("Unknown picture model.")
    if model.license.get("confirm") and not accept_license:
        raise ValueError(f"Read the {model.license['name']} and confirm it before downloading {model.label}.")
    if not enabled():
        raise ValueError("Turn on Pictures on this PC (preview) in Creations settings first.")
    if reason := unsupported():
        raise ValueError(reason)
    with _LOCK:
        if _STATE["running"]:
            if _STATE["model"] != model_id:
                raise ValueError("Another picture model is downloading. Wait for it, or stop it first.")
            return _install_state()
        if installed(model_id):
            return _install_state()
        for url in {ENGINE.url, *(f.url for f in _needed(model))}:
            decision = privacy.decide("downloads", url)
            if not decision.allowed:
                raise ValueError(decision.reason)
        remaining, free = _remaining(model), _free_bytes()
        if free < remaining + SPARE_BYTES:
            raise ValueError(f"There isn't enough disk space. The download needs {_gb(remaining + SPARE_BYTES)} GB "
                             f"free, and you have {_gb(free)} GB.")
        _CANCEL.clear()
        _FETCHED, _FILE["downloaded"] = 0, 0
        _TOTAL = sum(f.size for f in ([] if _engine() else [ENGINE]) + [f for f in _needed(model) if not _have(f)])
        _STATE.update(_IDLE, running=True, model=model_id)
        threading.Thread(target=_install, args=(model,), name="pictures-install", daemon=True).start()
    return _install_state()


def first_start_row() -> Optional[dict[str, Any]]:
    """The first-start setup's row, or None. While this is a preview, only someone who turned it on is offered it."""
    if not enabled() or unsupported():
        return None
    on, state = installed(), status()["install"]
    return {"id": "pictures", "name": "Making pictures", "text": "Echo makes pictures on this PC, for free.",
            "size_mb": 0 if on else round(_remaining(MODELS[RECOMMENDED]) / 1e6), "on": on, "busy": state["running"],
            "error": state["error"], "start": {"path": "/creations/pictures/install", "body": {"model": RECOMMENDED}}}


def _own_files(model: Model) -> list[PinnedFile]:
    """This model's files that no other installed model needs."""
    shared = {key for m in MODELS.values() if m.id != model.id and installed(m.id) for key in m.files.values()}
    return [FILES[key] for key in model.files.values() if key not in shared]


def _on_disk(item: PinnedFile) -> int:
    path = _path(item)
    return sum(p.stat().st_size for p in (path, path.with_suffix(path.suffix + ".part")) if p.exists())


def _save_choice(model_id: str) -> None:
    from api.routes.settings import _apply_settings_patch
    _apply_settings_patch({"local_pictures_model": model_id})


def choose(model_id: str) -> None:
    if model_id not in MODELS or not installed(model_id):
        raise ValueError("Download this picture model first.")
    _save_choice(model_id)


def remove(model_id: str) -> None:
    """Delete one model's files, except the ones another installed model shares. The engine goes with the last model."""
    model = MODELS.get(model_id)
    if model is None:
        raise ValueError("Unknown picture model.")
    with _LOCK:
        if _STATE["running"]:
            raise ValueError("Wait for the download, or stop it first.")
        if _MAKING:
            raise ValueError("A picture is being made. Try again when it's done.")
        for item in _own_files(model):
            path = _path(item)
            for file in (_checked(item), path, path.with_suffix(path.suffix + ".part"),
                         path.with_suffix(path.suffix + ".part.json")):
                file.unlink(missing_ok=True)
        if not installed():
            shutil.rmtree(ROOT / "engine", ignore_errors=True)
        _STATE.update(_IDLE)
    if getattr(config, "local_pictures_model", "") == model_id:
        _save_choice("")


def cancel_install() -> dict[str, Any]:
    _CANCEL.set()
    return _install_state()


def _fetch(item: PinnedFile) -> Path:
    global _FETCHED
    from agent import privacy
    from agent.generation_setup import download

    target = _path(item)
    if not _have(item):
        privacy.require("downloads", item.url)   # asked again per file: Offline mode may have come on meanwhile
        _FILE["downloaded"] = 0
        with privacy.scope("downloads"):
            download(item.url, target, item.sha256, item.size, state=_FILE, cancel=_CANCEL)
        record = _checked(item)
        record.write_text(json.dumps([item.sha256, item.size, target.stat().st_mtime_ns]), encoding="utf-8")
        with _LOCK:
            _FETCHED += item.size
            _FILE["downloaded"] = 0
    return target


def _install(model: Model) -> None:
    from agent.privacy import PrivacyBlocked

    error, stopped = "", False
    try:
        if _engine() is None:   # first: it is small, and shows whether this PC can run it before the big files come
            archive = _fetch(ENGINE)
            _unpack_engine(archive)
            archive.unlink(missing_ok=True)
            _checked(ENGINE).unlink(missing_ok=True)
        for item in _needed(model):
            _fetch(item)
    except InterruptedError:
        stopped = True
    except (PrivacyBlocked, EngineError) as exc:
        error = str(exc)
    except ValueError:
        error = "A downloaded file wasn't the one I expected, so I threw it away. Try again."
    except OSError as exc:
        error = f"I couldn't save the download: {exc.strerror or type(exc).__name__}."
    except Exception:   # the connection broke off: httpx errors and an incomplete file
        stopped, error = True, "Check your internet connection."
    with _LOCK:
        _STATE.update(running=False, stopped=stopped, error=error)
        if stopped:
            kept = f"The download stopped at {_gb(_install_state()['downloaded'])} GB. I kept that part."
            _STATE["error"] = f"{kept} {error}".strip()


class EngineError(RuntimeError):
    """The engine can't be used, in the person's words."""


def _unpack_engine(archive: Path) -> None:
    """Unpack the checked archive into its own new folder, and see that the program starts."""
    parent = ROOT / "engine"
    parent.mkdir(parents=True, exist_ok=True)
    for old in parent.glob("new-*"):
        shutil.rmtree(old, ignore_errors=True)
    stage = parent / f"new-{uuid.uuid4().hex[:10]}"
    stage.mkdir()
    try:
        with zipfile.ZipFile(archive) as package:
            entries = [e for e in package.infolist() if not e.is_dir()]
            if len(entries) > 500 or sum(e.file_size for e in entries) > 1_000_000_000:
                raise EngineError("The picture maker's archive is larger than expected, so I didn't unpack it.")
            for entry in entries:
                # The release is a flat list of plain files. Anything else isn't the archive we know.
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", entry.filename) or stat.S_ISLNK(entry.external_attr >> 16):
                    raise EngineError("The picture maker's archive holds an unexpected file, so I didn't unpack it.")
            package.extractall(stage)
        program = stage / "sd-cli"
        if not program.is_file():
            raise EngineError("The picture maker's archive didn't hold the program.")
        program.chmod(0o755)
        try:
            result = subprocess.run([str(program), "--version"], cwd=stage, env=_engine_env(stage), capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=30)
            started = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            started = False
        if not started:
            raise EngineError("The picture maker can't start on this PC. It needs a Linux system from 2024 or newer.")
        shutil.rmtree(parent / ENGINE_RELEASE, ignore_errors=True)
        atomic_replace(stage, parent / ENGINE_RELEASE)
    except zipfile.BadZipFile as exc:
        raise EngineError("The picture maker's archive is damaged. Try again.") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def wait_installed(model_id: str, cancel: threading.Event, say: Callable[[str, float], None]) -> None:
    """Wait for a download the person already said yes to. Stop here stops the download too, and keeps what came."""
    while not installed(model_id):
        state = _install_state()
        if not state["running"]:
            raise DownloadStopped(state["error"] or "The picture maker isn't installed.")
        if cancel.is_set():
            cancel_install()
        say(download_line(), 0.0)
        time.sleep(0.2)
    if cancel.is_set():
        raise InterruptedError(STOPPED)


# ── one picture ─────────────────────────────────────────────────────────

_ENGINE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS",
               "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "NVIDIA_VISIBLE_DEVICES")


def _engine_env(folder: Path) -> dict[str, str]:
    """Only what a graphics program needs: no keys, no proxy, and not this app's own library path."""
    env = child_env()
    return {**{key: env[key] for key in _ENGINE_ENV if env.get(key)}, "LD_LIBRARY_PATH": str(folder)}


class _Full(RuntimeError):
    """The engine ran out of memory."""


def _free_card_mb() -> int:
    from agent.generation_setup import gpus
    return max((gpu["free_vram_mb"] for gpu in gpus()), default=0)


def _free_ram_mb() -> int:
    import psutil
    return int(psutil.virtual_memory().available / 1024**2)


def _fits_beside(model: Model, extra_mb: int = 0) -> bool:
    """Whether the picture fits next to whatever is loaded now, so the chat model can stay where it is."""
    return _free_card_mb() >= model.card_mb + extra_mb and _free_ram_mb() >= BESIDE_RAM_MB + extra_mb


def _budget(model: Model) -> list[str]:
    """How much of the card the engine may use: what is free, less what it takes on top of its budget and a reserve.
    It was as fast with 1.5 GB as with 4, so more than 4 is not worth taking from other programs."""
    if not model.budget:
        return []
    return ["--max-vram", f"{min(4.0, max(1.5, (_free_card_mb() - 600) / 1024)):.1f}"]


def _wait_for_card(cancel: threading.Event, needed_mb: int = FREE_CARD_MB) -> None:
    until = time.monotonic() + CARD_WAIT
    while _free_card_mb() < needed_mb:
        if time.monotonic() > until:
            raise RuntimeError(CARD_IN_USE)
        if cancel.wait(0.5):
            raise InterruptedError(STOPPED)


def _kill(process: subprocess.Popen) -> None:
    """End the engine and everything it started."""
    def send(sig: int, patience: float) -> None:
        try:
            os.killpg(process.pid, sig)   # it leads its own group (start_new_session)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            process.wait(timeout=patience)
        except subprocess.TimeoutExpired:
            pass

    if process.poll() is None:
        send(signal.SIGTERM, 2)
    send(signal.SIGKILL, 10)   # also a child that outlived it or ignored SIGTERM
    _PROCESSES.discard(process)


@atexit.register
def _stop_engines() -> None:
    for process in list(_PROCESSES):
        _kill(process)


def _run_engine(args: list[str], folder: Path, log: Path, steps: int, cancel: threading.Event,
                say: Callable[[str, float], None], picture: Path) -> None:
    with log.open("wb") as output:
        process = subprocess.Popen(args, cwd=log.parent, env=_engine_env(folder), stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    _PROCESSES.add(process)
    try:
        until, step = time.monotonic() + TIME_LIMIT, 0
        while process.poll() is None:
            if cancel.wait(0.2 if step < steps else 0.03):   # the last step: be there before it starts closing
                raise InterruptedError(STOPPED)
            if "images saved" in _tail(log):
                break   # done: ended here, because it sometimes crashes in the graphics driver while closing by itself
            if time.monotonic() > until:
                raise RuntimeError(f"The picture took longer than {TIME_LIMIT // 60} minutes, so I stopped it.")
            if log.stat().st_size > 16_000_000:
                raise RuntimeError("The picture maker kept reporting problems, so I stopped it.")
            # The engine draws a bar per phase ("| 5/8 - 1.20s/it"); the one that counts to `steps` is the picture.
            step = max((int(n) for n, of in re.findall(r"(\d+)/(\d+) ", _tail(log)) if int(of) == steps), default=0)
            if step:
                say(f"Making your picture: step {min(step, steps)} of {steps}", 0.1 + 0.8 * min(step, steps) / steps)
    finally:
        _kill(process)
    if process.returncode:
        if picture.is_file() and "images saved" in _tail(log):
            return   # ended by us, or crashed while closing: the picture was already written
        if re.search(r"(?i)out ?of ?(?:device|host)? ?memory|failed to allocate|allocation failed|memory precheck", _tail(log, 200_000)):
            raise _Full(CARD_IN_USE)
        raise RuntimeError("The picture maker stopped with an error. Try again.")


def _tail(log: Path, size: int = 4000) -> str:
    with log.open("rb") as handle:
        handle.seek(max(0, log.stat().st_size - size))
        return handle.read().decode("utf-8", "replace")


def generate(job: Any, cancel: threading.Event, say: Callable[[str, float], None]) -> bytes:
    """Make one picture. Returns the engine's PNG; nothing else of the run is left behind."""
    global _MAKING
    from agent.admission import LOCAL_GATE

    say("Waiting for my turn on the graphics card", 0.0)
    try:
        with LOCAL_GATE.enter(cancel=cancel, rank=0):   # one picture at a time, and no chat model meanwhile
            try:
                with _LOCK:   # removing a model takes the same lock
                    model, engine = MODELS.get(job.model), _engine()
                    if model is None or engine is None or not installed(model.id):
                        raise RuntimeError("The picture maker isn't installed.")
                    _MAKING = model.id
                return _make(job, model, engine, cancel, say)
            finally:
                _MAKING = ""
    except InterruptedError as exc:
        raise InterruptedError(STOPPED) from exc


def _make(job: Any, model: Model, engine: Path, cancel: threading.Event, say: Callable[[str, float], None]) -> bytes:
    from agent import picture_loras
    from agent.lean import gpu_handoff

    say("Making your picture", 0.05)
    loaded = gpu_handoff.chat_models_loaded()
    loras = picture_loras.prepare_size(job.settings.loras)
    if loaded and _fits_beside(model, loras):
        try:
            return _picture(job, model, engine, cancel, say)
        except _Full:   # the room was gone after all: take the longer way once
            pass
    if loaded:
        say("Making your picture. My chat model makes room for it and comes back right after", 0.05)
    gpu_handoff.free_card(cancel=cancel)
    _wait_for_card(cancel, model.card_mb + loras)
    if _free_ram_mb() < LEAST_RAM_MB:
        raise RuntimeError(MEMORY_IN_USE)
    return _picture(job, model, engine, cancel, say)


def _picture(job: Any, model: Model, engine: Path, cancel: threading.Event, say: Callable[[str, float], None]) -> bytes:
    from agent import picture_loras

    work = ROOT / "work"
    shutil.rmtree(work, ignore_errors=True)   # what a crash left; the gate means no other picture is running
    work.mkdir(parents=True)
    try:
        prompt, picture = work / "prompt.txt", work / "picture.png"
        # In a file, not on the command line, where every program on the PC could read it. "<lora:…>" is an
        # instruction to the engine to load a file, not part of a description.
        text = picture_loras.with_triggers(job.prompt, job.settings.loras)
        tags = picture_loras.prepare(job.settings.loras, work / "loras")
        prompt.write_text(re.sub(r"<\s*lora\s*:[^>]*>?", " ", text, flags=re.IGNORECASE) + tags, encoding="utf-8")
        args = [str(engine)]
        for option, key in model.files.items():
            args += [option, str(_path(FILES[key]))]
        args += ["--steps", str(model.steps), *model.options, *_budget(model),
                 *(["--lora-model-dir", str(work / "loras")] if tags else []), "-W", str(SIZE), "-H", str(SIZE),
                 "--seed", str((job.settings.seed or 0) % 2**31), "--prompt-file", str(prompt),
                 "--disable-image-metadata", "-o", str(picture)]
        _run_engine(args, engine.parent, work / "engine.log", model.steps, cancel, say, picture)
        if not picture.is_file():
            raise RuntimeError("The picture maker finished without a picture. Try again.")
        if unused := picture_loras.not_applied(job.settings.loras, _tail(work / "engine.log", 2_000_000)):
            raise RuntimeError(f"The LoRA {unused} doesn't work with this picture model, so I made nothing. Turn it off or remove it.")
        return picture.read_bytes()
    finally:
        shutil.rmtree(work, ignore_errors=True)
