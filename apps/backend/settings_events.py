"""Told when a setting changes: a revision counter and the keys of the last changes.

Every saved settings change (``PUT /settings``, the preset context-window route) calls ``record``. Clients keep the
revision they last saw and ask ``GET /settings/events`` (a server-sent stream) or ``GET /settings`` for the current
one; when it differs they re-read. The counter lives in memory: after a restart it starts again, so a client treats
any different number as a change, not only a bigger one.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Any

_lock = threading.Lock()
_revision = 1
_recent: deque[dict[str, Any]] = deque(maxlen=64)


def _flatten(patch: dict, prefix: str = "") -> list[str]:
    keys: list[str] = []
    for key, value in (patch or {}).items():
        name = f"{prefix}{key}"
        if isinstance(value, dict) and key in {"local", "voice", "openai", "gemini", "anthropic", "xai", "embedding"}:
            keys.extend(_flatten(value, name + "."))
        else:
            keys.append(name)
    return keys


def record(patch: dict) -> int:
    """Note a saved patch; return the new revision. Only key names are kept, never values."""
    global _revision
    changed = sorted(_flatten(patch))
    with _lock:
        _revision += 1
        _recent.append({"revision": _revision, "changed": changed})
        return _revision


def current() -> dict[str, Any]:
    with _lock:
        last = _recent[-1] if _recent else {"changed": []}
        return {"revision": _revision, "changed": list(last["changed"])}


def events_after(revision: int) -> list[dict[str, Any]]:
    with _lock:
        return [dict(e) for e in _recent if e["revision"] > revision]
