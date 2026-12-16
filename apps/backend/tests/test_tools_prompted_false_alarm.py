"""The `tools_prompted` check misfired on llama.cpp-served Qwen4 and then held for the backend's lifetime.

Owner turn, 15 Dec 2026 22:59 (11.18.10, Qwen4-35B-A3B via localai at 16K), first model call: EchoSpeak estimated
12,521 prompt tokens with the tool definitions and the server counted 8,929. Qwen4's tokenizer runs about 0.71 of
the character estimate, so the size check decided the template had dropped the tools. But the reply was a valid
native tool call (file_list). The reply was discarded, and every later call to that endpoint, until a backend
restart, carried the text tool catalog on top of the native tools: about 668 tokens a call, ~20% of the room at 16K.

- A native call to a tool that was sent is proof the model saw the definitions: never "missing".
- A real detection (deepseek-r1:8b) is re-checked after a while instead of holding for the process lifetime.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from agent.lean import tool_prompting, window
from agent.lean.loop import LeanTurn, _estimate_tokens
from agent.lean.personas import AgentPersona
from agent.lean.provider import Endpoint, ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

QWEN4 = Endpoint("http://127.0.0.1:1/v1", "", "Qwen4-35B-A3B", "localai", True)
DEEPSEEK = Endpoint("http://127.0.0.1:1/v1", "", "deepseek-r1:8b", "ollama", True)
SCHEMA = {"type": "object", "properties": {"path": {"type": "string", "description": "the folder " * 30}},
          "required": ["path"]}
QWEN4_SCALE = 8929 / 12521  # the server's count over EchoSpeak's estimate on that call


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    tool_prompting.reset()
    window.reset()
    monkeypatch.setattr(window, "_fetch_llama_server", lambda base, model: 16384)
    monkeypatch.setattr(window, "_fetch_ollama", lambda base, model: 16384)
    yield
    tool_prompting.reset()
    window.reset()


def test_the_turn_2245_numbers_with_a_native_call_are_not_missing_tools():
    # Estimate 12,521 with tools; ~4,800 of it the 22 tool definitions (reconstructed); 8,929 counted; 1 native call.
    assert tool_prompting.observe(QWEN4, 12521, 7721, 8929, native_calls=1) is False
    assert tool_prompting.known(QWEN4) and not tool_prompting.needed(QWEN4)
    assert tool_prompting.describe(QWEN4) == "native"


class LlamaCppQwen4:
    """A llama.cpp server that renders the tools, with a tokenizer counting 0.71 of EchoSpeak's estimate."""

    def __init__(self, turns: list[ModelTurn]) -> None:
        self.endpoint = QWEN4
        self.turns = list(turns)
        self.calls: list[list[dict[str, Any]]] = []

    def stream_turn(self, messages, tools=None, **kwargs):
        self.calls.append([dict(m) for m in messages])
        turn = self.turns.pop(0)
        prompt = int(QWEN4_SCALE * _estimate_tokens(messages, tools or []))  # the definitions are rendered
        turn.usage = {"prompt": prompt, "completion": 20, "total": prompt + 20}
        if turn.content and kwargs.get("on_content"):
            kwargs["on_content"](turn.content)
        return turn


def test_a_native_tool_call_on_llama_cpp_qwen4_is_kept_and_no_catalog_is_added():
    ran: list[str] = []
    box = Toolbox(toolsets=["none"], session_id="t")
    box.native = {"file_list": NativeTool("file_list", "List a folder. " + "Details. " * 200, SCHEMA,
                                          lambda a: ran.append(a["path"]) or "index.html\nmain.js")}
    client = LlamaCppQwen4([
        ModelTurn(tool_calls=[ToolCall("c1", "file_list", '{"path": "game"}')], finish_reason="tool_calls"),
        ModelTurn(content="The game folder has index.html and main.js.", finish_reason="stop"),
    ])
    events: list[dict[str, Any]] = []
    turn = LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="RULES " * 1200,
                    history=[], toolbox=box, session_id="t", request_id="r", execution_id="e", emit=events.append,
                    cancel=threading.Event(), persist_tool_runs=False)
    result = turn.run("What is in the game folder?")
    assert not any(e["type"] == "tools_prompted" for e in events)       # no false alarm
    assert ran == ["game"] and len(client.calls) == 2                    # the first reply was kept, not asked again
    assert all("## Calling tools" not in call[0]["content"] for call in client.calls)  # no extra catalog
    assert result.text == "The game folder has index.html and main.js."


def test_a_real_detection_is_rechecked_instead_of_holding_for_the_backend_lifetime(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(tool_prompting, "_now", lambda: clock[0])
    # deepseek-r1:8b, live: ~4,600 estimated with tools, ~2,900 without, 2,699 counted, no tool call.
    assert tool_prompting.observe(DEEPSEEK, 4600, 2900, 2699) is True
    assert tool_prompting.needed(DEEPSEEK)
    clock[0] += tool_prompting.RECHECK_SECONDS - 1
    assert tool_prompting.needed(DEEPSEEK) and tool_prompting.known(DEEPSEEK)
    clock[0] += 2
    assert not tool_prompting.needed(DEEPSEEK) and not tool_prompting.known(DEEPSEEK)  # the next call measures again
    assert tool_prompting.observe(DEEPSEEK, 4600, 2900, 2699) is True                   # and still finds it missing


def test_a_native_verdict_does_not_expire(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(tool_prompting, "_now", lambda: clock[0])
    assert tool_prompting.observe(QWEN4, 4600, 2900, 5542) is False
    clock[0] += 10 * tool_prompting.RECHECK_SECONDS
    assert tool_prompting.known(QWEN4) and not tool_prompting.needed(QWEN4)
