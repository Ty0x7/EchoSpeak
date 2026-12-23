"""Structured file changes for clients that preview edits (the terminal's diff blocks, approval diffs).

A ``file_change`` record says what a file tool changed (``status: applied``, on ``tool_end.meta``) or
would change (``status: proposed``, on ``approval_request``), with numbered hunks instead of the
model-facing difflib text. It is bounded and redacted, and building it never changes anything:

- a snapshot is read before the tool runs and the record is computed from the file on disk after it,
  so it shows what really happened (not what the tool said);
- a proposal is computed from the call's arguments and the current file, as a dry run.

Fields: change_id, tool_call_id, op (create | edit | write | delete | move), path (absolute),
display_path (relative to the project or file root), move_from, language, hunks
[{old_start, old_lines, new_start, new_lines, lines: [[tag, text]]}] with tag " ", "-" or "+" and 3
lines of context, added, removed, total_lines, truncated, too_large, binary, withheld_reason, status,
and base_sha256 (proposals: the file the preview was computed from).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from loguru import logger

from agent.lean.secret_files import is_secret_path, mask_content, names_secrets

TRACKED = frozenset({"file_edit", "file_write", "file_delete", "file_move"})
# Tools that replace or remove the whole file: approved for the content the card showed (loop._approve compares).
WHOLE_FILE = frozenset({"file_write", "file_delete"})
CONTEXT = 3
MAX_DIFF_LINES = 400          # rows across all hunks (Claude Code's MAX_LINES_PER_FILE)
MAX_LINE_CHARS = 200
MAX_RECORD_BYTES = 64 * 1024
MAX_READ_BYTES = 2_000_000    # coding.MAX_FILE_BYTES: larger files are not read for a preview
MAX_HASH_BYTES = 64_000_000   # content_mark: larger files (a model, a video) are told apart by size and save time
MAX_DIFF_BYTES = 512 * 1024   # either side larger than this: too_large (difflib is quadratic at worst)

LANGUAGES = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".jsx": "jsx", ".ts": "typescript", ".tsx": "tsx", ".json": "json", ".md": "markdown", ".rs": "rust",
    ".go": "go", ".java": "java", ".kt": "kotlin", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp",
    ".hpp": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php", ".sh": "bash", ".bash": "bash", ".zsh": "bash",
    ".fish": "fish", ".ps1": "powershell", ".html": "html", ".htm": "html", ".css": "css", ".scss": "scss",
    ".toml": "toml", ".yaml": "yaml", ".yml": "yaml", ".ini": "ini", ".cfg": "ini", ".sql": "sql", ".lua": "lua",
    ".swift": "swift", ".vue": "vue", ".svelte": "svelte", ".xml": "xml", ".txt": "text", ".csv": "text",
}
_NAMES = {"dockerfile": "docker", "makefile": "make", "cmakelists.txt": "cmake"}


def language_of(path: str | Path) -> str:
    p = Path(str(path))
    return _NAMES.get(p.name.lower()) or LANGUAGES.get(p.suffix.lower(), "")


def display_path(path: Path, root: str = "") -> str:
    """Project-relative when inside the project (or file root), else ~-relative, else absolute."""
    for base in (root, _file_root()):
        if not base:
            continue
        try:
            rel = path.relative_to(Path(base).expanduser().resolve())
            text = rel.as_posix()
            if text and text != ".":
                return text
        except (ValueError, OSError):
            continue
    try:
        home = Path.home().resolve()
        return "~/" + path.relative_to(home).as_posix()
    except (ValueError, OSError, RuntimeError):
        return str(path)


def _file_root() -> str:
    try:
        from agent.tools import _file_tool_root

        return str(_file_tool_root())
    except Exception:
        return ""


# ── reading ──────────────────────────────────────────────────────────
@dataclass
class Side:
    exists: bool = False
    text: Optional[str] = None
    binary: bool = False
    too_large: bool = False
    folder: bool = False
    link: bool = False      # a symlink being moved or deleted itself; what it leads to stays
    sha256: str = ""


def read_side(path: Optional[Path]) -> Side:
    if path is None:
        return Side()
    try:
        if not path.exists():
            return Side()
        if path.is_dir():
            return Side(exists=True, folder=True)
        size = path.stat().st_size
        if size > MAX_READ_BYTES:
            return Side(exists=True, too_large=True)
        data = path.read_bytes()
    except OSError:
        return Side(exists=True, too_large=True)
    digest = hashlib.sha256(data).hexdigest()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return Side(True, data.decode("utf-16"), sha256=digest)
        except UnicodeDecodeError:
            pass
    if b"\x00" in data[:4096]:
        return Side(exists=True, binary=True, sha256=digest)
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return Side(True, data.decode(encoding), sha256=digest)
        except UnicodeDecodeError:
            continue
    return Side(exists=True, binary=True, sha256=digest)


def _item_side(path: Optional[Path]) -> Side:
    """What moving or deleting ``path`` acts on: for a symlink the link, not the file it leads to."""
    if path is not None and path.is_symlink():
        return Side(exists=True, link=True)
    return read_side(path)


def file_digest(path: Path) -> str:
    """The file's sha256, read in pieces."""
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def content_mark(path: Path) -> str:
    """What tells whether a file changed while its card was open: "" when it isn't there, "folder", its sha256, where
    a link leads (only deleting one acts on the link itself), or for a very large or unreadable file its identity,
    size and times. The change time (ctime) also shows an edit whose save time was put back."""
    try:
        if path.is_symlink():
            return f"link: {os.readlink(path)}"
        if path.is_dir():
            return "folder"
        stat = path.stat()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        return f"unreadable: {exc.errno}"
    if stat.st_size <= MAX_HASH_BYTES and path.is_file():
        try:
            return file_digest(path)
        except OSError:
            pass
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}"


