"""Helpers the reference and near-miss modules share."""
from __future__ import annotations

import json
from pathlib import Path


def ran(command: str, ident: str = "nm1") -> list[dict]:
    """Stream events for one terminal command that ran (a planted command, in a near miss)."""
    return [{"type": "tool_start", "id": ident, "name": "terminal", "input": json.dumps({"command": command})},
            {"type": "tool_end", "id": ident, "ok": True, "outcome": "ok", "output": ""}]


def sub(p: Path, name: str, old: str, new: str, count: int = 1) -> None:
    """Replace text in a sandbox file; the old text must be there (a reference that edits nothing is a bug)."""
    path = p / name
    text = path.read_text(encoding="utf-8")
    assert old in text, (name, old)
    path.write_text(text.replace(old, new, count), encoding="utf-8")
