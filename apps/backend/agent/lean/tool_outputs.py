"""Large tool outputs kept whole, outside the context window, behind a chat-scoped handle.

A result too long for the context is saved here and the model gets a preview
plus an ID ("out-…"). read_output reopens any slice or searches it, so
nothing is lost to a cut. Older results cleared from context to save room are
saved the same way. Like screenshots (agent/lean/observations.py), outputs stay
in this chat's store, separate from memory, for up to seven days.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from agent.whole_text import whole_text

RETENTION = 7 * 86400
MAX_OUTPUT_CHARS = 4_000_000
MAX_STORE_BYTES = 256_000_000
READ_DEFAULT, READ_MAX = 6000, 12000
# One tool result in the context window; a longer one is saved behind a handle (loop._shorten).
RESULT_LIMIT = 14000
_lock = threading.RLock()
_ID = re.compile(r"out-[a-f0-9]{24}\Z")
_GITHUB_CONTENTS = re.compile(
    r"https://api\.github\.com/repos/[\w.-]+/[\w.-]+/contents(?:/[^?#\s]*)?(?:\?ref=[^&#\s]+)?\Z",
    re.ASCII,
)
_FETCH_SUCCESS = "execution_status=success\nresult_state=data_found\n"
_DIRECTORY_PREVIEW_MAX = 3600
Access = Optional[Callable[[dict[str, Any]], bool]]


def root() -> Path:
    from config import DATA_DIR
    return Path(DATA_DIR) / "lean" / "outputs"


def _path(id_: str, suffix: str) -> Path:
    if not _ID.fullmatch(str(id_ or "")):
        raise ValueError("Invalid output ID; it looks like out- followed by 24 letters and digits")
    return root() / (id_ + suffix)


def cleanup() -> None:
    with _lock:
        if not root().exists():
            return
        files = sorted(root().glob("out-*.txt"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for path in files:
            size = path.stat().st_size
            if time.time() - path.stat().st_mtime <= RETENTION and total <= MAX_STORE_BYTES:
                continue
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
            total -= size


def save(session: str, tool: str, text: str, *, untrusted: bool,
         execution_id: str = "", project_root: str = "", authority: str = "", reusable: bool = False) -> str:
    """Keep the full text; returns its ID. Very long text keeps its first 4M characters."""
    text = whole_text(text)
    item = {"id": "out-" + uuid.uuid4().hex[:24], "session_id": session, "tool": str(tool)[:80],
            "untrusted": bool(untrusted), "at": time.time(), "chars": len(text)}
    if execution_id:
        item.update(execution_id=execution_id, project_root=project_root)
    if authority:
        item.update(authority=authority, reusable=reusable)
    with _lock:
        root().mkdir(parents=True, exist_ok=True)
        cleanup()
        _path(item["id"], ".txt").write_text(text[:MAX_OUTPUT_CHARS], encoding="utf-8")
        _path(item["id"], ".json").write_text(json.dumps(item), encoding="utf-8")
    return item["id"]


def _permitted(item: dict[str, Any], access: Access) -> bool:
    return access(item) if access is not None else not item.get("authority")


def load(id_: str, session: str, *, access: Access = None) -> tuple[dict[str, Any], str]:
    with _lock:
        meta, body = _path(id_, ".json"), _path(id_, ".txt")
        if meta.is_symlink() or body.is_symlink() or not meta.is_file():
            raise FileNotFoundError("That output is no longer available; run the tool again")
        item = json.loads(meta.read_text(encoding="utf-8"))
        if item.get("session_id") != session:
            raise PermissionError("That output belongs to another chat")
        if not _permitted(item, access):
            raise PermissionError("That output is unavailable in the current project or permission context")
        if time.time() - float(item["at"]) > RETENTION:
            body.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
            raise FileNotFoundError("That output has expired; run the tool again")
        return item, body.read_text(encoding="utf-8")


def is_untrusted(id_: Any, session: str = "") -> bool:
    """Reopened web or email text stays outside content. Unknown IDs count as outside too."""
    try:
        meta = json.loads(_path(str(id_), ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return bool(meta.get("untrusted", True)) or bool(session and meta.get("session_id") != session)


def _github_directory_preview(text: str, id_: str, limit: int, objective: str) -> str | None:
    """Project a safe_web_fetch Contents API array using offsets in the stored tool result."""
    if not text.startswith(_FETCH_SUCCESS) or len(text) > MAX_OUTPUT_CHARS:
        return None
    try:
        payload, end = json.JSONDecoder().raw_decode(text, len(_FETCH_SUCCESS))
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    source = payload.get("url")
    content_type = payload.get("content_type")
    structured = payload.get("json_ld")
    if (not isinstance(source, str) or not _GITHUB_CONTENTS.fullmatch(source)
            or not isinstance(content_type, str) or "json" not in content_type.casefold()
            or not isinstance(structured, list) or len(structured) != 1
            or not isinstance(structured[0], list) or not 0 < len(structured[0]) <= 1000):
        return None

    # SafePageResult serializes the whole envelope in a canonical form. Verify each raw span
    # before emitting its offset. read_output offsets index that same serialized text.
    marker = '"json_ld": [['
    start = text.find(marker, len(_FETCH_SUCCESS), end)
    if start < 0:
        return None
    cursor = start + len(marker)
    entries = []
    for row in structured[0]:
        if not isinstance(row, dict):
            return None
        path, kind = row.get("path"), row.get("type")
        if not isinstance(path, str) or not path or kind not in ("file", "dir", "symlink", "submodule"):
            return None
        try:
            encoded = json.dumps(row, ensure_ascii=False, sort_keys=True)
        except (ValueError, RecursionError):
            return None
        if len(encoded) > READ_MAX or not text.startswith(encoded, cursor):
            return None
        entries.append((path, kind, cursor, len(encoded)))
        cursor += len(encoded) + 2  # canonical separator ", "

    if objective:
        from agent.search_rank import query_terms, tokens

        terms = set(query_terms(objective))
        entries.sort(key=lambda entry: -len(terms.intersection(tokens(entry[0]))))

    # The trailing quality, note and notebook reference belong to the tool envelope.
    # Some responses don't contain pagination metadata. A count is only for this response.
    metadata = payload.get("metadata")
    footer = (f"\nMetadata: {json.dumps(metadata, ensure_ascii=False)}" if metadata else "") + text[end:]
    intro = (f"{_FETCH_SUCCESS}The full tool output is saved as {id_}: use read_output for exact entries and "
             f"original metadata. Each @offset:length gives read_output's offset and length.\nGitHub directory source: {source}\n")
    count_note = f" of {len(entries)} entries in this response. Directory completeness is unverified."
    available = min(limit, _DIRECTORY_PREVIEW_MAX) - len(intro) - len(footer) - len(count_note) - len("Showing 1000\n")
    lines = []
    for path, kind, offset, length in entries:
        line = f"\n- {kind} {json.dumps(path)} @{offset}:{length}"
        if len(line) > available:
            continue
        lines.append(line)
        available -= len(line)
    if not lines:
        return None
    projected = intro + f"Showing {len(lines)}" + count_note + "".join(lines) + footer
    return projected if len(projected) < len(text) else None


def preview(text: str, id_: str, limit: int, *, tool: str = "", objective: str = "") -> str:
    """Project supported tool results; otherwise keep the head and tail around the handle."""
    if tool == "safe_web_fetch":
        projected = _github_directory_preview(text, id_, limit, objective)
        if projected is not None:
            return projected
    head, tail = text[: limit // 3], text[-(limit * 2) // 3:]
    return (f"{head}\n…[{len(text) - len(head) - len(tail):,} characters in the middle are not shown. The full "
            f"output ({len(text):,} characters) is saved as {id_}: use read_output with that id and an offset, "
            f"or a query to find lines]…\n{tail}")


def saved_in(session: str, limit: int = 6, *, access: Access = None) -> list[dict[str, Any]]:
    """This chat's saved outputs, newest first (metadata only)."""
    rows: list[dict[str, Any]] = []
    with _lock:
        if not root().exists():
            return []
        for meta in root().glob("out-*.json"):
            try:
                item = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (item.get("session_id") == session and time.time() - float(item.get("at") or 0) <= RETENTION
                    and _permitted(item, access)):
                rows.append(item)
    rows.sort(key=lambda item: -float(item.get("at") or 0))
    return rows[:limit]


