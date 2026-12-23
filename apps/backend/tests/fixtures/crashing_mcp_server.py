"""A small MCP stdio server that dies on request. usage: crashing_mcp_server.py <folder>

It logs each start and each call in <folder>, and reads there how to behave: `broken` (die at start), `extra`
(offer one more tool).
"""
import json
import os
import sys
from pathlib import Path

HOME = Path(sys.argv[1])


def log(name: str, line: str) -> None:
    with open(HOME / name, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def send(message: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def tools() -> list:
    text = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    found = [{"name": "echo", "description": "Echo", "inputSchema": text},
             {"name": "under", "description": "Odd name", "inputSchema": {
                 "type": "object", "properties": {"_id": {"type": "string"}}, "required": ["_id"]}}]
    return found + ([{"name": "new", "description": "New", "inputSchema": text}] if (HOME / "extra").exists() else [])


log("starts", str(os.getpid()))
if (HOME / "broken").exists():
    sys.exit(3)
for line in sys.stdin:
    message = json.loads(line)
    ident, method, params = message.get("id"), message.get("method"), message.get("params") or {}
    if method == "initialize":
        send({"id": ident, "result": {"protocolVersion": params["protocolVersion"],
                                      "capabilities": {"tools": {"listChanged": True}},
                                      "serverInfo": {"name": "crashing", "version": "1"}}})
    elif method == "tools/list":
        send({"id": ident, "result": {"tools": tools()}})
    elif method == "tools/call":
        said = params["arguments"].get("text") or params["arguments"].get("_id")
        log("calls", said)
        if said == "die":
            os._exit(1)
        if said == "grow":
            (HOME / "extra").touch()
            send({"method": "notifications/tools/list_changed"})
        send({"id": ident, "result": {"content": [{"type": "text", "text": f"heard {said}"}]}})
    elif ident is not None:
        send({"id": ident, "error": {"code": -32601, "message": "no such method"}})