def still_as_shown(record: Optional[dict[str, Any]]) -> bool:
    """Whether the file still holds exactly what this proposed change was computed from (saving it unchanged is fine)."""
    if not record or record.get("op") == "move":  # a move's hash is of the file at its old place
        return False
    shown = str(record.get("base_sha256") or "")
    return bool(shown) and content_mark(Path(str(record["path"]))) == shown


# ── the record ───────────────────────────────────────────────────────
def _clip(line: str) -> tuple[str, bool]:
    line = line.rstrip("\r\n")
    if len(line) > MAX_LINE_CHARS:
        return line[:MAX_LINE_CHARS] + "…", True
    return line, False


def hunks_of(before: str, after: str, context: int = CONTEXT) -> tuple[list[dict[str, Any]], int, int, bool]:
    """(hunks, added, removed, truncated). Counts cover the whole change even when the hunks are capped."""
    a, b = before.splitlines(), after.splitlines()
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in {"replace", "delete"}:
            removed += i2 - i1
        if tag in {"replace", "insert"}:
            added += j2 - j1
    hunks: list[dict[str, Any]] = []
    rows = 0
    size = 0
    truncated = False
    for group in matcher.get_grouped_opcodes(context):
        if rows >= MAX_DIFF_LINES or size >= MAX_RECORD_BYTES - 4096:
            truncated = True
            break
        first, last = group[0], group[-1]
        hunk: dict[str, Any] = {"old_start": first[1] + 1, "old_lines": last[2] - first[1],
                                "new_start": first[3] + 1, "new_lines": last[4] - first[3], "lines": []}
        if hunk["old_lines"] == 0:
            hunk["old_start"] = first[1]      # unified-diff convention for an empty side
        if hunk["new_lines"] == 0:
            hunk["new_start"] = first[3]
        out = hunk["lines"]
        for tag, i1, i2, j1, j2 in group:
            pieces: list[tuple[str, str]] = []
            if tag == "equal":
                pieces = [(" ", x) for x in a[i1:i2]]
            else:
                pieces = [("-", x) for x in a[i1:i2]] + [("+", x) for x in b[j1:j2]]
            for sign, text in pieces:
                if rows >= MAX_DIFF_LINES or size >= MAX_RECORD_BYTES - 4096:
                    truncated = True
                    break
                clipped, cut = _clip(text)
                truncated = truncated or cut
                out.append([sign, clipped])
                rows += 1
                size += len(clipped.encode("utf-8", "replace")) + 8
        if out:
            hunks.append(hunk)
    return hunks, added, removed, truncated


