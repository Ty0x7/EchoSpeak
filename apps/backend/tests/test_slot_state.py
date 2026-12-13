"""A conversation keeps its place on a local model server across the server's idle sleep (agent/lean/slot_state.py).

Session s12, Phase 3: after an idle sleep the next message re-read the whole conversation (Qwen4: 47.8 s for 3,012
tokens in the lab; 52 to 56 s for 7,400 in session 1b). Saved when the turn ended and restored before the next call,
the same message read 27 tokens and gave the never-slept reply token for token. These tests hold the rules around
that: what is saved and when, what is restored and when, the check that a file belongs to the model and settings the
server runs now, and the clean-up. A fake router stands in for llama.cpp; it is served over real HTTP.
"""
from __future__ import annotations

import json
import os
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
        self.program = "llama"  # args[0] as the router reports it (a real router gives the absolute path)
        self.extra_args: list[str] = []
        self.parallel: str | None = "1"  # a router renders the preset's "parallel = 1" as --parallel 1
        self.restore_status: int | None = None  # answer restores with this error code instead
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
                args = [router.program, "serve", "--host", "127.0.0.1", "--port", "0", "--ctx-size", "32768",
                        "--model", str(router.model_file), "--sleep-idle-seconds", "600",
                        *(["--parallel", router.parallel] if router.parallel is not None else []), *router.extra_args]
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
                    if router.restore_status is not None:
                        return self._send(router.restore_status, {"error": {"message": "loading model"}})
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


# ── review of 627fc53 (session s12): the cases an independent reviewer found uncovered ──────────────────────────

def test_a_save_is_skipped_when_another_conversations_call_went_to_the_server_since(router):
    """Finding 1: A's last call, then B's call, then A's turn-end save would store B's tokens under A's name."""
    endpoint = _endpoint(router)
    slot_state.before_call(endpoint, "chat-A|echo")
    slot_state.before_call(endpoint, "chat-B|echo")

    assert slot_state.after_turn(endpoint, "chat-A|echo", 3012) == {}
    assert router.posts("save") == []


def test_a_save_is_skipped_when_the_slot_holds_a_much_shorter_prompt(router, monkeypatch):
    """A direct call (a title, a summary) that used slot 0 after the turn's last call leaves a short prompt there."""
    endpoint = _endpoint(router)
    monkeypatch.setattr(slot_state, "_slot_tokens", lambda endpoint: 400)

    assert slot_state.after_turn(endpoint, "chat-1|echo", 3012) == {}
    assert router.posts("save") == []


@pytest.mark.parametrize("change", ["program", "library", "split part", "extra file"])
def test_the_state_belongs_to_the_server_program_its_libraries_and_every_file_it_reads(router, tmp_path, change):
    """Finding 2: a llama.cpp upgrade keeps the arguments, and a state from the old build would be read without an
    error when the cache shape matches. So would a changed second model part or a changed KV bias file."""
    program = tmp_path / "bin" / "llama"
    program.parent.mkdir()
    program.write_bytes(b"build 1")
    library = program.parent / "libggml-cuda.so"
    library.write_bytes(b"cuda 1")
    parts = [tmp_path / f"q4-0000{i}-of-00002.gguf" for i in (1, 2)]
    for part in parts:
        part.write_bytes(b"weights")
    bias = tmp_path / "kv-bias.gguf"
    bias.write_bytes(b"bias 1")
    router.program, router.model_file = str(program), parts[0]
    router.extra_args = ["--kv-mean-center", str(bias)]
    endpoint = _endpoint(router)
    record = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    assert record
    target = {"program": program, "library": library, "split part": parts[1], "extra file": bias}[change]
    time.sleep(0.01)
    target.write_bytes(b"changed!")
    router.status = "sleeping"

    done = slot_state.before_call(endpoint, "chat-1|echo")

    assert done["restored"] is False and "another model or other settings" in done["reason"]
    assert router.posts("restore") == []
    assert not (router.folder / f"{record['conversation']}.bin").exists()


def test_nothing_is_saved_when_the_model_file_cannot_be_read(router):
    router.model_file.unlink()

    assert slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012) == {}
    assert router.posts("save") == []


