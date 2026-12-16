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
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# What is compared. Everything else in a request (model name, stream flag, ...) is not part of what the model sees.
HTTP_FIELDS = ("messages", "tools", "temperature", "max_tokens", "reasoning_effort", "tool_choice", "chat_template_kwargs")
CLIENT_FIELDS = ("messages", "tools", "temperature", "tool_choice")  # what a provider client call carries

FORBIDDEN_DIRS = ("~/.local/share/ai.echospeak.desktop", "~/.local/share/echospeak", "~/.config/echospeak")

_NOW = re.compile(r"^(- Now: ).*$", re.M)
_DURATION = re.compile(r"\bin \d+(?:\.\d+)?s\b")
ROOT_TOKEN = "<run-dir>"


class RefusedSource(Exception):
    """The recording is not a recorded test task, or is damaged."""


class ReplayMiss(Exception):
    """Echo sent the model something the recording does not have. Never a pass: it needs a live run."""


# ── normalisation: the whole list; each entry has a test, and nothing else is ever ignored ──────────────────────
def _scrub(text: str, role: str, run_dir: str | None) -> str:
    if role == "system":
        text = _NOW.sub(r"\1<now>", text)  # prompt.py ends the system message with "- Now: <local time>"
    if run_dir:
        text = text.replace(run_dir.rstrip("/"), ROOT_TOKEN)  # project paths sit under a per-run directory
    if role == "tool":
        text = _DURATION.sub("in <T>s", text)  # pytest's "in 1.23s" inside a tool result
    return text


def normalize_request(request: dict[str, Any], run_dir: str | None = None) -> dict[str, Any]:
    out = json.loads(json.dumps(request, default=str))
    for message in out.get("messages") or []:
        if isinstance(message.get("content"), str):
            message["content"] = _scrub(message["content"], str(message.get("role")), run_dir)
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            if isinstance(fn.get("arguments"), str) and run_dir:
                fn["arguments"] = fn["arguments"].replace(run_dir.rstrip("/"), ROOT_TOKEN)
    return out


# ── recordings ──────────────────────────────────────────────────────────────────────────────────────────────────
class Recording(list):
    run_dir: Path
    projects_root: str | None = None
    sha256: str = ""


def check_source(path: Path) -> dict[str, Any]:
    """The run's meta.json, if this is a recorded test task. Raises RefusedSource otherwise."""
    run = Path(path).expanduser().resolve()
    if "private" in run.parts:
        raise RefusedSource(f"{run}: a private folder is never a source")
    for forbidden in FORBIDDEN_DIRS:
        root = Path(forbidden).expanduser().resolve()
        if run == root or root in run.parents:
            raise RefusedSource(f"{run}: his data is never a source")
    try:
        meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RefusedSource(f"{run}: no meta.json written by harness_eval.py, so not a test-task run") from None
    if not (isinstance(meta, dict) and meta.get("label") and meta.get("set") and meta.get("cases")):
        raise RefusedSource(f"{run}: meta.json lacks label, set or cases")
    try:
        import harness_eval  # registered sets; skipped when it cannot load here
        known = set(harness_eval.SETS)
    except Exception:
        known = None
    if known is not None and meta["set"] not in known:
        raise RefusedSource(f"{run}: set {meta['set']!r} is not a registered test set")
    root = Path(str(meta.get("projects_root") or "")).expanduser()
    if not meta.get("projects_root") or (run != root.resolve() and run not in root.resolve().parents):
        raise RefusedSource(f"{run}: its project folder is not inside the run directory")
    return meta


def load_recording(path: Path) -> Recording:
    run = Path(path).expanduser().resolve()
    meta = check_source(run)
    file = run / "model-calls.jsonl"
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
    for index, row in enumerate(recording):  # older recordings kept no tool-call ids: the next request has them
        calls = (row.get("response") or {}).get("tool_calls") or []
        if calls and index + 1 < len(recording):
            sent = [m for m in recording[index + 1]["request"].get("messages") or [] if m.get("role") == "assistant" and m.get("tool_calls")]
            ids = [c.get("id") for c in (sent[-1]["tool_calls"] if sent else [])]
            for call, call_id in zip(calls, ids):
                call.setdefault("id", call_id)
    return recording


