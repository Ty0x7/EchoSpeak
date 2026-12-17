"""The OpenAI key goes to OpenAI only: a local or custom embedding URL never receives it."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from config import ModelProvider, config

OPENAI_KEY = "sk-test-openai-key-0123456789"


class _Local(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        _Local.seen.append({"path": self.path, "authorization": self.headers.get("Authorization", "")})
        rows = [{"index": i, "embedding": [0.1, 0.2, 0.3]} for i, _ in enumerate(body.get("input") or [])]
        payload = json.dumps({"data": rows}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # silent
        pass


@pytest.fixture
def local_server():
    _Local.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Local)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", _Local.seen
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("env_only", [False, True])
def test_lm_studio_embedder_never_sends_the_openai_key_to_the_local_url(monkeypatch, tmp_path, local_server, env_only):
    base, seen = local_server
    monkeypatch.setattr(config.embedding, "provider", ModelProvider.LM_STUDIO, raising=False)
    monkeypatch.setattr(config.embedding, "model", "test-embed", raising=False)
    monkeypatch.setattr(config.local, "base_url", base, raising=False)
    monkeypatch.setattr(config, "memory_partition_enabled", False, raising=False)
    # The key can come from settings or from the environment; neither may reach the local URL.
    monkeypatch.setattr(config.openai, "api_key", "" if env_only else OPENAI_KEY, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", OPENAI_KEY if env_only else "")

    from agent.memory import AgentMemory

    memory = AgentMemory(memory_path=str(tmp_path))

    assert memory.embedding_health["provider"] == "lm_studio"
    assert seen, "the embedder should have called the fake local server"
    for call in seen:
        assert OPENAI_KEY not in call["authorization"]
        assert call["authorization"] == "Bearer lm-studio"


def test_openai_embedder_still_gets_the_openai_key_for_openai_only(monkeypatch, tmp_path):
    captured = {}

    class Stub:
        def __init__(self, model, base_url, api_key=""):
            captured.update(base_url=base_url, api_key=api_key)

        def embed_query(self, _text):
            return [0.0]

        def embed_documents(self, texts):
            return [[0.0] for _ in texts]

    import agent.memory as memory_mod

    monkeypatch.setattr(memory_mod, "OpenAICompatibleEmbeddings", Stub)
    monkeypatch.setattr(config.embedding, "provider", ModelProvider.OPENAI, raising=False)
    monkeypatch.setattr(config.openai, "api_key", OPENAI_KEY, raising=False)
    monkeypatch.setattr(config, "memory_partition_enabled", False, raising=False)
    memory_mod.AgentMemory(memory_path=str(tmp_path))
    assert captured == {"base_url": "https://api.openai.com/v1", "api_key": OPENAI_KEY}
