"""#361: a file_write's result must not carry the written file back to the model.

The call's own arguments already hold the content. In the zombie-game case (ZG1, #355) the result repeated a 16.8 KB
page, and the next request at a 16,384 window was 19,779 tokens. The Code view still gets the body (tool_end)."""
from __future__ import annotations

import json
import threading
from typing import Any

from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from pathlib import Path

from agent.tools import _echo_file_payload

PAGE = "<!DOCTYPE html>\n<html><body><canvas id=\"c\"></canvas><script>\n" + "let zombies = [];\n" * 900 + \
       "requestAnimationFrame(loop);\n</script>\n</body>\n</html>\n"


class Client:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def stream_turn(self, messages, **_kw):
        self.calls.append([dict(m) for m in messages])
        return self.turns.pop(0)


def _run(tools: dict[str, Any], calls: list[ToolCall]):
    box = Toolbox(toolsets=["none"], session_id="t")
    box.native = {n: NativeTool(name=n, description=n, parameters={"type": "object", "properties": {}}, func=f)
                  for n, f in tools.items()}
    client = Client([ModelTurn(tool_calls=calls), ModelTurn(content="Done.")])
    events: list[dict[str, Any]] = []
    LeanTurn(client=client, persona=AgentPersona(id="echo", name="Echo"), system_prompt="system", history=[],
             toolbox=box, session_id="t", request_id="r", execution_id="e", emit=events.append,
             cancel=threading.Event(), persist_tool_runs=False).run("Build the game")
    tool_messages = [m for m in client.calls[1] if m.get("role") == "tool"]
    return tool_messages, [e for e in events if e["type"] == "tool_end"]


def _writer(target: Path):
    def write(args):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(PAGE)
        # What the model received in ZG1: the summary line, then the page (the toolbox strips the ECHO_FILE wrapper).
        return f"Wrote {len(PAGE)} chars to {target}\n{PAGE}"
    return write


def test_a_written_file_is_not_sent_back_to_the_model(tmp_path):
    target = tmp_path / "zombie-game" / "index.html"
    args = json.dumps({"path": str(target), "content": PAGE})
    (message,), (end,) = _run({"file_write": _writer(target)}, [ToolCall("w1", "file_write", args)])
    assert end["ok"], end
    assert message["content"].startswith(f"Wrote {len(PAGE)} chars to {target}")
    assert "let zombies = [];\nlet zombies" not in message["content"]
    assert len(message["content"]) < 600, len(message["content"])
    assert "</html>" in message["content"]  # how the file ends, so the model can see the write is whole
    assert "<!DOCTYPE html>" in end["output"]  # the Code view's preview still has the body


def test_a_read_still_returns_the_file():
    def read(args):
        return f"Read {len(PAGE)} chars from /p/zombie-game/index.html\n" + \
            _echo_file_payload("/p/zombie-game/index.html", PAGE[:3000], action="read")

    (message,), _ = _run({"file_read": read}, [ToolCall("r1", "file_read", json.dumps({"path": "zombie-game/index.html"}))])
    assert "let zombies = [];\nlet zombies" in message["content"]


def test_a_failed_write_says_why():
    (message,), _ = _run({"file_write": lambda args: "Failed to write file: disk full"},
                         [ToolCall("w1", "file_write", json.dumps({"path": "a.html", "content": "x"}))])
    assert "disk full" in message["content"]