# ── the replayer: compare, then answer or report a miss ─────────────────────────────────────────────────────────
class Replayer:
    def __init__(self, calls: list[dict[str, Any]], fields: tuple[str, ...] = HTTP_FIELDS, current_root: str | None = None) -> None:
        self.calls, self.fields, self.current_root = list(calls), fields, current_root
        self.recorded_root = getattr(calls, "projects_root", None)
        self.position = 0
        self.misses: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def _miss(self, field: str, want: Any = "", got: Any = "") -> dict[str, Any]:
        miss = {"call": self.position + 1, "field": field, "want": _text(want), "got": _text(got)}
        self.misses.append(miss)
        return miss

    def answer(self, request: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """(recorded response, None) on a hit, (None, miss) otherwise. A miss never advances and never answers."""
        with self._lock:
            if self.position >= len(self.calls):
                return None, self._miss("EXTRA", "no more recorded calls", request.get("messages", [])[-1:] )
            recorded = self.calls[self.position]
            response = recorded.get("response") or {}
            sent = request.get("messages") or []
            if any(m.get("reasoning_content") for m in sent) and not any((c.get("response") or {}).get("reasoning_full") for c in self.calls):
                return None, self._miss("reasoning_content", "recording keeps no full reasoning", "reasoning_content sent back")
            want = normalize_request(recorded["request"], self.recorded_root)
            got = normalize_request(request, self.current_root)
            for field in self.fields:
                if field == "messages":
                    wm, gm = want.get("messages") or [], got.get("messages") or []
                    for i in range(max(len(wm), len(gm))):
                        a, b = (wm[i] if i < len(wm) else None), (gm[i] if i < len(gm) else None)
                        if a != b:
                            return None, self._miss("messages", a, b)
                elif want.get(field) != got.get(field):
                    return None, self._miss(field, want.get(field), got.get(field))
            self.position += 1
            return response, None

    def verdict(self) -> str:
        """HIT only when every request matched and every recorded call was used; anything else is a MISS."""
        with self._lock:
            if not self.misses and self.position < len(self.calls):
                self._miss("SHORT", f"{len(self.calls)} recorded calls", f"{self.position} requests")
            return "MISS" if self.misses else "HIT"

    def report(self) -> str:
        if self.verdict() == "HIT":
            return f"HIT: all {len(self.calls)} requests matched the recording."
        first = self.misses[0]
        return (f"MISS at call {first['call']} ({first['field']}): needs a live run, never a pass.\n"
                f"  recorded: {first['want'][:300]}\n  sent now: {first['got'][:300]}")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


# ── the fake provider and the recorder around any provider ──────────────────────────────────────────────────────
def client_request(messages: list[dict[str, Any]], tools: Any, temperature: Any, tool_choice: Any) -> dict[str, Any]:
    request: dict[str, Any] = {"messages": json.loads(json.dumps(messages, default=str))}
    for key, value in (("tools", tools), ("temperature", temperature), ("tool_choice", tool_choice)):
        if value is not None:
            request[key] = value
    return request


class ReplayClient:
    """The loop's ``client``, answering from a recording. A miss raises ReplayMiss and ends the turn there."""

    reasoning_effort = "medium"

    def __init__(self, replayer: Replayer) -> None:
        self.replayer = replayer
        replayer.fields, replayer.current_root = CLIENT_FIELDS, replayer.current_root

    def stream_turn(self, messages, tools=None, on_reasoning=None, on_content=None, cancel=None, temperature=None,
                    tool_choice=None, **_: Any):
        from agent.lean.provider import ModelTurn, ToolCall

        response, miss = self.replayer.answer(client_request(messages, tools, temperature, tool_choice))
        if miss:
            raise ReplayMiss(f"MISS at call {miss['call']} ({miss['field']}): needs a live run")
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

    def stream_turn(self, messages, tools=None, temperature=None, tool_choice=None, **kw: Any):
        request = client_request(messages, tools, temperature, tool_choice)
        turn = self._inner.stream_turn(messages, tools=tools, temperature=temperature, **({"tool_choice": tool_choice} if tool_choice else {}), **kw)
        object.__setattr__(self, "_seq", self._seq + 1)
        response = {"content": turn.content, "reasoning_chars": len(turn.reasoning or ""), "reasoning": (turn.reasoning or "")[:1500],
                    "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
                    "finish_reason": turn.finish_reason, "usage": dict(turn.usage or {}), "timings": {}}
        if turn.reasoning:
            response["reasoning_full"] = turn.reasoning
        with self._out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"seq": self._seq, "status": 200, "request": request, "response": response}, ensure_ascii=False) + "\n")
        return turn


# ── the same over HTTP, for a real isolated backend ─────────────────────────────────────────────────────────────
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
