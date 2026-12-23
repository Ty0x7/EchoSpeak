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
import tempfile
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
FREE_CARD_MB = 5000         # free graphics memory to start with: an estimate, not measured yet
MIN_CARD_MB = 7000          # an "8 GB" card reports a little less
SPARE_BYTES = 2_000_000_000  # disk space left over after a download

STOPPED = "Stopped. No picture was saved."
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
    license: dict[str, Any]      # name, url, summary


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
}

RECOMMENDED = "z-image-turbo"
MODELS = {m.id: m for m in (
    Model("z-image-turbo", "Z-Image-Turbo", "Alibaba's Tongyi lab",
          {"--diffusion-model": "z-image-turbo", "--llm": "qwen3-4b", "--vae": "flux1-vae"},
          ("--cfg-scale", "1.0"), 8,
          {"name": "Apache 2.0", "url": "https://huggingface.co/Tongyi-MAI/Z-Image-Turbo",
           "summary": "Free, also for business use."}),
)}

_LOCK = threading.RLock()
_CANCEL = threading.Event()
_IDLE = {"running": False, "model": "", "message": "", "error": "", "stopped": False}
_STATE: dict[str, Any] = dict(_IDLE)
_FILE: dict[str, Any] = {"downloaded": 0}   # the shared downloader's progress on the file it is on
_FETCHED = 0                                # bytes of this install's files that are finished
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


def installing() -> bool:
    return bool(_STATE["running"])


def current_model() -> str:
    """The model the next picture is made with, or the recommended one when nothing is installed."""
    return RECOMMENDED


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
        model = MODELS.get(state["model"])
        total = sum(f.size for f in _needed(model)) + ENGINE.size if model else 0
        done = min(total, _FETCHED + int(_FILE["downloaded"])) if state["running"] else 0
        if model and not state["running"]:
            done = max(0, total - _remaining(model))
        return {**state, "downloaded": done, "total": total}


def status() -> dict[str, Any]:
    """Everything a screen needs to offer local pictures (``GET /creations/pictures``). Reads only; starts nothing."""
    reason = unsupported()
    return {
        "enabled": enabled(), "preview": True, "supported": not reason, "reason": reason,
        "current": current_model(), "free_bytes": _free_bytes(), "install": _install_state(),
        "models": [{
            "id": m.id, "label": m.label, "maker": m.maker, "installed": installed(m.id),
            "recommended": m.id == RECOMMENDED, "download_bytes": _remaining(m), "license": dict(m.license),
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


def start_install(model_id: str) -> dict[str, Any]:
    """Download and check the engine and one model. Only ever called because the person pressed the button."""
    from agent import privacy

    model = MODELS.get(model_id)
    if model is None:
        raise ValueError("Unknown picture model.")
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
        _STATE.update(_IDLE, running=True, model=model_id)
        threading.Thread(target=_install, args=(model,), name="pictures-install", daemon=True).start()
    return _install_state()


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
    global _FETCHED
    from agent.privacy import PrivacyBlocked

    error, stopped = "", False
    try:
        with _LOCK:
            _FETCHED, _FILE["downloaded"] = 0, 0
        if _engine() is None:   # first: it is small, and shows whether this PC can run it before the big files come
            archive = _fetch(ENGINE)
            _unpack_engine(archive)
            archive.unlink(missing_ok=True)
            _checked(ENGINE).unlink(missing_ok=True)
        else:
            _FETCHED += ENGINE.size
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


def _wait_for_card(cancel: threading.Event) -> None:
    from agent.generation_setup import gpus

    until = time.monotonic() + CARD_WAIT
    while max((gpu["free_vram_mb"] for gpu in gpus()), default=0) < FREE_CARD_MB:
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
                say: Callable[[str, float], None]) -> None:
    with log.open("wb") as output:
        process = subprocess.Popen(args, cwd=log.parent, env=_engine_env(folder), stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    _PROCESSES.add(process)
    try:
        until = time.monotonic() + TIME_LIMIT
        while process.poll() is None:
            if cancel.wait(0.2):
                raise InterruptedError(STOPPED)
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
        if re.search(r"(?i)out ?of ?(?:device|host)? ?memory|failed to allocate|allocation failed", _tail(log, 200_000)):
            raise RuntimeError(CARD_IN_USE)
        raise RuntimeError("The picture maker stopped with an error. Try again.")


def _tail(log: Path, size: int = 4000) -> str:
    with log.open("rb") as handle:
        handle.seek(max(0, log.stat().st_size - size))
        return handle.read().decode("utf-8", "replace")


def generate(job: Any, cancel: threading.Event, say: Callable[[str, float], None]) -> bytes:
    """Make one picture. Returns the engine's PNG; nothing else of the run is left behind."""
    from agent.admission import LOCAL_GATE
    from agent.lean import gpu_handoff

    model, engine = MODELS.get(job.model), _engine()
    if model is None or engine is None or not installed(model.id):
        raise RuntimeError("The picture maker isn't installed.")
    say("Waiting for my turn on the graphics card", 0.0)
    try:
        with LOCAL_GATE.enter(cancel=cancel, rank=0):
            say("Making your picture. I'm putting my chat model aside for a moment, so I can't answer until it's done", 0.05)
            gpu_handoff.free_card(cancel=cancel)
            _wait_for_card(cancel)
            work = ROOT / "work"
            shutil.rmtree(work, ignore_errors=True)   # what a crash left; the gate means no other picture is running
            work.mkdir(parents=True)
            try:
                folder = Path(tempfile.mkdtemp(dir=work))
                prompt, picture = folder / "prompt.txt", folder / "picture.png"
                # In a file, not on the command line, where every program on the PC could read it. "<lora:…>" is an
                # instruction to the engine to load a file, not part of a description.
                prompt.write_text(re.sub(r"<\s*lora\s*:[^>]*>?", " ", job.prompt, flags=re.IGNORECASE), encoding="utf-8")
                args = [str(engine)]
                for option, key in model.files.items():
                    args += [option, str(_path(FILES[key]))]
                args += ["--steps", str(model.steps), *model.options, "-W", str(SIZE), "-H", str(SIZE),
                         "--seed", str((job.settings.seed or 0) % 2**31), "--prompt-file", str(prompt),
                         "--disable-image-metadata", "-o", str(picture)]
                _run_engine(args, engine.parent, folder / "engine.log", model.steps, cancel, say)
                if not picture.is_file():
                    raise RuntimeError("The picture maker finished without a picture. Try again.")
                return picture.read_bytes()
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except InterruptedError as exc:
        raise InterruptedError(STOPPED) from exc