def test_a_server_with_more_than_one_slot_is_left_alone_unless_the_conversation_is_pinned(router):
    """Note 7: with several slots, slot 0 may hold another conversation."""
    router.extra_args = ["--parallel", "2"]
    endpoint = _endpoint(router)

    assert slot_state.after_turn(endpoint, "chat-1|echo", 3012) == {}
    assert slot_state.after_turn(endpoint, "chat-1|echo", 3012, pinned=True)


def test_a_saved_state_is_readable_by_its_owner_only(router):
    """Note 9: a conversation's state on disk."""
    record = slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012)

    assert (router.folder / f"{record['conversation']}.bin").stat().st_mode & 0o777 == 0o600


def test_a_state_whose_record_cannot_be_written_is_removed(router, monkeypatch, tmp_path):
    """Finding 5: a state file without a record would never be cleaned up."""
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setattr(slot_state, "_records_dir", lambda: blocker / "slot_state")

    assert slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012) == {}
    assert list(router.folder.glob("echospeak-*.bin")) == []


def test_clean_up_also_runs_when_nothing_is_saved_and_removes_old_unrecorded_states(router, monkeypatch):
    """Finding 5: the age limit is applied by a call, not only by the next save; a state this module named but has
    no record for is removed once it is older than the limit."""
    endpoint = _endpoint(router)
    old = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    orphan = router.folder / ("echospeak-" + "a" * 24 + ".bin")
    orphan.write_bytes(b"x")
    week_ago = time.time() - 8 * 86400
    import os
    os.utime(orphan, (week_ago, week_ago))
    record = slot_state._record_path("chat-1|echo")
    data = json.loads(record.read_text())
    data["saved_at"] = week_ago
    record.write_text(json.dumps(data))
    slot_state.reset()  # as after a restart: the throttle lets the first call clean up

    slot_state.before_call(endpoint, "chat-2|echo")

    assert not orphan.exists()
    assert not (router.folder / f"{old['conversation']}.bin").exists() and not record.exists()


def test_a_refused_restore_removes_the_file_so_it_is_not_tried_again(router):
    """Note 6: a truncated or foreign file was retried on every trigger."""
    endpoint = _endpoint(router)
    record = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    (router.folder / f"{record['conversation']}.bin").write_bytes(b"")  # truncated: the fake refuses only missing
    (router.folder / f"{record['conversation']}.bin").unlink()
    router.status = "sleeping"

    slot_state.before_call(endpoint, "chat-1|echo")

    assert not slot_state._record_path("chat-1|echo").exists()
    assert slot_state.before_call(endpoint, "chat-1|echo") == {}  # nothing left to try


def test_forget_takes_the_file_name_from_the_record_file_not_its_contents(router):
    """Note 9: a record's contents name a folder; the file name always comes from the record's own name."""
    endpoint = _endpoint(router)
    record = slot_state.after_turn(endpoint, "chat-1|echo", 3012)
    path = slot_state._record_path("chat-1|echo")
    data = json.loads(path.read_text())
    bystander = router.folder / "echospeak-bystander.bin"
    bystander.write_bytes(b"keep")
    data["conversation"] = "echospeak-bystander"
    path.write_text(json.dumps(data))

    assert slot_state.forget_session("chat-1") == 1
    assert bystander.exists() and not (router.folder / f"{record['conversation']}.bin").exists()


def _worker(client: ScriptedClient, events: list[dict[str, Any]]) -> LeanTurn:
    return LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="system", history=[],  # type: ignore[arg-type]
                    toolbox=Toolbox(toolsets=["none"], session_id="chat-1"), session_id="chat-1", request_id="r",
                    execution_id="e", emit=events.append, cancel=threading.Event(), persist_tool_runs=False,
                    interactive=False)


def test_a_swarm_worker_neither_saves_nor_restores(router):
    """Finding 3: workers share their lead's session and persona, so each would overwrite the lead's file."""
    endpoint = _endpoint(router)
    usage = {"prompt": 3012, "completion": 20, "total": 3032}
    _turn(ScriptedClient(endpoint, [ModelTurn(content="Lead.", usage=usage)]), []).run("first")
    router.status = "sleeping"

    _worker(ScriptedClient(endpoint, [ModelTurn(content="Worker.", usage=usage)]), []).run("research this")

    assert len(router.posts("save")) == 1 and router.posts("restore") == []


