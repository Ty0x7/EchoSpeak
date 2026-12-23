"""Text that can always be written as UTF-8.

A character outside the basic plane (most emoji) is two halves in UTF-16 and in JSON escapes. When text is cut or
decoded between them, a Python string holds one half, and writing it to a file, SQLite or a request fails.
"""
from __future__ import annotations

from typing import Any, Callable


def whole_text(text: str) -> str:
    """The same text with two adjacent halves joined and a half on its own replaced by U+FFFD."""
    if text.isascii():
        return text
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def whole_messages(value: Any) -> Any:
    """A copy of a request's messages with whole_text applied to every string in them."""
    if isinstance(value, str):
        return whole_text(value)
    if isinstance(value, dict):
        return {key: whole_messages(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [whole_messages(item) for item in value]
    return value


class WholeChunks:
    """Passes streamed text on, holding back a first half at the end of a chunk until the next chunk brings the other."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._half = ""

    def __call__(self, text: str) -> None:
        text = self._half + text
        self._half = text[-1:] if "\ud800" <= text[-1:] <= "\udbff" else ""
        if text := text[:len(text) - len(self._half)]:
            self._emit(whole_text(text))

    def flush(self) -> None:
        """The stream is over: a half still held back never got its other one."""
        half, self._half = self._half, ""
        if half:
            self._emit(whole_text(half))