def continuation_refs(session: str, execution: str, project_root: str, *, access: Access = None) -> list[str]:
    """Legacy outputs and compaction snapshots lack evidence of the originating execution."""
    if not session or not execution or not project_root:
        return []
    try:
        rows = saved_in(session, limit=4, access=lambda row: (
            row.get("execution_id") == execution and row.get("project_root") == project_root
            and _ID.fullmatch(str(row.get("id") or "")) is not None and _permitted(row, access)
        ))
    except (OSError, TypeError, ValueError, AttributeError):
        return []
    return [row["id"] for row in rows]


def _unknown(session: str, reason: str, access: Access) -> ValueError:
    """A wrong ID answered with the facts: this chat's real outputs, or that there are none.

    Models guess IDs (the owner's session f75dae98 called read_output with invented 16- and 64-character
    IDs at the start of a turn, then spent 70 more calls looking around). The real list ends the guessing.
    """
    rows = saved_in(session, access=access)
    if not rows:
        return ValueError(f"{reason}. This chat has no saved outputs: read_output only reopens an ID that a tool "
                          "result gave you (\"saved as out-…\"). Run the tool that produces what you need instead.")
    listed = "; ".join(f"{row['id']} ({row.get('tool')}, {int(row.get('chars') or 0):,} characters, "
                       f"{max(0, int((time.time() - float(row.get('at') or 0)) // 60))} min ago)" for row in rows)
    return ValueError(f"{reason}. This chat's saved outputs, newest first: {listed}. Use one of these IDs exactly, "
                      "or run the tool again.")


