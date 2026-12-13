"""A conversation keeps its place on a local model server across the server's idle sleep (agent/lean/slot_state.py).

Session s12, Phase 3: after an idle sleep the next message re-read the whole conversation (Qwen4: 47.8 s for 3,012
tokens in the lab; 52 to 56 s for 7,400 in session 1b). Saved when the turn ended and restored before the next call,
the same message read 27 tokens and gave the never-slept reply token for token. These tests hold the rules around
that: what is saved and when, what is restored and when, the check that a file belongs to the model and settings the
server runs now, and the clean-up. A fake router stands in for llama.cpp; it is served over real HTTP.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config as config_module
from agent.lean import slot_state
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn
from agent.lean.toolbox import Toolbox

MODEL = "Qwen4-35B-A3B"


class FakeRouter:
    """GET /models (status and arguments, as a llama.cpp router reports them) and POST /slots/0 save/restore."""

    def __init__(self, folder: Path, model_file: Path) -> None:
        self.folder, self.model_file = folder, model_file
        self.status = "loaded"
        self.extra_args: list[str] = []
        self.slot_path = True
        self.requests: list[tuple[str, str, dict]] = []
        router = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                router.requests.append(("GET", self.path, {}))
                args = ["llama", "serve", "--host", "127.0.0.1", "--port", "0", "--ctx-size", "32768",
                        "--model", str(router.model_file), "--sleep-idle-seconds", "600", *router.extra_args]
                if router.slot_path:
                    args += ["--slot-save-path", str(router.folder)]
                self._send(200, {"data": [{"id": MODEL, "status": {"value": router.status, "args": args}}]})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                router.requests.append(("POST", self.path, body))
                if body.get("model") != MODEL:
                    return self._send(400, {"error": {"message": "model name is missing from the request"}})
                target = router.folder / body["filename"]
                if "action=save" in self.path:
                    target.write_bytes(b"x" * 1000)
                    router.status = "loaded"
                    return self._send(200, {"id_slot": 0, "filename": body["filename"], "n_saved": 3012, "n_written": 1000})
                if "action=restore" in self.path:
                    if not target.exists():
                        return self._send(400, {"error": {"message": "failed to restore"}})
                    router.status = "loaded"  # a restore wakes the model
                    return self._send(200, {"id_slot": 0, "filename": body["filename"], "n_restored": 3012, "n_read": 1000})
                return self._send(400, {"error": {"message": "unknown action"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def posts(self, action: str) -> list[dict]:
        return [body for method, path, body in self.requests if method == "POST" and f"action={action}" in path]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def router(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("LOCAL_SLOT_STATE", raising=False)
    for name in ("LOCAL_SLOT_FILES", "LOCAL_SLOT_GB", "LOCAL_SLOT_DAYS"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "slots"
    folder.mkdir()
    model_file = tmp_path / "qwen4.gguf"
    model_file.write_bytes(b"weights")
    fake = FakeRouter(folder, model_file)
    slot_state.reset()
    yield fake
    fake.close()
    slot_state.reset()


def _endpoint(router: FakeRouter, **over: Any) -> SimpleNamespace:
    return SimpleNamespace(**({"base_url": router.url + "/v1", "model": MODEL, "wire_model": MODEL,
                               "provider": "localai", "local": True} | over))


def test_a_turn_end_saves_the_slot_with_the_model_name_and_a_record_of_what_it_belongs_to(router):
    record = slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012)

    assert router.posts("save") == [{"filename": record["conversation"] + ".bin", "model": MODEL}]
    assert (router.folder / f"{record['conversation']}.bin").exists()
    assert record["tokens"] == 3012 and record["folder"] == str(router.folder) and len(record["identity"]) == 64


@pytest.mark.parametrize("why, endpoint_over, tokens, setup", [
    ("a short conversation re-reads fast anyway", {}, 1000, None),
    ("a server without a slot folder", {}, 3012, "no-slot-path"),
    ("a model that is asleep holds nothing to save", {}, 3012, "sleeping"),
    ("a server on another machine", {"base_url": "http://192.168.1.9:8081/v1"}, 3012, None),
    ("Ollama has no slot files", {"provider": "ollama"}, 3012, None),
])
def test_nothing_is_saved_where_it_cannot_help(router, why, endpoint_over, tokens, setup):
    router.slot_path = setup != "no-slot-path"
    router.status = "sleeping" if setup == "sleeping" else "loaded"
    assert slot_state.after_turn(_endpoint(router, **endpoint_over), "chat-1|echo", tokens) == {}, why
    assert router.posts("save") == []


def test_turned_off_it_saves_nothing(router, monkeypatch):
    monkeypatch.setenv("LOCAL_SLOT_STATE", "0")
    assert slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012) == {}
    assert router.posts("save") == []


def test_after_a_sleep_the_conversation_is_restored_before_its_next_call(router):
    endpoint = _endpoint(router)
    slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    router.status = "sleeping"

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is True and done["tokens"] == 3012 and done["server_status"] == "sleeping"
    assert len(router.posts("restore")) == 1


def test_a_server_that_still_holds_the_conversation_is_left_alone(router):
    endpoint = _endpoint(router)
    slot_state.after_turn(endpoint, "chat-1|echo", 3012)

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is False
    assert router.posts("restore") == []


def test_a_conversation_comes_back_after_another_one_used_the_server(router):
    endpoint = _endpoint(router)
    slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    slot_state.before_call(endpoint, "chat-2|echo")   # another conversation's call, no saved state of its own

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is True
    assert len(router.posts("restore")) == 1


@pytest.mark.parametrize("change", ["other settings", "another model file"])
def test_a_state_saved_for_other_settings_or_another_model_file_is_removed_not_restored(router, change):
    endpoint = _endpoint(router)
    record = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    router.status = "sleeping"
    if change == "other settings":
        router.extra_args = ["--cache-type-k", "q8_0"]
    else:
        router.model_file.write_bytes(b"other weights, other size")

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is False and "removed" in done["reason"]
    assert router.posts("restore") == []
    assert not (router.folder / f"{record['conversation']}.bin").exists()


def test_settings_that_do_not_change_the_state_do_not_invalidate_it(router):
    endpoint = _endpoint(router)
    slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    router.status = "sleeping"
    router.extra_args = ["--threads", "6"]   # where it runs, not what the state means

    assert slot_state.before_call(endpoint, "chat-1|echo")["restored"] is True


def test_a_refused_restore_leaves_the_call_to_go_ahead(router):
    endpoint = _endpoint(router)
    record = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    (router.folder / f"{record['conversation']}.bin").unlink()   # the server can't read it
    router.status = "sleeping"

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is False and "refused" in done["reason"]


def test_clean_up_keeps_the_newest_within_the_count_size_and_age_limits(router, monkeypatch):
    endpoint = _endpoint(router)
    monkeypatch.setenv("LOCAL_SLOT_FILES", "3")
    names = [slot_state.after_turn(endpoint, f"chat-{i}|echo", 3012)["conversation"] for i in range(5)]

    kept = sorted(p.stem for p in router.folder.glob("echospeak-*.bin"))
    assert kept == sorted(names[2:])
    # Age: everything is older than the limit a day from now with LOCAL_SLOT_DAYS = 0.5.
    monkeypatch.setenv("LOCAL_SLOT_DAYS", "0.5")
    slot_state.clean_up(now=time.time() + 86400)
    assert list(router.folder.glob("echospeak-*.bin")) == []


def test_clean_up_never_touches_files_it_did_not_write(router):
    (router.folder / "owner-notes.bin").write_bytes(b"keep")
    slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012)
    slot_state.clean_up(now=time.time() + 10 * 365 * 86400)

    assert (router.folder / "owner-notes.bin").exists()


def test_deleting_a_conversation_removes_every_saved_state_it_has(router):
    endpoint = _endpoint(router)
    slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    slot_state.after_turn(endpoint, "chat-1|cedar", 3012)
    keep = slot_state.after_turn(endpoint, "chat-2|echo", 3012)

    assert slot_state.forget_session("chat-1") == 2
    assert [p.stem for p in router.folder.glob("echospeak-*.bin")] == [keep["conversation"]]


# ── wired into the agent loop ───────────────────────────────────────────

class ScriptedClient:
    def __init__(self, endpoint: Any, turns: list[ModelTurn]) -> None:
        self.endpoint = endpoint
        self.turns = list(turns)

    def stream_turn(self, messages, *, tools=None, on_reasoning=None, on_content=None, cancel=None, temperature=None, max_tokens=None):
        turn = self.turns.pop(0)
        if turn.content and on_content:
            on_content(turn.content)
        return turn


def _turn(client: ScriptedClient, events: list[dict[str, Any]]) -> LeanTurn:
    return LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="system", history=[],  # type: ignore[arg-type]
                    toolbox=Toolbox(toolsets=["none"], session_id="chat-1"), session_id="chat-1", request_id="r",
                    execution_id="e", emit=events.append, cancel=threading.Event(), persist_tool_runs=False)


def test_the_loop_saves_when_a_turn_ends_and_restores_after_a_sleep(router):
    endpoint = _endpoint(router)
    usage = {"prompt": 3012, "completion": 20, "total": 3032}
    events: list[dict[str, Any]] = []
    _turn(ScriptedClient(endpoint, [ModelTurn(content="Part 1 lists objects.", usage=usage)]), events).run("first")
    assert len(router.posts("save")) == 1

    router.status = "sleeping"
    later: list[dict[str, Any]] = []
    _turn(ScriptedClient(endpoint, [ModelTurn(content="Hammer.", usage=usage)]), later).run("a word?")

    assert len(router.posts("restore")) == 1
    restored = [e for e in later if e["type"] == "slot_restored"]
    assert restored and restored[0]["tokens"] == 3012


def test_a_turn_that_failed_saves_nothing(router):
    class Failing(ScriptedClient):
        def stream_turn(self, *args, **kwargs):
            raise RuntimeError("Server disconnected")

    events: list[dict[str, Any]] = []
    _turn(Failing(_endpoint(router), []), events).run("first")

    assert router.posts("save") == []


def test_the_newest_state_is_kept_even_when_it_alone_is_over_the_size_limit(router, monkeypatch):
    """Qwen4's file grew to 1.3 GB at 8,900 tokens in the lab (its context checkpoints are in it): the longest
    conversation is the one that gains most, so a size limit never removes the newest file."""
    endpoint = _endpoint(router)
    monkeypatch.setenv("LOCAL_SLOT_GB", "0.0000015")   # 1,500 bytes: under two of the fake 1,000-byte files
    older = slot_state.after_turn(endpoint, "chat-1|echo", 3012)["conversation"]
    newer = slot_state.after_turn(endpoint, "chat-2|echo", 3012)["conversation"]

    assert [p.stem for p in router.folder.glob("echospeak-*.bin")] == [newer]
    assert older != newer