def test_a_turn_with_nothing_to_save_does_not_wait_for_the_inference_gate(router, monkeypatch):
    """Finding 4: a cloud turn, or a short local one, took the gate at its end to do nothing."""
    import agent.admission as admission
    usage = {"prompt": 500, "completion": 20, "total": 520}
    cloud = _turn(ScriptedClient(_endpoint(router, provider="anthropic", local=False), [ModelTurn(content="Hi.", usage=usage)]), [])
    short = _turn(ScriptedClient(_endpoint(router), [ModelTurn(content="Hi.", usage=usage)]), [])
    cloud.run("hi")
    short.run("hi")
    entered: list[Any] = []
    monkeypatch.setattr(admission, "inference", lambda endpoint, **kwargs: entered.append(endpoint))  # must not run

    for turn in (cloud, short):
        turn._keep_slot(SimpleNamespace(success=True, error=""))

    assert entered == [] and router.posts("save") == []


def test_the_restore_happens_inside_the_gate_and_before_the_model_call(router):
    """Note 8: the loop test only counted restores; this checks their place."""
    import agent.admission as admission
    endpoint = _endpoint(router)
    usage = {"prompt": 3012, "completion": 20, "total": 3032}
    _turn(ScriptedClient(endpoint, [ModelTurn(content="One.", usage=usage)]), []).run("first")
    router.status = "sleeping"
    order: list[str] = []
    real_before = slot_state.before_call

    def before(endpoint, conversation, *args, **kwargs):
        order.append("restore:" + ("in gate" if getattr(admission.LOCAL_GATE.local, "inside", False) else "outside"))
        return real_before(endpoint, conversation, *args, **kwargs)

    class Watching(ScriptedClient):
        def stream_turn(self, *args, **kwargs):
            order.append("model call")
            return super().stream_turn(*args, **kwargs)

    slot_state.before_call = before
    try:
        _turn(Watching(endpoint, [ModelTurn(content="Two.", usage=usage)]), []).run("second")
    finally:
        slot_state.before_call = real_before

    assert order[:2] == ["restore:in gate", "model call"]


# ── review of 0bc7960 ─────────────────────────────────────────────────────


def _saved(router: FakeRouter, conversation: str = "chat-1|echo") -> tuple[dict, Path, Path]:
    record = slot_state.after_turn(_endpoint(router), conversation, 3012)
    assert record
    return record, router.folder / (record["conversation"] + ".bin"), slot_state._record_path(conversation)


def test_the_gpu_is_handed_to_the_server_before_the_restore_wakes_its_model(router, monkeypatch):
    """Finding 1: the restore loaded the model while Ollama or the other router could still hold the card."""
    from agent.lean import gpu_handoff
    _saved(router)
    router.status = "unloaded"
    order: list[str] = []
    monkeypatch.setattr(gpu_handoff, "before_call", lambda endpoint: order.append("handoff") or [])
    seen = len(router.requests)

    done = slot_state.before_call(_endpoint(router), "chat-1|echo")

    order += ["restore" for method, path, _ in router.requests[seen:] if method == "POST" and "action=restore" in path]
    assert done["restored"] is True and order == ["handoff", "restore"]


@pytest.mark.parametrize("failure", ["server error", "timeout"])
def test_a_restore_that_fails_for_a_passing_reason_keeps_the_file(router, monkeypatch, failure):
    """Finding 2: a timeout, or a 5xx from a server still loading, deleted a good saved state."""
    _, state_file, record_file = _saved(router)
    router.status = "sleeping"
    if failure == "server error":
        router.restore_status = 503
    else:
        real_post = slot_state._post
        monkeypatch.setattr(slot_state, "_post", lambda endpoint, action, filename, timeout: (_ for _ in ()).throw(
            TimeoutError("timed out")) if action == "restore" else real_post(endpoint, action, filename, timeout))

    done = slot_state.before_call(_endpoint(router), "chat-1|echo")

    assert done["restored"] is False and done["reason"].endswith("kept")
    assert state_file.exists() and record_file.exists()


