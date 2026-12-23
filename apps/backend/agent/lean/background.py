"""What agents left running in a chat, for the side panel. Reads the records agent/lean/terminal.py keeps."""

from __future__ import annotations

import re
from typing import Any

from agent.lean import terminal
from agent.lean.policy import redact_secrets

# A dev server prints where it listens; only an address on this PC is worth an Open button.
_ADDRESS = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d+)?[^\s\"'<>)\x1b]*")


def _address(proc: terminal.BackgroundProcess) -> str:
    if proc.mode != "host" or proc.chat_network:   # a network of its own: this PC's browser can't reach it
        return ""
    found = _ADDRESS.search(re.sub(r"\x1b\[[0-9;]*m", "", terminal._tail(proc)))
    return re.sub(r"//(0\.0\.0\.0|\[::1?\])", "//127.0.0.1", found.group(0)) if found else ""


def running_in(session_id: str) -> list[dict[str, Any]]:
    """This chat's background commands that still run, oldest first."""
    return [{"id": proc.id, "command": redact_secrets(proc.command), "server": proc.server, "started_at": proc.started_at,
             "address": _address(proc)}
            for proc in sorted(terminal.session_processes(session_id), key=lambda p: p.started_at)
            if terminal._process_alive(proc)]


def stop_one(session_id: str, process_id: str) -> bool:
    """Stop one of this chat's background commands; whether it stopped. LookupError when this chat has none running by that id."""
    found = [proc for proc in terminal.session_processes(session_id) if proc.id == process_id and terminal._process_alive(proc)]
    if not found:
        raise LookupError(process_id)
    return bool(terminal._stop_each(found))
