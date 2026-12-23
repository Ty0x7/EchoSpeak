"""A local model that can't be loaded: the owner reads that, not raw JSON about an overloaded provider, and the server
isn't asked to load it twice more."""

from __future__ import annotations

import pytest

from agent.lean import loop
from agent.lean.provider import ModelTurn, ProviderError
from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn

ROUTER = '{"error":{"code":500,"message":"model name=Some-Model-35B failed to load","type":"server_error"}}'


def _said(detail: str, status: int = 500, provider: str = "llama_cpp") -> str:
    return loop._friendly_error(str(ProviderError(status, detail, provider)))


@pytest.mark.parametrize("detail", [
    ROUTER,
    '{"error":{"message":"Failed to load model \\"some-model\\". Error: unknown"}}',
])
def test_a_model_that_cannot_load_is_said_plainly(detail):
    text = _said(detail)
    assert "couldn't load the selected model" in text
    assert "{" not in text and "overloaded" not in text and "HTTP" not in text
    assert "memory" not in text  # the error didn't say so


@pytest.mark.parametrize("detail,reason", [
    ("model name=X failed to load: CUDA error: out of memory", "enough GPU memory"),
    ("failed to load model: ggml_backend_cuda_buffer_type_alloc_buffer: failed to allocate CUDA0 buffer", "enough GPU memory"),
    ('{"error":"model requires more system memory (21.0 GiB) than is available (9.1 GiB)"}', "enough memory"),
])
def test_memory_is_named_only_when_the_error_names_it(detail, reason):
    assert reason in _said(detail)


@pytest.mark.parametrize("detail,status", [
    ('{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}', 503),
    ("upstream request failed", 502),
    ("failed to load image", 500),
])
def test_other_failures_read_as_before(detail, status):
    assert "load the selected model" not in _said(detail, status)
    assert _said(detail, status).startswith("The model request failed: llama_cpp: Provider temporarily unavailable")


class Failing(ScriptedClient):
    def __init__(self, error, then=()):
        super().__init__(list(then))
        self.error, self.asked = error, 0

    def stream_turn(self, messages, **kwargs):
        self.asked += 1
        if self.asked == 1 or not self.turns:
            raise self.error
        return super().stream_turn(messages, **kwargs)


def test_a_failed_load_is_not_tried_again(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0, 0))
    client, events = Failing(ProviderError(500, ROUTER, "llama_cpp")), []
    result = _turn(client, _toolbox({}), events).run("hello")
    assert client.asked == 1 and not [e for e in events if e["type"] == "model_retry"]
    assert not result.success and result.text.startswith("The model server couldn't load the selected model")


def test_a_passing_failure_is_still_tried_again(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0, 0))
    client = Failing(ProviderError(503, "Loading model", "llama_cpp"), [ModelTurn(content="Here now.")])
    result = _turn(client, _toolbox({}), []).run("hello")
    assert client.asked == 2 and result.success and result.text == "Here now."
