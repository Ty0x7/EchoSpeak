"""The first start: who still needs setup, where they were, and what this PC can do. Choices live in settings."""
from agent.atomic_replace import replace as atomic_replace
import json
import os
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from config import DATA_DIR

router = APIRouter(prefix="/onboarding", tags=["onboarding"])
STATE_PATH = Path(DATA_DIR) / "onboarding.json"
_LOCK = threading.Lock()


VERSION = 2     # the three steps: model, what Echo may do, extras. Version 1 had six other ones.


def _record() -> dict:
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(status: str, step: int = 0) -> None:
    with _LOCK:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = STATE_PATH.with_suffix(".tmp")
        temp.write_text(json.dumps({"status": status, "step": step, "updated_at": time.time(), "version": VERSION}),
                        encoding="utf-8")
        atomic_replace(temp, STATE_PATH)


def _has_chats() -> bool:
    from agent.threads import get_thread_manager
    return any(t.message_count > 0 for t in get_thread_manager().list_threads(include_archived=True, limit=10000))


def _has_settings() -> bool:
    from api.routes.settings import _local_setup_chosen
    if _local_setup_chosen():       # also when the settings can't be read now: then they exist
        return True
    from api.deps import settings_to_change
    return bool(settings_to_change())


def begin() -> None:
    """Called once as the backend starts, before a local model is picked automatically. Someone who already has
    settings or chats is marked, so setup never opens for them, not even after they delete their chats."""
    state = _record().get("status")
    if state in {"completed", "skipped", "existing"}:
        return
    if _has_chats() or (state is None and _has_settings()):
        _write("existing")
    elif state is None:
        _write("new")


@router.get("")
def status():
    state = _record()
    name = state.get("status", "new")
    step = state.get("step", 0) if state.get("version") == VERSION else 0
    return {"status": name, "step": step, "chats": (chats := _has_chats()),
            "show": not chats and name not in {"completed", "skipped", "existing"}}


class Progress(BaseModel):
    status: Literal["in_progress", "completed", "skipped"] = "in_progress"
    step: int = Field(default=0, ge=0, le=2)


@router.put("")
def progress(request: Progress):
    # Someone who opens setup again from Settings is not made new by it.
    if not (request.status == "in_progress" and _record().get("status") in {"completed", "existing"}):
        _write(request.status, request.step)
    return request.model_dump()


@router.get("/look")
def look():
    """This PC, the programs and models on it, and the one model to start with. Downloads and saves nothing."""
    from agent.first_start import look as look_at_pc
    return look_at_pc(prefer_saved=_record().get("status") in {"completed", "existing"})


@router.get("/extras")
def extras():
    from agent.first_start import extras as rows
    return {"items": rows()}


class ModelDownload(BaseModel):
    provider: Literal["lmstudio", "ollama"]
    model: str = Field(min_length=1, max_length=150)


@router.post("/local-models/jobs")
def download_model(request: ModelDownload):
    from agent.local_model_setup import start
    from agent.privacy import PrivacyBlocked
    try:
        return start(request.provider, request.model)
    except PrivacyBlocked as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/local-models/jobs/{job_id}")
def download_status(job_id: str):
    from agent.local_model_setup import get_job
    try:
        return get_job(job_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/local-models/jobs/{job_id}/cancel")
def stop_download(job_id: str):
    from agent.local_model_setup import cancel
    try:
        return cancel(job_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
