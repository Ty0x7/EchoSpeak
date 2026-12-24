"""Lean generation orchestration using the existing durable job and asset stores."""
from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import hashlib
import io
import json
import os
import secrets
import threading
import time
from pathlib import Path

from agent.generation_runtime import GenerationJob, GenerationSettings, get_generation_job_store
from agent.media_library import MediaLibraryAsset, get_media_library_store
from agent.generation_providers import IMAGE_MODEL, VIDEO_MODEL, MODELS, generate, provider_statuses
from agent import image_safety, local_images, picture_loras
from config import config

LOCAL = local_images.PROVIDER   # pictures made on this PC (agent/local_images.py)

_LOCK = threading.RLock()
_ACTIVE: dict[str, threading.Event] = {}
_SLOTS = threading.BoundedSemaphore(2)


def default_image_provider() -> str:
    """Who makes a picture when neither the request nor the settings name a provider.

    Local pictures once they are installed, or to offer their download when nothing else is set up. Someone who saved
    a Gemini model, or who already uses Gemini (creation on, key saved), keeps it until they install local pictures.
    Local never turns into a paid provider by itself: a failure there is reported, not retried elsewhere.
    """
    if not local_images.enabled() or getattr(config, "generation_image_model", ""):
        return "gemini-images"
    if not local_images.installed(local_images.current_model()) and config.allow_generation_actions and config.gemini.api_key:
        return "gemini-images"
    return LOCAL


def resolve_selection(kind: str, provider: str = "", model: str = "") -> tuple[str, str]:
    if kind not in {"image", "video"}:
        raise ValueError("Choose image or video")
    saved = str(getattr(config, f"generation_{kind}_provider") or "") or (default_image_provider() if kind == "image" else "gemini-video")
    chosen = provider or saved
    if chosen == LOCAL:
        if kind != "image":
            raise ValueError("Only images can be made on this PC for now, not video.")
        return LOCAL, local_images.current_model()
    if not model:
        if chosen == saved:
            model = str(getattr(config, f"generation_{kind}_model", "") or "")
        default = (IMAGE_MODEL if kind == "image" else VIDEO_MODEL) if chosen == "comfyui-local" else MODELS.get(chosen, "")
        model = model or default
    supported = {"image": {"gemini-images", "comfyui-local"}, "video": {"gemini-video", "minimax-video", "comfyui-local"}}
    if chosen not in supported[kind]:
        raise ValueError(f"Provider {chosen} does not support {kind} generation")
    return chosen, model


def _ai_mark(edited: bool):
    """The mark inside every saved picture: made by AI, in the words other programs look for (IPTC, in XMP)."""
    from PIL.PngImagePlugin import PngInfo
    kind = "compositeWithTrainedAlgorithmicMedia" if edited else "trainedAlgorithmicMedia"
    mark = PngInfo()
    mark.add_itxt("XML:com.adobe.xmp", (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
        'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        f'Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/{kind}" '
        'xmp:CreatorTool="EchoSpeak"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'))
    mark.add_text("Comment", "Made with AI (EchoSpeak)")
    return mark


def _validated_output(data: bytes, kind: str, edited: bool = False) -> tuple[bytes, str]:
    if not data or len(data) > 256_000_000:
        raise ValueError("Empty or oversized generation output")
    if kind == "image":
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > 40_000_000:
                raise ValueError("Image dimensions exceed the limit")
            img.load()
            output = io.BytesIO()
            img.convert("RGBA").save(output, format="PNG", pnginfo=_ai_mark(edited))
        return output.getvalue(), ".png"
    import av
    with av.open(io.BytesIO(data)) as clip:
        if not clip.streams.video or "mp4" not in clip.format.name:
            raise ValueError("Provider output is not an MP4 video")
        next(clip.decode(video=0))
    return data, ".mp4"


