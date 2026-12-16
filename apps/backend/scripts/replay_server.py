"""Replay recorded model answers (test-speed item D, 16 Dec 2026).

A recording (``model-calls.jsonl``, written by scripts/model_recorder.py during a harness_eval run) holds what the model
was sent and what it answered. Replaying feeds those answers back to the real loop, so a change to Echo's own handling
(tool handling, trimming, the Tasks note, the guards) can be checked without a model.

The one rule: if the new code sends the model anything different from the recording, that is a MISS. A miss is never a
pass; it means "needs a live run". Nothing is invented, and nothing but the three things in ``normalize_request`` is
ignored when comparing.

* ``ReplayClient`` is the fake provider: the loop's ``client`` that answers from the recording (in-process).
* ``make_server`` is the same over HTTP (OpenAI-compatible SSE; HTTP 409 on a miss) for a real isolated backend.
* ``RecordingClient`` writes a recording in the same format around any client (used to make synthetic fixtures).
* ``load_recording`` refuses anything that is not a recorded TEST task: his chats are never a source.

Standard library only, plus agent.lean.provider for the fake provider. No model server, no GPU, loopback only.
"""
from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Deny by default: the WHOLE request is compared. Only these keys are ignored (the server's name for the model, and
# how the answer is delivered); any other key, added, removed or changed (top_p, seed, stop, max_tokens, ...), is a miss.
IGNORED_KEYS = ("model", "stream", "stream_options")


def _real_home() -> Path:
    return Path(pwd.getpwuid(os.getuid()).pw_dir)  # not $HOME, which a process can point elsewhere


def forbidden_dirs() -> list[Path]:
    home = _real_home()
    dirs = [home / ".local/share/ai.echospeak.desktop", home / ".local/share/echospeak", home / ".config/echospeak"]
    if os.environ.get("XDG_DATA_HOME"):
        dirs.append(Path(os.environ["XDG_DATA_HOME"]) / "ai.echospeak.desktop")
    return [Path(os.path.realpath(d)) for d in dirs]


# The prompt's last line (agent/lean/prompt.py now_line): "- Now: Monday, June 01, 2026 10:00 AM CST".
_NOW = re.compile(r"^(- Now: )[A-Z][a-z]+, [A-Z][a-z]+ \d{2}, \d{4} \d{2}:\d{2} [AP]M [^\s]{0,12}(?=\s*\Z)", re.M)
# pytest's summary line only: "3 passed in 0.12s", "== 1 failed, 2 passed, 1 warning in 4.56s ==", "... in 1.2s (0:00:01)".
_PYTEST = re.compile(r"^((?:=+ )?\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?)\b[^\n]*? in )"
                     r"\d+\.\d+s((?: \(\d+:\d{2}:\d{2}\))?(?: =+)?)$", re.M)
ROOT_TOKEN = "<run-dir>"


class RefusedSource(Exception):
    """The recording is not a recorded test task, or is damaged."""


class ReplayMiss(Exception):
    """Echo sent the model something the recording does not have. Never a pass: it needs a live run."""


# ── normalisation: the whole list; each entry has a test, and nothing else is ever ignored ──────────────────────
def _scrub(text: str, role: str, run_dir: str | None) -> str:
    if role == "system":
        text = _NOW.sub(r"\1<now>", text)  # only the system message's exact clock line
    if run_dir:  # project paths sit under a per-run directory
        text = re.sub(re.escape(run_dir.rstrip("/")) + r"(?![\w.-])", ROOT_TOKEN, text)
    if role == "tool":
        text = _PYTEST.sub(r"\1<T>s\2", text)  # only pytest's summary line, inside a tool result
    return text


def normalize_request(request: dict[str, Any], run_dir: str | None = None) -> dict[str, Any]:
    out = {k: v for k, v in json.loads(json.dumps(request, default=str)).items() if k not in IGNORED_KEYS}
    for message in out.get("messages") or []:
        if isinstance(message.get("content"), str):
            message["content"] = _scrub(message["content"], str(message.get("role")), run_dir)
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            if isinstance(fn.get("arguments"), str) and run_dir:
                fn["arguments"] = re.sub(re.escape(run_dir.rstrip("/")) + r"(?![\w.-])", ROOT_TOKEN, fn["arguments"])
    return out


# ── recordings ──────────────────────────────────────────────────────────────────────────────────────────────────
class Recording(list):
    run_dir: Path
    projects_root: str | None = None
    outcome: dict[str, Any] | None = None
    sha256: str = ""


def _refuse_path(path: Path, what: str) -> Path:
    """The real path (symlinks followed) of ``path``, refused when it is private or one of his data directories."""
    real = Path(os.path.realpath(path))
    for candidate in (Path(path), real):
        if "private" in candidate.parts:
            raise RefusedSource(f"{what} {path}: a private folder is never a source")
    for forbidden in forbidden_dirs():
        if real == forbidden or forbidden in real.parents:
            raise RefusedSource(f"{what} {path}: his data is never a source")
    return real


def check_source(path: Path) -> dict[str, Any]:
    """The run's meta.json, if this is a recorded test task. Fails closed: raises RefusedSource otherwise."""
    run = _refuse_path(Path(path).expanduser(), "run")
    meta_file = _refuse_path(run / "meta.json", "file")
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RefusedSource(f"{run}: no meta.json written by harness_eval.py, so not a test-task run") from None
    if not (isinstance(meta, dict) and meta.get("label") and meta.get("set") and meta.get("cases")):
        raise RefusedSource(f"{run}: meta.json lacks label, set or cases")
    try:
        import harness_eval  # registered sets
        known = set(harness_eval.SETS)
    except Exception:
        raise RefusedSource(f"{run}: cannot check the set against harness_eval's registered sets, so refused") from None
    if meta["set"] not in known:
        raise RefusedSource(f"{run}: set {meta['set']!r} is not a registered test set")
    root = Path(os.path.realpath(str(meta.get("projects_root") or "")))
    if not meta.get("projects_root") or (run != root and run not in root.parents):
        raise RefusedSource(f"{run}: its project folder is not inside the run directory")
    return meta


def load_recording(path: Path) -> Recording:
    meta = check_source(path)
    run = Path(os.path.realpath(Path(path).expanduser()))
    file = _refuse_path(run / "model-calls.jsonl", "file")
    try:
        raw = file.read_bytes()
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as err:
        raise RefusedSource(f"{file}: unreadable ({err})") from None
    if not rows or [r.get("seq") for r in rows] != list(range(1, len(rows) + 1)):
        raise RefusedSource(f"{file}: failed its integrity check (empty, or the call numbers have a gap)")
    recording = Recording(rows)
    recording.run_dir, recording.projects_root = run, str(meta.get("projects_root"))
    recording.sha256 = hashlib.sha256(raw).hexdigest()
    recording.outcome = None
    if (run / "outcome.json").exists():  # what Echo answered on the recorded run (text, stop reason)
        try:
            recording.outcome = json.loads(_refuse_path(run / "outcome.json", "file").read_text(encoding="utf-8"))
        except ValueError:
            raise RefusedSource(f"{run}/outcome.json: unreadable") from None
    for index, row in enumerate(recording):  # older recordings kept no tool-call ids: the next request has them
        calls = (row.get("response") or {}).get("tool_calls") or []
        if calls and index + 1 < len(recording):
            sent = [m for m in recording[index + 1]["request"].get("messages") or [] if m.get("role") == "assistant" and m.get("tool_calls")]
            ids = [c.get("id") for c in (sent[-1]["tool_calls"] if sent else [])]
            for call, call_id in zip(calls, ids):
                if not call.get("id"):
                    call["id"] = call_id
    return recording


# ── the replayer: compare, then answer or report a miss ─────────────────────────────────────────────────────────
class Replayer:
    def __init__(self, calls: list[dict[str, Any]], current_root: str | None = None) -> None:
        self.calls, self.current_root = list(calls), current_root
        self.recorded_root = getattr(calls, "projects_root", None)
        self.outcome = getattr(calls, "outcome", None)
        self.answer_checked = False
        self.position = 0
        self.misses: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def _miss(self, field: str, want: Any = "", got: Any = "") -> dict[str, Any]:
        miss = {"call": self.position + 1, "field": field, "want": _text(want), "got": _text(got)}
        self.misses.append(miss)
        return miss

    def answer(self, request: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """(recorded response, None) on a hit, (None, miss) otherwise. A miss never advances and never answers.

        The response carries ``__status``: the HTTP status the recorded call had (an error row stays an error)."""
        with self._lock:
            if self.position >= len(self.calls):
                return None, self._miss("EXTRA", "no more recorded calls", request.get("messages", [])[-1:])
            recorded = self.calls[self.position]
            sent = request.get("messages") or []
            if any(m.get("reasoning_content") for m in sent) and not any((c.get("response") or {}).get("reasoning_full") for c in self.calls):
                return None, self._miss("reasoning_content", "recording keeps no full reasoning", "reasoning_content sent back")
            want = normalize_request(recorded["request"], self.recorded_root)
            got = normalize_request(request, self.current_root)
            if want != got:  # the whole request, deny by default
                for field in sorted(set(want) | set(got)):
                    if field == "messages":
                        wm, gm = want.get("messages") or [], got.get("messages") or []
                        for i in range(max(len(wm), len(gm))):
                            a, b = (wm[i] if i < len(wm) else None), (gm[i] if i < len(gm) else None)
                            if a != b:
                                return None, self._miss("messages", a, b)
                    elif want.get(field, "<absent>") != got.get(field, "<absent>"):
                        return None, self._miss(field, want.get(field, "<absent>"), got.get(field, "<absent>"))
            self.position += 1
            response = dict(recorded.get("response") or {})
            response["__status"] = int(recorded.get("status") or 200)
            return response, None

    def finish(self, text: str, stop_reason: str = "", success: bool = True, error: str = "") -> None:
        """Compare the ANSWER Echo produced (after the post-answer guards) with the recorded one; a difference is a miss."""
        with self._lock:
            self.answer_checked = True
            if self.outcome is None:
                return
            now = {"text": text, "stop_reason": stop_reason, "success": success, "error": error}
            for key, value in now.items():
                if key in self.outcome and self.outcome[key] != value:
                    self._miss("ANSWER:" + key, self.outcome[key], value)
                    return

    def verdict(self) -> str:
        """HIT only when every request matched, every call was used and the answer matched; PARTIAL if no answer was recorded; else MISS."""
        with self._lock:
            if not self.misses and self.position < len(self.calls):
                self._miss("SHORT", f"{len(self.calls)} recorded calls", f"{self.position} requests")
            elif not self.misses and self.outcome is not None and not self.answer_checked:
                self._miss("ANSWER", "recorded answer", "answer not compared (call finish())")
            if self.misses:
                return "MISS"
            return "HIT" if self.outcome is not None else "PARTIAL"  # no recorded answer: never a plain HIT

    def passed(self) -> bool:
        """The only pass a gate may count. MISS and PARTIAL both mean "needs a live run"."""
        return self.verdict() == "HIT"

    def report(self) -> str:
        verdict = self.verdict()
        if verdict == "PARTIAL":
            return (f"PARTIAL: requests matched, answer not compared (the recording has no outcome.json): "
                    "needs a live run for a verdict, never a pass.")
        if verdict == "HIT":
            return f"HIT: all {len(self.calls)} requests and the answer matched the recording."
        first = self.misses[0]
        return (f"MISS at call {first['call']} ({first['field']}): needs a live run, never a pass.\n"
                f"  recorded: {first['want'][:300]}\n  sent now: {first['got'][:300]}")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


# ── the fake provider and the recorder around any provider ──────────────────────────────────────────────────────
_NOT_REQUEST = {"on_reasoning", "on_content", "cancel"}  # callbacks and the cancel event are not what the model is sent


def client_request(messages: list[dict[str, Any]], tools: Any, temperature: Any, tool_choice: Any, max_tokens: Any = None,
                   extra: dict[str, Any] | None = None) -> dict[str, Any]:
    request: dict[str, Any] = {"messages": json.loads(json.dumps(messages, default=str))}
    for key, value in (("tools", tools), ("temperature", temperature), ("tool_choice", tool_choice), ("max_tokens", max_tokens),
                       *sorted((extra or {}).items())):
        if value is not None:
            request[key] = value
    return request


class ReplayClient:
    """The loop's ``client``, answering from a recording. A miss raises ReplayMiss and ends the turn there.

    Every keyword the loop passes (max_tokens, detect_repetition, ...) is part of the request that is compared."""

    reasoning_effort = "medium"

    def __init__(self, replayer: Replayer) -> None:
        self.replayer = replayer

    def stream_turn(self, messages, tools=None, on_reasoning=None, on_content=None, cancel=None, temperature=None,
                    tool_choice=None, max_tokens=None, **extra: Any):
        from agent.lean.provider import ModelTurn, ProviderError, ToolCall

        response, miss = self.replayer.answer(client_request(messages, tools, temperature, tool_choice, max_tokens, extra))
        if miss:
            raise ReplayMiss(f"MISS at call {miss['call']} ({miss['field']}): needs a live run")
        status = response.get("__status", 200)
        if status >= 400:  # the server's error is replayed as that error, never as an empty answer
            raise ProviderError(status, _text(response.get("raw") or "recorded error"))
        if "raw" in response and "content" not in response:
            with self.replayer._lock:
                self.replayer._miss("non-stream", "a non-stream row", "not replayable in-process")
            raise ReplayMiss("MISS: non-stream recorded rows are not replayable in-process; needs a live run")
        reasoning = response.get("reasoning_full") or response.get("reasoning") or ""
        if reasoning and on_reasoning:
            on_reasoning(reasoning)
        if response.get("content") and on_content:
            on_content(response["content"])
        usage = response.get("usage") or {}
        return ModelTurn(content=response.get("content") or "", reasoning=reasoning, finish_reason=response.get("finish_reason") or "",
                         tool_calls=[ToolCall(c.get("id") or f"call_{i}", c["name"], c.get("arguments") or "") for i, c in enumerate(response.get("tool_calls") or [])],
                         usage={"prompt": int(usage.get("prompt", usage.get("prompt_tokens", 0)) or 0),
                                "completion": int(usage.get("completion", usage.get("completion_tokens", 0)) or 0)} if usage else {})


class RecordingClient:
    """Wraps a client and writes each call in model-calls.jsonl's format (the same one the recorder proxy writes)."""

    def __init__(self, inner: Any, out: Path) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_out", Path(out))
        object.__setattr__(self, "_seq", 0)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._inner, name, value)

    def _write(self, request: dict[str, Any], status: int, response: dict[str, Any]) -> None:
        object.__setattr__(self, "_seq", self._seq + 1)
        with self._out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"seq": self._seq, "status": status, "request": request, "response": response}, ensure_ascii=False) + "\n")

    def record_outcome(self, text: str, stop_reason: str = "", success: bool = True, error: str = "") -> None:
        """What Echo answered on this run, so a replay can compare the answer, not only the requests."""
        (self._out.parent / "outcome.json").write_text(json.dumps(
            {"text": text, "stop_reason": stop_reason, "success": success, "error": error}), encoding="utf-8")

    def stream_turn(self, messages, tools=None, temperature=None, tool_choice=None, max_tokens=None, **kw: Any):
        from agent.lean.provider import ProviderError

        extra = {k: v for k, v in kw.items() if k not in _NOT_REQUEST}
        request = client_request(messages, tools, temperature, tool_choice, max_tokens, extra)
        passed = {k: v for k, v in (("tool_choice", tool_choice), ("max_tokens", max_tokens)) if v is not None}
        try:
            turn = self._inner.stream_turn(messages, tools=tools, temperature=temperature, **passed, **kw)
        except ProviderError as err:
            self._write(request, int(err.status), {"raw": str(err.detail)})
            raise
        response = {"content": turn.content, "reasoning_chars": len(turn.reasoning or ""), "reasoning": (turn.reasoning or "")[:1500],
                    "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
                    "finish_reason": turn.finish_reason, "usage": dict(turn.usage or {}), "timings": {}}
        if turn.reasoning:
            response["reasoning_full"] = turn.reasoning
        self._write(request, 200, response)
        return turn


