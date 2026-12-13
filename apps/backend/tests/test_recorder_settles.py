"""#277: a case's record lost its last model call.

The recorder writes a call's line when the upstream stream closes, which on a llama.cpp router is about half a second
after the client already has its answer. The harness copied the case's calls straight after the turn (8 of the 11
saved cases), and stopped the recorder at the end of a run before it wrote the line (the other 3). These tests use the
real recorder process against a stand-in server that holds the stream open after ``[DONE]``.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import harness_eval  # noqa: E402

HOLD = 1.5  # seconds the stand-in server keeps the stream open after [DONE]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class SlowCloser(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        chunks = [{"choices": [{"delta": {"content": "Hi."}, "finish_reason": None}]},
                  {"choices": [{"delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 1234, "completion_tokens": 5, "total_tokens": 1239}}]
        for chunk in chunks:
            data = f"data: {json.dumps(chunk)}\n\n".encode()
            self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
        done = b"data: [DONE]\n\n"
        self.wfile.write(f"{len(done):X}\r\n".encode() + done + b"\r\n")
        self.wfile.flush()
        time.sleep(HOLD)  # the router closes the stream later than the client stops reading
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


@pytest.fixture
def recorder(tmp_path):
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), SlowCloser)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    port, out = _free_port(), tmp_path / "model-calls.jsonl"
    proc = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "model_recorder.py"), "--upstream",
                             f"http://127.0.0.1:{upstream.server_address[1]}", "--port", str(port), "--out", str(out)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield SimpleNamespace(port=port, out=out, proc=proc)
    if proc.poll() is None:
        proc.kill()
    upstream.shutdown()


def _call_and_stop_at_done(port: int) -> None:
    """What EchoSpeak's client does: read the stream until [DONE], then stop reading."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", method="POST",
                                     data=json.dumps({"model": "m", "stream": True, "messages": []}).encode(),
                                     headers={"Content-Type": "application/json"})
    reply = urllib.request.urlopen(request, timeout=10)
    for line in reply:
        if line.strip() == b"data: [DONE]":
            break
    reply.close()


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_the_case_record_waits_for_the_call_the_recorder_is_still_writing(recorder):
    _call_and_stop_at_done(recorder.port)

    assert _rows(recorder.out) == []  # the race: the client is done, the line is not written yet
    assert harness_eval.settle_recorder(recorder.port) is True
    rows = _rows(recorder.out)
    assert len(rows) == 1 and rows[0]["response"]["usage"]["prompt_tokens"] == 1234


def test_stopping_the_stack_writes_the_last_call_before_the_recorder_stops(recorder, tmp_path):
    stack = harness_eval.Stack(tmp_path, "m", "http://127.0.0.1:1", {})
    stack.procs, stack.recorder, stack.rec_port = [recorder.proc], recorder.proc, recorder.port
    _call_and_stop_at_done(recorder.port)

    stack.__exit__(None, None, None)

    assert recorder.proc.poll() is not None
    assert len(_rows(recorder.out)) == 1


def test_the_recorder_answers_its_own_question_without_asking_the_model_server(recorder):
    with urllib.request.urlopen(f"http://127.0.0.1:{recorder.port}/__recorder/inflight", timeout=5) as reply:
        assert json.load(reply) == {"inflight": 0}
    assert _rows(recorder.out) == []


def test_settling_gives_up_when_no_recorder_answers():
    began = time.monotonic()

    assert harness_eval.settle_recorder(_free_port(), timeout=5) is False
    assert time.monotonic() - began < 3


def test_a_cases_calls_are_collected_after_the_recorder_settles(recorder):
    """run_case collects its calls through case_calls: without the wait there, the call below is missing."""
    since = time.time()
    _call_and_stop_at_done(recorder.port)
    until = time.time()

    calls, settled = harness_eval.case_calls(SimpleNamespace(rec_port=recorder.port, calls=recorder.out), since, until)

    assert settled is True
    assert len(calls) == 1 and calls[0]["response"]["usage"]["prompt_tokens"] == 1234