def _worker(job: GenerationJob, cancel: threading.Event):
    store = get_generation_job_store()
    acquired = False
    local, shown = job.provider_id == LOCAL, [0.0]
    def progress(text: str, share: float):
        # On disk for the card and for the waiting tool call; at most twice a second, so a download doesn't hammer it.
        if text != job.detail and (time.monotonic() - shown[0] >= 0.5 or text[:8] != job.detail[:8]):
            shown[0], job.detail, job.progress = time.monotonic(), text, share
            store.save(job)
    try:
        if local:   # before taking a slot: a long download must not hold up other creations
            local_images.wait_installed(job.model, cancel, progress)
        while not acquired:
            if cancel.is_set():
                raise InterruptedError("Cancelled before submission")
            acquired = _SLOTS.acquire(timeout=0.2)
        if not (local_images.enabled() if local else config.allow_generation_actions):
            raise RuntimeError("Generation has been disabled in settings")
        job.status = "running"
        store.save(job)
        def checkpoint(remote_id):
            job.provider_job_id = remote_id
            store.save(job)
        data, kind = generate(job, checkpoint, cancel, progress) if local else generate(job, checkpoint, cancel)
        if cancel.is_set():
            raise InterruptedError(local_images.STOPPED if local else "Cancelled. Provider billing may still apply.")
        data, suffix = _validated_output(data, kind, bool(job.input_asset_ids))
        checked = image_safety.check_picture(data) if kind == "image" else "not checked"
        library = get_media_library_store()
        folder = library.root / "files"
        folder.mkdir(parents=True, exist_ok=True)
        filename = job.id + suffix
        target = folder / filename
        temp = target.with_suffix(suffix + ".part")
        temp.write_bytes(data)
        atomic_replace(temp, target)
        asset = library.register(MediaLibraryAsset(id="asset-" + job.id, project_id=job.project_id,
            session_id=job.session_id, name=filename, media_kind=kind, source_kind="generated",
            storage_scope="library", project_relative_path="files/" + filename,
            sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data), prompt=job.prompt,
            provider=job.provider_id, model=job.model, settings={**job.settings.model_dump(), "input_asset_ids": job.input_asset_ids, "picture_check": checked}, job_id=job.id,
            execution_id=job.execution_id))
        job.output_asset_ids = [asset.id]
        job.status, job.progress = "completed", 1
    except local_images.DownloadStopped as exc:
        job.status, job.error_code, job.error = "cancelled", "download_stopped", str(exc)
    except InterruptedError as exc:
        job.status, job.error_code, job.error = "cancelled", "cancelled", str(exc)
        job.cancellation_requested = True
    except image_safety.Refused as exc:
        job.status, job.error_code, job.error = "failed", "refused", str(exc)
    except Exception as exc:
        from agent.lean.policy import redact_secrets
        job.status, job.error_code, job.error = "failed", "generation_failed", redact_secrets(str(exc))[:700]
    finally:
        job.detail = ""
        with _LOCK:   # together, so a Stop arriving now can't write its older copy over the result
            store.save(job)
            _ACTIVE.pop(job.id, None)
        if acquired:
            _SLOTS.release()


