"""Text that can always be written as UTF-8.

A character outside the basic plane (most emoji) is two halves in UTF-16 and in JSON escapes. When text is cut or
decoded between them, a Python string holds one half, and writing it to a file, SQLite or a request fails.
"""
from __future__ import annotations


def whole_text(text: str) -> str:
    """The same text with two adjacent halves joined and a half on its own replaced by U+FFFD."""
    if text.isascii():
        return text
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