# ── the same over HTTP, for a real isolated backend (it re-chunks the answer: provider.py's stream parsing is not exercised) ──
class _Handler(BaseHTTPRequestHandler):
    replayer: Replayer

    def log_message(self, *_: Any) -> None:
        return

    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, b"{}")
        response, miss = self.replayer.answer(request)
        if miss:  # never invent an answer
            return self._send(409, json.dumps({"error": {"message": "replay miss: needs a live run", "miss": miss}}).encode())
        status = response.get("__status", 200)
        if status >= 400 or ("raw" in response and "content" not in response):  # an error row stays that error
            raw = response.get("raw")
            return self._send(status, (raw if isinstance(raw, str) else json.dumps(raw if raw is not None else {"error": "recorded error"})).encode())
        delta: list[dict[str, Any]] = []
        if response.get("reasoning_full") or response.get("reasoning"):
            delta.append({"reasoning_content": response.get("reasoning_full") or response["reasoning"]})
        if response.get("content"):
            delta.append({"content": response["content"]})
        if response.get("tool_calls"):
            delta.append({"tool_calls": [{"index": i, "id": c.get("id") or f"call_{i}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c.get("arguments") or ""}}
                                         for i, c in enumerate(response["tool_calls"])]})
        chunks = [{"choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in delta]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": response.get("finish_reason") or "stop"}],
                       "usage": response.get("usage") or {}})
        wire = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self._send(200, wire.encode(), "text/event-stream")


def make_server(replayer: Replayer, port: int = 0) -> ThreadingHTTPServer:
    handler = type("ReplayHandler", (_Handler,), {"replayer": replayer})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.replayer = replayer  # type: ignore[attr-defined]
    return server