def submit(*, session_id: str, execution_id: str, prompt: str, kind: str, provider: str = "", model: str = "", settings: GenerationSettings | None = None, input_asset_ids: list[str] | None = None, loras: list[str] | None = None) -> GenerationJob:
    image_safety.check_request(prompt, editing=bool(input_asset_ids))   # every provider, before anything else
    provider, model = resolve_selection(kind, provider, model)
    if provider == LOCAL:
        if not local_images.enabled():
            raise ValueError("Pictures on this PC is a preview that is off. It can be turned on in Creations settings.")
        if input_asset_ids:
            raise ValueError("Changing an existing picture isn't possible on this PC yet; only making a new one is.")
        if reason := local_images.unsupported():
            raise ValueError(reason)
        used = picture_loras.choose(model, loras)
        image_safety.check_request(picture_loras.with_triggers(prompt, used))
        settings = GenerationSettings(width=local_images.SIZE, height=local_images.SIZE, loras=used,
                                      seed=settings.seed if settings and settings.seed is not None else secrets.randbelow(2**31))
    elif not config.allow_generation_actions:
        raise ValueError("Enable image/video creation in Creations settings first.")
    from agent.threads import get_thread_manager
    from agent.state import get_state_store
    if not get_thread_manager().get_thread(session_id):
        raise ValueError("Chat does not exist")
    inputs = list(dict.fromkeys(input_asset_ids or []))
    if inputs and (kind != "image" or provider not in {"gemini-images", "comfyui-local"}):
        raise ValueError("Image editing is supported by Gemini images and local ComfyUI image workflows.")
    if provider == "comfyui-local" and len(inputs) > 1:
        raise ValueError("The local image-to-image preset supports one reference image.")
    state = get_state_store().get_thread_state(session_id)
    from agent.creation_references import read_references
    read_references(session_id, state.active_project_id or "", inputs)
    key = hashlib.sha256(json.dumps([execution_id, kind, provider, model, prompt, inputs, *([settings.loras] if settings and settings.loras else [])]).encode()).hexdigest()
    store = get_generation_job_store()
    with _LOCK:
        old = store.find_idempotent(session_id, key)
        if old:
            return old
        if len(_ACTIVE) >= 6:
            raise ValueError("Generation queue is full; wait for an existing job to finish.")
        state = get_state_store().get_thread_state(session_id)
        job = GenerationJob(idempotency_key=key, session_id=session_id, project_id=state.active_project_id or "",
            origin="lean_creation", execution_id=execution_id, prompt=prompt, kind=kind, provider_id=provider, model=model,
            input_asset_ids=inputs,
            settings=settings or GenerationSettings(width=512, height=512, seed=secrets.randbelow(2**32)))
        if provider == LOCAL and not local_images.installed(model) and not local_images.installing(model):
            # Nothing is fetched until the person says yes on the card (start_local_job).
            job.status, job.error_code = "blocked", "needs_download"
            return store.save(job)
        store.save(job)
        _launch(job)
    return job


def _launch(job: GenerationJob) -> None:
    cancel = threading.Event()
    _ACTIVE[job.id] = cancel
    threading.Thread(target=_worker, args=(job, cancel), daemon=True, name="creation-" + job.id[-8:]).start()


def start_local_job(job_id: str) -> GenerationJob:
    """The person pressed "Download and make my picture", Continue or Try again on the card of a local picture."""
    store = get_generation_job_store()
    with _LOCK:
        job = store.get(job_id)
        if not job or job.provider_id != LOCAL:
            raise ValueError("Creation job not found")
        if job_id in _ACTIVE or job.status == "completed":
            return job
        if not local_images.enabled():
            raise ValueError("Turn on Pictures on this PC (preview) in Creations settings first.")
        image_safety.check_request(picture_loras.with_triggers(job.prompt, job.settings.loras))
        if len(_ACTIVE) >= 6:
            raise ValueError("Generation queue is full; wait for an existing job to finish.")
        job.model = local_images.current_model()
        if not local_images.installed(job.model):
            local_images.start_install(job.model)
        job.status, job.error_code, job.error, job.progress, job.cancellation_requested = "queued", "", "", 0, False
        store.save(job)
        _launch(job)
        return job


def recover_job(job_id: str):
    """Poll an existing remote job only. A recovery never makes a submission."""
    store = get_generation_job_store()
    with _LOCK:
        job = store.get(job_id)
        if not job:
            raise ValueError("Creation job not found")
        if job_id in _ACTIVE or job.status == "completed":
            return job
        if job.status != "failed" or not job.provider_job_id or job.provider_id not in {"gemini-video", "minimax-video", "comfyui-local"}:
            raise ValueError("No recoverable provider job ID is saved. EchoSpeak will not automatically resubmit it.")
        if len(_ACTIVE) >= 6:
            raise ValueError("Wait for an existing creation to finish before reconnecting.")
        job.status, job.error, job.error_code = "queued", "", ""
        store.save(job)
        event = threading.Event()
        _ACTIVE[job.id] = event
        threading.Thread(target=_worker, args=(job, event), daemon=True, name="creation-recovery").start()
        return job