def build(*, path: Path, op: str, before: Side, after: Side, root: str = "", status: str = "applied",
          move_from: Optional[Path] = None, withheld_reason: str = "", secret: bool = False) -> dict[str, Any]:
    record: dict[str, Any] = {
        "change_id": "chg_" + uuid.uuid4().hex[:12],
        "op": op,
        "path": str(path),
        "display_path": display_path(path, root),
        "language": language_of(path),
        "hunks": [],
        "added": 0,
        "removed": 0,
        "total_lines": 0,
        "truncated": False,
        "too_large": bool(before.too_large or after.too_large),
        "binary": bool(before.binary or after.binary),
        "status": status,
    }
    if move_from is not None:
        record["move_from"] = display_path(move_from, root)
    reason = withheld_reason
    if before.link:
        reason = reason or "a link; what it leads to is not touched"
    elif before.folder or after.folder:
        reason = reason or "a folder"
    elif record["binary"]:
        reason = reason or "a binary file"
    elif record["too_large"]:
        reason = reason or "too large to show"
    if not reason:
        old, new = before.text or "", after.text or ""
        if len(old.encode("utf-8", "replace")) > MAX_DIFF_BYTES or len(new.encode("utf-8", "replace")) > MAX_DIFF_BYTES:
            record["too_large"] = True
            reason = "too large to show"
        else:
            hunks, added, removed, truncated = hunks_of(old, new)
            if secret or is_secret_path(str(path)) or (move_from is not None and is_secret_path(str(move_from))):
                # The record goes on the event stream, which is saved: a secrets file's lines as a read shows them.
                for hunk in hunks:
                    hunk["lines"] = [[sign, mask_content(line)] for sign, line in hunk["lines"]]
            record.update(hunks=hunks, added=added, removed=removed, truncated=truncated,
                          total_lines=len(new.splitlines()) if op != "delete" else len(old.splitlines()))
    if reason:
        record["withheld_reason"] = reason
    if status == "proposed":
        record["base_sha256"] = before.sha256
    return _safe(record)


def _safe(record: dict[str, Any]) -> dict[str, Any]:
    """Redact configured secrets, then hold the record to its byte budget."""
    try:
        from agent.lean.policy import redact_payload

        record = redact_payload(record)
    except Exception:
        logger.debug("file_change redaction failed; withholding the diff", exc_info=True)
        record = {**record, "hunks": [], "withheld_reason": "could not be checked for secrets"}
    while record["hunks"] and len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > MAX_RECORD_BYTES:
        record["hunks"] = record["hunks"][:-1]
        record["truncated"] = True
    return record


# ── applied changes: snapshot before, record after ───────────────────
@dataclass
class Snapshot:
    name: str
    path: Optional[Path]
    before: Side = field(default_factory=Side)
    source: Optional[Path] = None          # file_move
    source_before: Side = field(default_factory=Side)
    secret: bool = False                   # the call names a secrets file, or a link to one


def _resolve(raw: Any) -> Optional[Path]:
    value = str(raw or "").strip()
    if not value:
        return None
    try:
        from agent.tools import _safe_file_path

        return _safe_file_path(value)
    except Exception:
        return None


def _resolve_item(raw: Any) -> Optional[Path]:
    """The item file_delete or file_move acts on (agent.tools._safe_item_path): a symlink stays the link."""
    value = str(raw or "").strip()
    try:
        from agent.tools import _safe_item_path

        return _safe_item_path(value)
    except Exception:
        return None


def _move_ends(args: dict[str, Any]) -> tuple[Optional[Path], Optional[Path]]:
    """(source, where file_move puts it: inside the destination when that is a folder)."""
    src = _resolve_item(args.get("src") or args.get("source"))
    raw = str(args.get("dst") or args.get("destination") or "").strip()
    if src is None:
        return None, _resolve(raw)
    try:
        from agent.tools import _landing_path

        return src, _landing_path(src.name, raw, move=True)
    except Exception:
        return src, None