def test_a_save_that_fails_leaves_neither_a_file_nor_a_stale_record(router, monkeypatch):
    """A save that times out may have half overwritten the last good file: neither may stay behind."""
    _, state_file, record_file = _saved(router)

    def half_written(endpoint, action, filename, timeout):
        (router.folder / filename).write_bytes(b"x" * 10)
        raise TimeoutError("timed out")

    monkeypatch.setattr(slot_state, "_post", half_written)

    assert slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012) == {}
    assert not state_file.exists() and not record_file.exists()


def test_the_servers_own_output_files_do_not_change_the_identity(router, tmp_path):
    """A log file grows on every call: counting it made every saved state look foreign."""
    log = tmp_path / "server.log"
    log.write_text("start\n")
    router.extra_args = ["--log-file", str(log)]
    before = slot_state.server_state(_endpoint(router))["identity"]
    log.write_text("start\na request\n")
    os.utime(log, ns=(log.stat().st_atime_ns, log.stat().st_mtime_ns + 10**9))

    assert slot_state.server_state(_endpoint(router))["identity"] == before


def test_a_server_that_does_not_state_its_slot_count_is_left_alone(router):
    """Newer llama.cpp starts several slots when --parallel is missing: unknown is not one."""
    router.parallel = None

    assert slot_state.after_turn(_endpoint(router), "chat-1|echo", 3012) == {}
    assert router.posts("save") == []


def test_the_occasional_clean_up_also_looks_in_the_servers_own_folder(router):
    """With no record left, the clean-up from calls never found the folder, so orphans stayed."""
    orphan = router.folder / "echospeak-0123456789abcdef01234567.bin"
    orphan.write_bytes(b"x")
    old = time.time() - 8 * 86400
    os.utime(orphan, (old, old))
    slot_state._last_clean = 0.0

    slot_state.before_call(_endpoint(router), "chat-2|echo")

    assert not orphan.exists()


def test_a_call_without_a_conversation_stops_the_next_save_and_brings_the_state_back(router):
    """Note on finding 1: a swarm worker's call uses slot 0 too; the lead must not save its tokens as its own."""
    endpoint = _endpoint(router)
    _, state_file, _ = _saved(router, "lead|echo")
    slot_state.before_call(endpoint, "lead|echo")
    slot_state.before_call(endpoint, "")  # a worker's call
    saves = len(router.posts("save"))

    assert slot_state.after_turn(endpoint, "lead|echo", 3012) == {}
    assert len(router.posts("save")) == saves
    assert slot_state.before_call(endpoint, "lead|echo")["restored"] is True



# ── with the Phase 4 side slot ─────────────────────────────────────────────


def test_a_two_slot_server_keeps_the_place_of_the_conversation_pinned_to_slot_0(router, monkeypatch):
    """Phase 4 sends the conversation to slot 0 on a server with a second slot for side calls: saving and restoring
    that slot is right there, although the server has two (slot_state's ``pinned``)."""
    from agent.lean import side_slot

    class Pinnable(ScriptedClient):
        slot = None

    router.extra_args = ["--parallel", "2"]
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: True)
    endpoint = _endpoint(router)
    usage = {"prompt": 3012, "completion": 20, "total": 3032}
    first = Pinnable(endpoint, [ModelTurn(content="One.", usage=usage)])
    _turn(first, []).run("first")
    assert first.slot == side_slot.CONVERSATION_SLOT and len(router.posts("save")) == 1

    router.status = "sleeping"
    later: list[dict[str, Any]] = []
    _turn(Pinnable(endpoint, [ModelTurn(content="Two.", usage=usage)]), later).run("second")

    assert len(router.posts("restore")) == 1 and [e for e in later if e["type"] == "slot_restored"]


def test_a_two_slot_server_is_left_alone_when_the_conversation_is_not_pinned(router, monkeypatch):
    from agent.lean import side_slot

    class Pinnable(ScriptedClient):
        slot = None

    router.extra_args = ["--parallel", "2"]
    monkeypatch.setattr(side_slot, "side_ready", lambda endpoint, window: False)
    usage = {"prompt": 3012, "completion": 20, "total": 3032}
    _turn(Pinnable(_endpoint(router), [ModelTurn(content="One.", usage=usage)]), []).run("first")

    assert router.posts("save") == []