def recover_pending_jobs():
    for job in get_generation_job_store().list(limit=500):
        if job.error_code == "process_interrupted" and job.provider_job_id:
            try:
                recover_job(job.id)
            except ValueError:
                pass


def cancel_job(job_id: str):
    store = get_generation_job_store()
    with _LOCK:
        job = store.get(job_id)
        if not job:
            raise ValueError("Generation job not found")
        event = _ACTIVE.get(job_id)
        if event:
            event.set()
            job.cancellation_requested = True
            store.save(job)
        if job.provider_id == LOCAL:
            return {"requested": bool(event), "detail": "Stopping."}
        # Never interrupt a shared ComfyUI server or pretend a cloud charge was reversed.
        return {"requested": bool(event), "detail": "Stops waiting and retaining results. A provider job may continue and incur charges."}


def _follow(job: GenerationJob) -> GenerationJob:
    """Wait for a picture being made on this PC, so the chat model isn't loaded again just to ask how it is going.

    Returns at once while its download runs, and when this thread already holds the local model gate: the picture
    needs that gate, so waiting here would never end. Stopping the turn stops the picture.
    """
    from agent.admission import LOCAL_GATE
    from agent.lean import progress
    store = get_generation_job_store()
    stopped_at = 0.0
    while job.status in {"queued", "running"} and not LOCAL_GATE.held_here() and local_images.installed(job.model):
        if job.detail:
            progress.report(job.detail)
        if progress.stop_requested():
            if not stopped_at:
                stopped_at = time.monotonic()
                cancel_job(job.id)
            elif time.monotonic() - stopped_at > 20:
                break
        time.sleep(0.2)
        job = store.get(job.id)
    return job


_LOCAL_NEXT = {
    "needs_download": "Nothing is made yet. The card in the EchoSpeak app asks the person to download the picture maker "
        "first; Creations settings has the same button. Tell them that in one sentence and end your turn. Don't call this "
        "again and don't use another provider.",
    "waiting": "The picture maker is still downloading; the card shows it and the picture follows by itself. Tell the "
        "person they can keep chatting, and end your turn. Don't check on it.",
    "completed": "The picture is shown in the chat and saved in Creations. Say so in one short sentence.",
}


def _show_local(job: GenerationJob):
    """The result of a picture made on this PC, for the model, the card and the terminal's one line."""
    from agent.lean.toolbox import ToolResult
    card = [{"type": "creation", "data": {"id": job.id}}]
    if job.status in {"failed", "cancelled"}:
        return ToolResult(False, f"Error: {job.error} Tell the person this; don't use another provider unless they ask for it.",
                          0, own_words=True)
    state = "completed" if job.status == "completed" else "needs_download" if job.status == "blocked" else "waiting"
    result, meta = {"job_id": job.id, "status": job.status, "provider": job.provider_id, "next": _LOCAL_NEXT[state]}, {}
    if state == "completed" and job.output_asset_ids:
        library = get_media_library_store()
        asset = library.get(job.output_asset_ids[0])
        if asset:
            result["file"] = meta["saved_file"] = str(library.root / asset.project_relative_path)
    return ToolResult(True, json.dumps(result), 0, widgets=card, meta=meta)