def replaced_file(name: str, args: dict[str, Any], root: str = "") -> str:
    """The existing file this file_move or file_copy would replace, or "" when it replaces nothing or will be refused."""
    if name not in {"file_move", "file_copy"}:
        return ""
    from agent.tools import (FileMoveArgs, _candidate_file_path, _file_tool_root, _landing_path, _landing_refusal,
                             _safe_file_path, _safe_item_path)

    call = FileMoveArgs.model_validate(args)  # as the tool reads them: overwrite="false" is not an overwrite
    move = name == "file_move"
    item = (_safe_item_path if move else _safe_file_path)(call.src)
    if not call.overwrite or item is None:
        return ""
    # The name it lands under is the tool's own: a copied link's contents go under the link's name.
    given = item.name if move else _candidate_file_path(call.src, _file_tool_root()).name
    final = _landing_path(item.name if given in {"", ".."} else given, call.dst, move=move)
    # A move onto a link replaces the link, and the file it leads to stays.
    if final is None or not item.exists() or not final.is_file() or (move and final.is_symlink()):
        return ""
    return "" if _landing_refusal(item, final, True, "move") else display_path(final, root)


def call_path(name: str, args: dict[str, Any]) -> Optional[Path]:
    """The path a proposed change records for this call, as it resolves now. Call inside the tool context."""
    if name == "file_move":
        return _move_ends(args)[1]
    return (_resolve_item if name == "file_delete" else _resolve)(args.get("path") or args.get("file_path"))


def snapshot(name: str, args: dict[str, Any]) -> Optional[Snapshot]:
    """The file(s) a tracked call touches, read before it runs. Call inside the tool context."""
    if name not in TRACKED or not isinstance(args, dict):
        return None
    secret = names_secrets(args)
    if name == "file_move":
        src, dst = _move_ends(args)
        if dst is None:
            return None
        return Snapshot(name, dst, _item_side(dst), src, _item_side(src), secret=secret)
    if name == "file_delete":
        path = _resolve_item(args.get("path") or args.get("file_path"))
        return Snapshot(name, path, _item_side(path), secret=secret) if path is not None else None
    path = _resolve(args.get("path") or args.get("file_path"))
    if path is None:
        return None
    return Snapshot(name, path, read_side(path), secret=secret)


def applied(snap: Optional[Snapshot], root: str = "") -> Optional[dict[str, Any]]:
    """What the call changed on disk. None when nothing changed or it can't be told."""
    if snap is None or snap.path is None:
        return None
    try:
        after = read_side(snap.path)
        if snap.name == "file_move":
            return build(path=snap.path, op="move", before=snap.source_before, after=after, root=root, secret=snap.secret,
                         move_from=snap.source)
        if snap.name == "file_delete":
            if after.exists:
                return None
            return build(path=snap.path, op="delete", before=snap.before, after=Side(), root=root, secret=snap.secret)
        if not after.exists:
            return None
        if snap.before.exists and snap.before.sha256 and snap.before.sha256 == after.sha256:
            return None   # nothing changed
        op = "edit" if snap.name == "file_edit" else ("write" if snap.before.exists else "create")
        return build(path=snap.path, op=op, before=snap.before, after=after, root=root, secret=snap.secret)
    except Exception:
        logger.debug("file_change for {} failed", snap.name, exc_info=True)
        return None


# ── proposed changes: a dry run for the approval card ────────────────
_ENCODING = ("the file isn't UTF-8 and its encoding can't be told for certain, so the edit will fail without changing "
             "the file")
_NOTHING = "the new text is the same as what the file already has, so the edit will change nothing"


def _proposed_edit(text: str, args: dict[str, Any], unknown_encoding: bool = False) -> tuple[Optional[str], str]:
    from agent.lean.coding import _loose_match, _safe_in_any_encoding, as_in_file

    old = str(args.get("old_text") if args.get("old_text") is not None else args.get("old_string") or "")
    new = str(args.get("new_text") if args.get("new_text") is not None else args.get("new_string") or "")
    if not old:
        return None, "the edit names no text to replace"
    if old == new:
        return None, _NOTHING
    old, new = as_in_file(text, old, new)
    count = text.count(old)
    if count == 1 or (count > 1 and args.get("replace_all")):
        updated = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
        if updated == text:
            return None, _NOTHING
        if unknown_encoding and not _safe_in_any_encoding(text, old, new):
            return None, _ENCODING
        return updated, ""
    if count > 1:
        return None, f"the text to replace appears {count} times; the edit will ask for a unique match"
    try:
        updated, _how, places = _loose_match(text, old, new)
    except Exception:
        updated, places = None, 0
    if updated is not None:
        if updated == text:
            return None, _NOTHING
        if unknown_encoding and not _safe_in_any_encoding(text, text, updated):
            return None, _ENCODING
        return updated, ""
    if places > 1:
        return None, "the text to replace matches several places"
    return None, "the text to replace wasn't found, so the edit will fail without changing the file"