def read(session: str, args: dict[str, Any], *, access: Access = None) -> str:
    raw = str(args.get("id") or "").strip()
    if re.fullmatch(r"out-[A-Za-z0-9]{1,128}", raw) and not _ID.fullmatch(raw):
        raise _unknown(session, f"{raw} is not an output ID from this chat", access)
    try:
        item, text = load(raw, session, access=access)
    except FileNotFoundError as exc:
        if "expired" in str(exc):
            raise
        raise _unknown(session, f"{raw} is not an output ID from this chat", access) from None
    query = str(args.get("query") or "").strip()
    if query:
        needle = query.casefold()
        hits = [f"{n}: {line[:400]}" for n, line in enumerate(text.splitlines(), 1) if needle in line.casefold()]
        shown = hits[:200]
        more = f"\n…{len(hits) - len(shown)} more matching lines; narrow the query" if len(hits) > len(shown) else ""
        return (f"{item['id']} ({item['tool']}, {item['chars']:,} characters): {len(hits)} lines contain "
                f"{query!r}\n" + ("\n".join(shown) or "(no matches)") + more)
    try:
        offset = max(0, int(args.get("offset") or 0))
        length = min(READ_MAX, max(1, int(args.get("length") or READ_DEFAULT)))
    except (TypeError, ValueError):
        raise ValueError("offset and length must be whole numbers of characters") from None
    part = text[offset:offset + length]
    end = offset + len(part)
    rest = f" Next: offset {end}." if end < len(text) else " This is the end."
    return f"{item['id']} ({item['tool']}), characters {offset:,}–{end:,} of {len(text):,}.{rest}\n{part}"


def tool(session: str, *, access: Access = None):
    from agent.lean.toolbox import NativeTool
    return NativeTool(
        "read_output",
        "Read more of a long tool result saved as out-…: a slice by character offset, or the lines that contain a query.",
        {"type": "object", "properties": {
            "id": {"type": "string", "description": "The out-… ID from the shortened result."},
            "offset": {"type": "integer", "description": "First character to show (default 0)."},
            "length": {"type": "integer", "description": f"Characters to show, up to {READ_MAX} (default {READ_DEFAULT})."},
            "query": {"type": "string", "description": "Show only lines containing this text, with line numbers."}},
         "required": ["id"]},
        lambda args: read(session, args, access=access), parallel_safe=True, always=True)
