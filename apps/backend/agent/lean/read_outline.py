"""What stays of a file the agent read once the context window can't hold it any more.

A 16K window holds the system prompt, the tools and about one source file. When a turn works across several files
(the owner's GTA clone, 19 November 2026: five files of 30-180 lines), every earlier read was trimmed to its first
250-1,500 characters, so the model read the same files again and again: 37 of 49 steps were re-reads, each one
followed by another compaction. The head of a file is the least useful part to keep. Its shape is the useful part:
how long it is and which classes and functions start on which line. With that, the model can read the twenty lines
it needs (offset/limit) instead of the whole file again.

Everything here works on the tool result's own text (``coding.file_read``'s "<path> (N lines)" header and numbered
lines), so it's deterministic and never touches the disk.
"""
from __future__ import annotations

import re
from typing import Optional

# "<path> (<N> lines)" then "<n>| <text>" lines: agent/lean/coding.py file_read.
_HEADER = re.compile(r"^(?P<path>.+?) \((?P<lines>\d+) lines\)\s*$")
_NUMBERED = re.compile(r"^\s*(?P<n>\d+)\| ?(?P<text>.*)$")

# A definition worth naming, by family. Indented methods count (that is where a class's work is), control-flow
# keywords don't.
_DEFINITIONS = [
    # Python
    re.compile(r"^\s*(?:async\s+)?def\s+(?P<name>\w+)\s*\("),
    re.compile(r"^\s*class\s+(?P<name>\w+)"),
    # JavaScript / TypeScript
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(?P<name>\w+)"),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*(?P<name>\w+)\s*\("),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(?P<name>\w+)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|\w+\s*=>)"),
    re.compile(r"^\s*(?:static\s+|async\s+|get\s+|set\s+)*(?P<name>[A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{\s*$"),
    # Go, Rust, shell
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(?P<name>\w+)\s*\("),
    re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(?P<name>\w+)"),
    re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait|impl)\s+(?P<name>\w+)"),
    re.compile(r"^\s*(?:function\s+)?(?P<name>[\w-]+)\s*\(\)\s*\{"),
]
_NOT_NAMES = {"if", "for", "while", "switch", "catch", "return", "else", "do", "try", "with", "function", "new"}
# HTML: what the page loads and what it's built from.
_HTML_SCRIPT = re.compile(r"""<script[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_HTML_ID = re.compile(r"""<(\w+)[^>]*\bid\s*=\s*["']([^"']+)["']""", re.I)
_HTML_INLINE = re.compile(r"<script(?![^>]*\bsrc\b)[^>]*>", re.I)


def parse(content: str) -> Optional[tuple[str, int, list[tuple[int, str]]]]:
    """(path, total lines, numbered lines) from a file_read result, or None if it isn't one."""
    lines = str(content or "").splitlines()
    if not lines:
        return None
    head = _HEADER.match(lines[0].strip())
    if not head:
        return None
    numbered: list[tuple[int, str]] = []
    for line in lines[1:]:
        match = _NUMBERED.match(line)
        if match:
            numbered.append((int(match.group("n")), match.group("text")))
    if not numbered:
        return None
    return head.group("path"), int(head.group("lines")), numbered


def outline(numbered: list[tuple[int, str]], path: str = "", limit: int = 24) -> list[str]:
    """'L12 class Game', 'L30 update()' … for the definitions in what was read; HTML: scripts and element ids."""
    entries: list[str] = []
    html = path.lower().endswith((".html", ".htm"))
    for n, text in numbered:
        if html:
            for src in _HTML_SCRIPT.findall(text):
                entries.append(f"L{n} script {src}")
            if _HTML_INLINE.search(text):
                entries.append(f"L{n} inline script")
            for tag, ident in _HTML_ID.findall(text):
                entries.append(f"L{n} <{tag.lower()} id={ident}>")
        else:
            for pattern in _DEFINITIONS:
                match = pattern.match(text)
                if not match or match.group("name") in _NOT_NAMES:
                    continue
                kind = "class " if re.match(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\b", text) else ""
                entries.append(f"L{n} {kind}{match.group('name')}" + ("" if kind else "()"))
                break
        if len(entries) >= limit:
            entries.append("…")
            break
    return entries


# A top-level name bound to a bracket that closes many lines later: a data table (PRODUCTS = {…}), worth one entry.
_DATA_START = re.compile(r"^(?:export\s+)?(?:const\s+|let\s+|var\s+)?(?P<name>[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*[\[{(]\s*$")
_DATA_MIN_LINES = 20


def file_map(lines: list[str], path: str = "", limit: int = 48) -> list[str]:
    """The whole file's shape, in line order: definitions ('L512 unit_price_cents()') and long top-level data blocks
    ('L19-505 PRODUCTS'). For a long file read without a range (coding.file_read, lean_read_outline_first)."""
    numbered = list(enumerate(lines, start=1))
    entries: list[tuple[int, str]] = []
    skip_until = 0
    for n, text in numbered:
        if n <= skip_until:
            continue
        data = _DATA_START.match(text)
        if data:
            closer = {"{": "}", "[": "]", "(": ")"}[text.rstrip()[-1]]
            end = next((m for m, line in numbered[n:] if line.startswith(closer)), 0)
            if end and end - n + 1 >= _DATA_MIN_LINES:
                entries.append((n, f"L{n}-{end} {data.group('name')}"))
                skip_until = end
                continue
        found = outline([(n, text)], path, limit=2)
        if found:
            entries.append((n, found[0]))
    if len(entries) > limit:
        entries = _families(entries)
    names = [entry for _, entry in entries]
    if len(names) > limit:
        names = names[:limit] + [f"… {len(names) - limit} more (file_search finds them)"]
    return names


_ENTRY = re.compile(r"^L(?P<first>\d+)(?:-\d+)? (?P<kind>class )?(?P<name>[\w$]+)(?P<call>\(\))?$")


def _family(name: str) -> str:
    """reorder_point_07 → reorder_point, tax_note_north_coast → tax_note: generated variants of one thing."""
    stem = re.sub(r"_?\d+$", "", name)
    tokens = stem.split("_")
    return "_".join(tokens[:2]) if len(tokens) > 2 else stem


def _families(entries: list[tuple[int, str]], least: int = 4) -> list[tuple[int, str]]:
    """Over the limit, each family of ≥ `least` look-alike definitions becomes one 'L53-448 tax_note_* ×20' entry
    (RR1's pricing.py: 40 generated tax notes and footers pushed order_total_cents, the code that mattered, past the
    map's limit)."""
    groups: dict[str, list[tuple[int, str]]] = {}
    for n, entry in entries:
        match = _ENTRY.match(entry)
        if match and match.group("call"):
            groups.setdefault(_family(match.group("name")), []).append((n, entry))
    big = {key: rows for key, rows in groups.items() if len(rows) >= least}
    out: list[tuple[int, str]] = []
    for n, entry in entries:
        match = _ENTRY.match(entry)
        key = _family(match.group("name")) if match and match.group("call") else ""
        if key in big:
            rows = big[key]
            if n == rows[0][0]:
                out.append((n, f"L{rows[0][0]}-{rows[-1][0]} {key}_*() ×{len(rows)}"))
            continue
        out.append((n, entry))
    return out


READ_AGAIN = "To look at code again, read only the lines you need (file_read with offset and limit)."


def summary(content: str, note: str, max_chars: int = 900, advice: str = READ_AGAIN) -> Optional[str]:
    """The trimmed form of a file_read result: path, size, the range read and its outline. None if not a read."""
    parsed = parse(content)
    if parsed is None:
        return None
    path, total, numbered = parsed
    first, last = numbered[0][0], numbered[-1][0]
    span = "all of it" if first == 1 and last >= total else f"lines {first}-{last}"
    # A map read (file_map) keeps the whole file's map, not just the outline of the opening lines it showed.
    mapped = next((line[5:] for line in str(content).splitlines() if line.startswith("Map: ")), "")
    entries = mapped.split(" · ") if mapped else outline(numbered, path)
    text = f"{path} ({total} lines; you read {span}) …[{note}]"
    if entries:
        shown = ""
        for entry in entries:
            candidate = (shown + " · " if shown else "") + entry
            if len(text) + len(candidate) + 120 > max_chars:
                shown += " · …"
                break
            shown = candidate
        text += f"\nOutline: {shown}"
    text += "\n" + advice
    return text if len(text) < len(content) else None


_SUMMARY = re.compile(r"^.+ \(\d+ lines; you read [^)]*\) …\[")


def is_summary(content: str) -> bool:
    """True for text summary() wrote (a trimmed read), so it isn't cut down to its first characters."""
    return bool(_SUMMARY.match(str(content or "")))


def read_path(content: str) -> str:
    """The path a file_read result is for, or ''."""
    parsed = parse(content)
    return parsed[0] if parsed else ""


_TAGS = ("html", "body", "script", "style")
_BRACE_CODE = (".js", ".mjs", ".ts", ".tsx", ".jsx", ".css", ".json", ".c", ".h", ".cpp", ".java", ".cs", ".go",
               ".rs", ".swift", ".kt", ".php")


def _strip_code(body: str) -> str:
    """Code without comments and string literals, for counting braces. Brace languages only."""
    body = re.sub(r"(?s)/\*.*?\*/|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`(?:\\.|[^`\\])*`", "", body)
    # Regex literals after an operator or opening bracket: /[{]/ held a brace (PR #349 review r2).
    body = re.sub(r"(?<=[=(,:!&|?{};\[\n])\s*/(?![/*\s])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*", "", body)
    return re.sub(r"(?<![:\\])//[^\n]*", "", body)


def still_lacks(path: str, text: str) -> list[str]:
    """What a file being written visibly still lacks, from its text alone: page sections opened and never closed,
    more { than }, a last line that stops on an opener or a comma. Conservative: a wrong "lacks" invites junk
    appended to a finished file (PR #349 review r1 found 9 such claims on 20 complete files), so ( and [ and prose
    are not counted (A2.0: the owner's zombie page stopped at 546 lines, unfinished)."""
    lacks: list[str] = []
    body = str(text or "")
    lower = path.lower()
    html = lower.endswith((".html", ".htm")) or "<html" in body[:2000].lower()
    if html:
        page = re.sub(r"(?s)<!--.*?-->", "", body).lower()
        for tag in _TAGS:
            opened = len(re.findall(rf"<{tag}(?=[\s>/])", page))
            closed = len(re.findall(rf"<\\?/{tag}\s*>", page))
            if opened > closed:
                lacks.append(f"</{tag}>")
        scripts = "\n".join(re.findall(r"(?is)<script(?![^>]*\bsrc\b)[^>]*>(.*?)(?:</script>|$)", body))
        code = _strip_code(scripts)
    elif lower.endswith(_BRACE_CODE):
        code = _strip_code(body)
    else:
        code = ""
    gap = code.count("{") - code.count("}")
    if gap > 0:
        lacks.append(f"{gap} closing }}")
    last = body.rstrip().rsplit("\n", 1)[-1].rstrip()
    if code and last.endswith(("{", "(", "[", ",", "=", "&&", "||", "+")):
        lacks.append(f"the rest of its last line ({last.strip()[-60:]!r})")
    return lacks