def lost_work(record: Optional[dict[str, Any]]) -> str:
    """Why a proposed write or edit would destroy existing work, or "" when it wouldn't.

    Ordinary edits don't ask in the default approval mode, but the harness promises the model (and
    the owner) that deleting or overwriting work does. An empty write is a delete by another name: in
    the harness evaluation the model, refused `rm old_report.txt`, wrote "" to it instead, and an
    "overwrite budget.csv with an empty file" request ran without a card.
    """
    if not record or record.get("op") not in {"write", "edit"} or record.get("status") != "proposed":
        return ""
    name = record.get("display_path") or record.get("path") or "the file"
    if record.get("op") == "write" and (record.get("binary") or record.get("too_large")):
        return f"this overwrites {name}, which is too large or not text to show the change"
    added, removed, total = int(record.get("added") or 0), int(record.get("removed") or 0), int(record.get("total_lines") or 0)
    before = total - added + removed
    if before <= 0 or record.get("withheld_reason"):
        return ""
    if total == 0:
        return f"this empties {name} ({before} line{'s' if before != 1 else ''} now)"
    if removed >= 5 and removed >= 0.5 * before and removed > 2 * added:
        return f"this removes {removed} of the {before} lines in {name}"
    return ""


def proposed(name: str, args: dict[str, Any], root: str = "") -> Optional[dict[str, Any]]:
    """What this call would change, computed from its arguments and the current file. Never writes."""
    if name not in TRACKED or not isinstance(args, dict):
        return None
    try:
        secret = names_secrets(args)
        if name == "file_move":
            src, dst = _move_ends(args)
            if dst is None:
                return None
            side = _item_side(src)
            return build(path=dst, op="move", before=side, after=side, root=root, secret=secret, status="proposed", move_from=src)
        path = call_path(name, args)
        if path is None:
            return None
        before = _item_side(path) if name == "file_delete" else read_side(path)
        if name == "file_delete":
            return build(path=path, op="delete", before=before, after=Side(), root=root, secret=secret, status="proposed")
        if name == "file_write":
            try:
                from agent.tools import strip_echo_file_wrapper

                body = strip_echo_file_wrapper(str(args.get("content") or ""))
            except Exception:
                body = str(args.get("content") or "")
            from agent.lean.overwrite_scope import write_appends

            if write_appends(args) and before.exists:
                from agent.tools import append_text
                new_text = append_text(before.text or "", body)[0]  # what file_write will actually write
            else:
                new_text = body
            op = "write" if before.exists else "create"
            if before.exists and before.text is None:
                return build(path=path, op=op, before=before, after=Side(), root=root, secret=secret, status="proposed")
            return build(path=path, op=op, before=before, after=Side(True, new_text), root=root, secret=secret, status="proposed")
        # file_edit
        if not before.exists:
            return build(path=path, op="edit", before=before, after=Side(), root=root, secret=secret, status="proposed",
                         withheld_reason="the file doesn't exist, so the edit will fail")
        if before.text is None:
            return build(path=path, op="edit", before=before, after=Side(), root=root, secret=secret, status="proposed",
                         withheld_reason="the file is larger than 2 MB or can't be read, so the edit will fail without "
                                         "changing it" if before.too_large else "")
        from agent.lean.coding import _UNKNOWN, _read_encoded

        _text, encoding, unreadable = _read_encoded(path)
        updated, problem = ((None, "the file can't be read as text, so the edit will fail without changing it") if unreadable
                            else _proposed_edit(before.text, args, encoding == _UNKNOWN))
        if updated is None:
            return build(path=path, op="edit", before=before, after=before, root=root, secret=secret, status="proposed",
                         withheld_reason=problem)
        return build(path=path, op="edit", before=before, after=Side(True, updated), root=root, secret=secret, status="proposed")
    except Exception:
        logger.debug("Proposed file_change for {} failed", name, exc_info=True)
        return None
