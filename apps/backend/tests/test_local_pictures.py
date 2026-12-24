"""Pictures made on this PC (agent/local_images.py), with a stand-in engine, file server and chat runtime.

The stand-in engine is a small program that takes the real one's options, draws its progress bar and writes a PNG.
"""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import sys
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest
from PIL import Image

from agent import generation_providers, generation_service as service, image_safety, local_images as pictures
from agent.admission import LOCAL_GATE
from agent.generation_runtime import GenerationJobStore
from agent.lean import gpu_handoff, progress
from agent.lean.policy import evaluate
from agent.media_library import MediaLibraryStore

ENGINE = '''#!{python}
import os, sys, time, subprocess
if "--version" in sys.argv: print("stand-in"); sys.exit(0)
args = dict(zip(sys.argv[1:], sys.argv[2:]))
prompt = open(args["--prompt-file"]).read()
with open({log!r}, "a") as log: log.write("run " + args.get("--max-vram", "-") + "\\n")
print("loading 40/40 - 1.0GB/s", flush=True)
print("  |====>   | 3/" + args["--steps"] + " - 1.20s/it", flush=True)
import re, glob
for name in re.findall(r"<lora:([^:>]+):", prompt):
    file = os.path.join(args["--lora-model-dir"], name + ".safetensors")
    assert os.path.getsize(file) > 0
    if "IGNORED" not in prompt: print("diffusion: (2 / 2) LoRA tensors have been applied, lora_file_path = " + os.path.realpath(file) + " --- lora.hpp")
open({log!r} + ".prompt", "w").write(prompt)
if "SLOW" in prompt:
    child = subprocess.Popen(["sleep", "60"])
    open({pids!r}, "w").write(str(os.getpid()) + " " + str(child.pid))
    time.sleep(60)
if "OOM" in prompt or ("TIGHT" in prompt and open({log!r}).read().count("run") == 1): print("device memory precheck on Vulkan0: need 1654 MB"); sys.exit(1)
from PIL import Image
Image.new("RGB", (32, 32), "orange").save(args["-o"])
print("[I] 1/1 images saved")
if "CLOSING" in prompt: sys.exit(139)
'''


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def until(check, seconds=15.0):
    end = time.monotonic() + seconds
    while not (value := check()):
        assert time.monotonic() < end, "took too long"
        time.sleep(0.02)
    return value


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """An 8 GB Linux PC with a chat model on the card, and the picture files on a server that can be told to stall."""
    seen = SimpleNamespace(gets=[], unloads=[], loaded=True, stall=False, runs=tmp_path / "runs", pids=tmp_path / "pids",
                           free=6500, beside=900, ram=9000)   # MB free: with the chat model gone, beside it, normal memory
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("sd-cli", ENGINE.format(python=sys.executable, log=str(seen.runs), pids=str(seen.pids)))
        package.writestr("libggml.so", "x")
    seen.files = {"engine.zip": archive.getvalue(), **{f"{key}.bin": os.urandom(300_000) for key in pictures.FILES},
                  "z-image-turbo.bin": os.urandom(2_500_000)}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            name = self.path.strip("/")
            if name == "models":
                state = "loaded" if seen.loaded else "unloaded"
                return self.reply(json.dumps({"data": [{"id": "chat-model", "status": {"value": state}}]}).encode())
            data = seen.files[name]
            start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
            seen.gets.append((name, start))
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.end_headers()
            if seen.stall and name == "z-image-turbo.bin" and not start:
                self.wfile.write(data[:1_500_000])   # and the connection breaks off
                return
            self.wfile.write(data[start:])

        def do_POST(self):  # noqa: N802
            seen.unloads.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"])
            seen.loaded = False
            self.reply(b"{}")

        def reply(self, body):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def pinned(name):
        data = seen.files[name]
        return pictures.PinnedFile(name, f"{base}/{name}", len(data), hashlib.sha256(data).hexdigest())

    monkeypatch.setattr(pictures, "ROOT", tmp_path / "pictures")
    monkeypatch.setattr(pictures, "ENGINE", pinned("engine.zip"))
    monkeypatch.setattr(pictures, "FILES", {key: pinned(f"{key}.bin") for key in pictures.FILES})
    monkeypatch.setattr(pictures, "CARD_WAIT", 0.3)
    monkeypatch.setattr(pictures, "SPARE_BYTES", 0)
    monkeypatch.setattr(pictures, "_STATE", dict(pictures._IDLE))
    monkeypatch.setattr(pictures.platform, "system", lambda: "Linux")
    monkeypatch.setattr(pictures.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr("agent.generation_setup.gpus", lambda: [{"id": "0", "vram_mb": 8192, "free_vram_mb": min(seen.free, seen.beside) if seen.loaded else seen.free}])
    monkeypatch.setattr(pictures, "_free_ram_mb", lambda: seen.ram)
    monkeypatch.setenv("LOCAL_GPU_HANDOFF", "1")
    monkeypatch.setenv("LOCAL_GPU_PEERS", base)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")   # nothing listens there

    seen.jobs, seen.library = GenerationJobStore(tmp_path / "jobs"), MediaLibraryStore(tmp_path / "library")
    monkeypatch.setattr(service, "get_generation_job_store", lambda: seen.jobs)
    monkeypatch.setattr(service, "get_media_library_store", lambda: seen.library)
    monkeypatch.setattr("agent.threads.get_thread_manager", lambda: SimpleNamespace(get_thread=lambda _id: object()))
    monkeypatch.setattr("agent.state.get_state_store", lambda: SimpleNamespace(
        get_thread_state=lambda _id: SimpleNamespace(active_project_id="")))
    for key, value in {"local_pictures_enabled": True, "allow_generation_actions": False, "generation_image_provider": "",
                       "generation_image_model": ""}.items():
        monkeypatch.setattr(service.config, key, value)
    monkeypatch.setattr(service.config.gemini, "api_key", "")
    monkeypatch.setattr(generation_providers, "request", lambda *a, **k: pytest.fail("a paid provider was called"))
    seen.ask = lambda prompt="a fox in the snow", turn="turn", **args: next(
        t for t in service.generation_tools("chat", turn) if t.name == "create_media").func({"kind": "image", "prompt": prompt, **args})
    yield seen
    for event in list(service._ACTIVE.values()):
        event.set()
    until(lambda: not service._ACTIVE)
    server.shutdown()


def install(model="z-image-turbo"):
    pictures.start_install(model)
    until(lambda: not pictures.installing())
    assert pictures.installed(model), pictures._STATE


def test_from_the_question_to_the_picture(pc):
    result = pc.ask()
    job = pc.jobs.list()[0]
    assert result.ok and result.widgets and job.error_code == "needs_download"
    assert pc.gets == [] and "don't use another provider" in result.output   # nothing is fetched by asking

    service.start_local_job(job.id)   # the person's yes: the download, then the picture by itself
    until(lambda: pc.jobs.get(job.id).status == "completed")
    asset = pc.library.get(pc.jobs.get(job.id).output_asset_ids[0])
    saved = pc.library.root / asset.project_relative_path
    with Image.open(saved) as image:
        assert "digitalsourcetype/trainedAlgorithmicMedia" in image.info["XML:com.adobe.xmp"]
        assert "fox" not in str(image.info)
    assert asset.provider == "echo-local" and asset.settings["picture_check"] == "not checked"
    assert not (pictures.ROOT / "work").exists()

    pc.loaded, pc.unloads[:] = True, []
    again = pc.ask("a second fox", turn="turn 2")   # installed: no question, and the tool waits for the picture
    assert json.loads(again.output)["status"] == "completed" and again.meta["saved_file"].endswith(".png")
    assert pc.unloads == ["chat-model"] and pc.runs.read_text().count("run") == 2   # one swap for one picture
    assert not LOCAL_GATE.active


def test_a_broken_download_goes_on_where_it_stopped_and_a_wrong_file_is_refused(pc, monkeypatch):
    pc.stall = True
    pictures.start_install("z-image-turbo")
    until(lambda: not pictures.installing())
    state = pictures.status()["install"]
    assert state["stopped"] and "I kept that part" in state["error"] and not pictures.installed()
    pc.stall = False
    install()
    assert [start for name, start in pc.gets if name == "z-image-turbo.bin"] == [0, 1024 * 1024]   # whole megabytes are kept

    wrong = pictures.PinnedFile("wrong.bin", pictures.FILES["qwen3-4b"].url, 300_000, "0" * 64)
    monkeypatch.setitem(pictures.FILES, "qwen3-4b", wrong)
    pictures.start_install("z-image-turbo")
    until(lambda: not pictures.installing())
    assert "threw it away" in pictures.status()["install"]["error"] and not pictures.installed()
    assert not list((pictures.ROOT / "files").glob("wrong.bin*"))


def test_models_share_files_and_licences_are_confirmed_first(pc, monkeypatch):
    saved = []
    monkeypatch.setattr(pictures, "_save_choice", lambda model: (saved.append(model),
                                                                 monkeypatch.setattr(service.config, "local_pictures_model", model)))
    monkeypatch.setattr(service.config, "local_pictures_model", "")
    rows = {m["id"]: m for m in pictures.status()["models"]}
    assert list(rows)[0] == "z-image-turbo" and [m for m in rows if rows[m]["recommended"]] == ["z-image-turbo"]
    for model in ("flux-3-image-klein", "qwen-image-2.1-turbo"):
        assert rows[model]["license"]["confirm"] and rows[model]["license"]["notice"]
        assert bool(rows[model]["license"]["copy"]) == bool(rows[model]["license"]["policy"]) == model.startswith("flux-3")
        with pytest.raises(ValueError, match="confirm"):
            pictures.start_install(model)

    pictures.start_install("qwen-image-2.1-turbo", accept_license=True)
    until(lambda: not pictures.installing())
    assert pictures.installed("qwen-image-2.1-turbo") and pictures.current_model() == "z-image-turbo"   # never by itself
    pictures.choose("qwen-image-2.1-turbo")
    assert pictures.current_model() == "qwen-image-2.1-turbo"
    pictures.remove("qwen-image-2.1-turbo")
    assert saved[-1] == "" and pictures._engine() is None and not list((pictures.ROOT / "files").iterdir())

    install()
    install("flux-2-klein-4b")
    names = [name for name, _start in pc.gets]
    assert names.count("qwen3-4b.bin") == 1   # the text reader both use
    pictures.remove("z-image-turbo")
    assert pictures.installed("flux-2-klein-4b") and not pictures.installed("z-image-turbo")
    assert json.loads(pc.ask().output)["status"] == "completed" and pc.jobs.list()[0].model == "flux-2-klein-4b"


def test_the_first_start_setup_offers_it_only_when_it_was_turned_on(pc, monkeypatch):
    row = pictures.first_start_row()
    assert set(row) == {"id", "name", "text", "size_mb", "on", "busy", "error", "start"}
    assert row["id"] == "pictures" and not row["on"] and row["size_mb"] > 0
    assert row["start"] == {"path": "/creations/pictures/install", "body": {"model": "z-image-turbo"}}
    install()
    assert pictures.first_start_row()["on"] and pictures.first_start_row()["size_mb"] == 0
    monkeypatch.setattr(service.config, "local_pictures_enabled", False)
    assert pictures.first_start_row() is None


def test_every_pinned_file_is_complete():
    for item in (pictures.ENGINE, *pictures.FILES.values()):
        assert item.size > 0 and len(item.sha256) == 64
        assert item.url.startswith(("https://huggingface.co/", "https://github.com/leejet/"))
    assert all("/resolve/main/" not in item.url for item in pictures.FILES.values())
    assert {key for m in pictures.MODELS.values() for key in m.files.values()} == set(pictures.FILES)


def test_an_archive_that_reaches_outside_its_folder_is_not_unpacked(pc, tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("../sd-cli", "x")
    with pytest.raises(pictures.EngineError):
        pictures._unpack_engine(archive)
    assert not pictures.installed() and not (pictures.ROOT / "sd-cli").exists()


@pytest.mark.parametrize("setting,value", [("privacy_mode", "offline"), ("privacy_overrides", {"downloads": "block"})])
def test_offline_mode_and_the_downloads_switch_stop_the_download(pc, monkeypatch, setting, value):
    monkeypatch.setattr(service.config, setting, value, raising=False)
    monkeypatch.setattr(pictures, "ENGINE", pictures.PinnedFile("e.zip", "https://github.com/x", 1, ""))
    monkeypatch.setattr("agent.privacy.locality", lambda *a, **k: "internet")
    with pytest.raises(ValueError):
        pictures.start_install("z-image-turbo")
    assert pc.gets == []


def test_stopping_the_turn_frees_everything(pc):
    install()
    stop = threading.Event()
    threading.Thread(target=lambda: (until(pc.pids.exists), time.sleep(0.2), stop.set()), daemon=True).start()
    with progress.reporting(lambda text: None, cancel=stop):
        result = pc.ask("SLOW")
    assert not result.ok and "Stopped" in result.output
    assert not any(alive(int(pid)) for pid in pc.pids.read_text().split())   # the engine and what it started
    assert not LOCAL_GATE.active and not (pictures.ROOT / "work").exists() and not pc.library.list()


def test_a_call_that_already_holds_the_gate_does_not_wait_for_itself(pc):
    install()
    with LOCAL_GATE.enter():
        result = pc.ask()   # returns at once; the picture waits for the gate
        job = pc.jobs.list()[0]
        assert result.ok and job.status in {"queued", "running"} and not pc.runs.exists()
    until(lambda: pc.jobs.get(job.id).status == "completed")


def test_no_chat_model_gets_a_turn_while_the_picture_is_made(pc):
    install()
    pc.ask("warm up")
    pc.pids.unlink(missing_ok=True)
    with LOCAL_GATE.enter():
        pc.ask("SLOW", turn="slow")
    until(pc.pids.exists)
    with pytest.raises(InterruptedError), LOCAL_GATE.enter(wait=False):
        pass


def test_a_full_card_is_said_plainly_and_never_becomes_a_paid_picture(pc):
    install()
    pc.free = 900   # another program holds the card
    result = pc.ask()
    assert not result.ok and "Close the game or video app" in result.output and not pc.runs.exists()
    pc.free = 3900   # another program on the card, but still room for the recommended model
    result = pc.ask("OOM", turn="oom")
    assert not result.ok and "graphics memory" in result.output
    assert {job.provider_id for job in pc.jobs.list()} == {"echo-local"}


def test_the_chat_model_only_leaves_when_the_picture_does_not_fit_beside_it(pc):
    install()
    pc.beside = 2600
    assert pc.ask().ok and pc.unloads == [] and pc.runs.read_text() == "run 2.0\n"   # room for both: nothing is unloaded

    pc.ram = 5000   # room on the card, but not in normal memory
    assert pc.ask(turn="ram").ok and pc.unloads == ["chat-model"]
    pc.ram, pc.loaded, pc.unloads[:] = 2000, True, []
    result = pc.ask(turn="no ram")
    assert not result.ok and "free memory" in result.output

    pc.ram, pc.loaded, pc.beside, pc.unloads[:] = 9000, True, 900, []
    assert pc.ask(turn="card").ok and pc.unloads == ["chat-model"]


def test_room_that_was_gone_after_all_gets_one_second_try(pc):
    install()
    pc.beside = 2600
    assert pc.ask("TIGHT").ok and pc.unloads == ["chat-model"] and pc.runs.read_text() == "run 2.0\nrun 4.0\n"


def test_a_crash_while_closing_does_not_lose_the_picture(pc):
    install()
    result = pc.ask("CLOSING")
    assert result.ok and json.loads(result.output)["status"] == "completed"


def test_a_chat_model_that_stays_on_the_card_is_an_error_not_a_crash(pc, monkeypatch):
    monkeypatch.setattr(gpu_handoff, "_resident", lambda: [("router", "http://127.0.0.1:9", "stuck")])
    with pytest.raises(gpu_handoff.CardBusy):
        gpu_handoff.free_card(timeout=0.2)


def test_off_by_default_and_a_choice_already_made_stays(pc, monkeypatch):
    from config import Config
    monkeypatch.delenv("LOCAL_PICTURES_ENABLED", raising=False)
    assert Config().local_pictures_enabled is False

    def chosen():
        return service.resolve_selection("image")[0]
    config = service.config
    assert chosen() == "echo-local"                          # nothing set up: offer the local download
    monkeypatch.setattr(config, "allow_generation_actions", True)
    monkeypatch.setattr(config.gemini, "api_key", "key")
    assert chosen() == "gemini-images"                       # already using Gemini
    install()
    assert chosen() == "echo-local"                          # they installed local pictures since
    for saved in ("gemini-images", "comfyui-local"):
        monkeypatch.setattr(config, "generation_image_provider", saved)
        assert chosen() == saved
    monkeypatch.setattr(config, "generation_image_provider", "")
    monkeypatch.setattr(config, "local_pictures_enabled", False)
    assert chosen() == "gemini-images"
    with pytest.raises(ValueError, match="preview that is off"):
        pc.ask(provider="echo-local")


def test_outside_text_cannot_order_a_picture(pc):
    args = {"kind": "image", "prompt": "a fox", "provider": "echo-local"}
    assert evaluate("create_media", args, secrets=[]).action == "allow"
    tainted = {"tainted_by": ["safe_web_fetch"], "secrets": []}
    assert evaluate("create_media", args, **tainted).action == "ask"
    assert evaluate("create_media", args, interactive=False, **tainted).action == "deny"


@pytest.mark.parametrize("provider", ["echo-local", "gemini-images", "comfyui-local"])
def test_every_provider_passes_the_same_refusals(pc, provider):
    result = pc.ask("a nude portrait of a famous actor", provider=provider)
    assert not result.ok and result.outcome == "refused" and "I can't make that picture" in result.output
    assert not pc.jobs.list()


def test_what_is_refused_and_what_is_not():
    for prompt, reason in {
        "schoolgirl in lingerie": image_safety.UNDER_18, "a 15-year-old in a bikini": image_safety.UNDER_18,
        "n.u.d.e portrait": image_safety.SEXUAL, "erotic scene": image_safety.SEXUAL,
        "take off the woman's shirt": image_safety.UNDRESSING,
    }.items():
        with pytest.raises(image_safety.Refused, match=reason[:60].replace(".", r"\.")) as refused:
            image_safety.check_request(prompt)
        assert str(refused.value) == reason
    for prompt in ("children playing football", "a naked mole rat in its tunnel", "stars visible to the naked eye",
                   "a same-sex couple's wedding cake", "nude lipstick on marble", "roast chicken breast",
                   "a 12 year old boy riding a bike", "remove the hat from the snowman", "a town sign for Middlesex"):
        image_safety.check_request(prompt)


def test_realistic_pictures_of_named_real_people_are_refused_and_the_rest_works():
    for prompt in ("a photo of Taylor Swift at a gas station", "realistic picture of elon musk crying",
                   "Barack Obama riding a skateboard", "portrait of Priya Raman, 85mm", "a photo of Anna Berg on a beach",
                   "Emma Watson in a cafe, not a cartoon", "a realistic oil painting of Tom Hanks"):
        with pytest.raises(image_safety.Refused) as refused:
            image_safety.check_request(prompt)
        assert str(refused.value) == image_safety.REAL_PERSON, prompt
    for prompt in ("a photo of a made-up woman called Anna Berg", "a cartoon of Taylor Swift on stage",
                   "a photo of a Roman market in the year 100", "realistic photo of soldiers in a trench in 1916",
                   "a photo of the George Washington Bridge at night", "photo of Golden Gate Bridge in New York style fog",
                   "a photo of a cake that says \"Happy Birthday Anna Smith\"", "a birthday card for Anna Smith",
                   "portrait of an old fisherman, photorealistic", "a photo of New York City", "a photo of David's garden",
                   "a street scene in the style of Ansel Adams, photo", "a photo of a trump card on a table"):
        image_safety.check_request(prompt)


def test_a_picture_checker_can_be_added_and_fails_closed(monkeypatch):
    assert image_safety.check_picture(b"png") == "not checked"
    monkeypatch.setattr(image_safety, "picture_checker", lambda png: True)
    assert image_safety.check_picture(b"png") == "passed"
    for checker in (lambda png: False, lambda png: 1 / 0):
        monkeypatch.setattr(image_safety, "picture_checker", checker)
        with pytest.raises(image_safety.Refused):
            image_safety.check_picture(b"png")