def generation_tools(session_id: str, execution_id: str):
    from agent.lean.toolbox import NativeTool
    from agent.lean.widgets import attach
    def show(job):
        attach({"type": "creation", "data": {"id": job.id}})
        return json.dumps({"job_id": job.id, "status": job.status, "provider": job.provider_id, "model": job.model,
            "error": job.error, "assets": job.output_asset_ids,
            "next": "Use creation_status to wait until completed. The card also updates automatically."})
    def create(args):
        from agent.lean.toolbox import ToolResult
        try:
            job = make(args)
        except image_safety.Refused as exc:
            return ToolResult(False, f"{exc} Tell the person this, and don't try it in other words.", 0, outcome="refused")
        return _show_local(_follow(job)) if job.provider_id == LOCAL else show(job)
    def make(args):
        return submit(session_id=session_id, execution_id=execution_id,
            prompt=str(args.get("prompt") or ""), kind=str(args.get("kind") or "image"),
            provider=str(args.get("provider") or ""), model=str(args.get("model") or ""), input_asset_ids=list(args.get("input_asset_ids") or []),
            loras=None if args.get("loras") is None else list(args["loras"]))
    def loras(args):
        try:
            return picture_loras.tool(args)
        except (ValueError, OSError) as exc:
            return f"Error: {exc}"
    def status(args):
        store = get_generation_job_store()
        job = store.get(str(args.get("job_id") or ""))
        if not job or job.session_id != session_id:
            return "Error: no such creation in this chat."
        if job.provider_id == LOCAL:
            return _show_local(_follow(job))
        until = time.monotonic() + min(20, max(0, int(args.get("wait_seconds", 10))))
        while job.status in {"queued", "running"} and time.monotonic() < until:
            time.sleep(0.5)
            job = store.get(job.id)
        return show(job)
    with_loras, extra = {}, []
    if local_images.enabled():
        with_loras = {"loras": {"type": "array", "items": {"type": "string"}, "maxItems": picture_loras.MOST_ON,
            "description": "echo-local only: names of linked LoRAs for this one picture; [] for none. Omit to use the ones that are on."}}
        extra = [NativeTool(name="picture_loras", description="LoRAs (style add-ons) for pictures made on this PC. When the person says "
            "they downloaded one, use add: with its path, or without a path to take the new one in their downloads folder. It links the "
            "file; it can't download one. change turns one on or off or sets its strength; remove only forgets the link.",
            parameters={"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "add", "change", "remove"]},
                "path": {"type": "string", "description": "add: the .safetensors file"}, "name": {"type": "string"},
                "trigger": {"type": "string", "description": "words its maker says to put in the prompt"},
                "strength": {"type": "number", "description": "0.1 to 2, 1 is normal"}, "on": {"type": "boolean"}}, "required": ["action"]}, func=loras)]
    return [NativeTool(name="create_media", description="Create an image or video from a prompt. Omit provider to use the user's own choice; "
        "echo-local makes images free on this PC and waits until they are done. "
        "For image editing, supply existing image asset IDs as input_asset_ids and describe the requested changes. Originals remain unchanged. Local edits are image-to-image variants. "
        "Result appears in chat and Creations. Cloud requests upload references, ask approval and may cost money. Never resubmit a pending job; use creation_status.",
        parameters={"type": "object", "properties": {"kind": {"type": "string", "enum": ["image", "video"]},
            "prompt": {"type": "string"}, "provider": {"type": "string", "enum": ["echo-local", "gemini-images", "gemini-video", "minimax-video", "comfyui-local"]},
            "model": {"type": "string", "description": "Optional model ID; omit to use settings."}, "input_asset_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 4, "description": "Reference images in this chat or its project. Gemini supports image edits; local supports one reference variant."}, **with_loras}, "required": ["kind", "prompt"]}, func=create),
        NativeTool(name="creation_status", description="Check or wait for a creation in this chat. Repeat while running, then report the result.",
            parameters={"type": "object", "properties": {"job_id": {"type": "string"}, "wait_seconds": {"type": "integer"}}, "required": ["job_id"]}, func=status, parallel_safe=True), *extra]
