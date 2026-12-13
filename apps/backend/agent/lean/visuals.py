"""Free-form SVG and HTML visuals in replies: the ```visual block, its content policy, and the figures check.

A reply may carry up to three blocks like this:

    ```visual
    title: Monthly spending, January to June 2026
    text: Spending rose from $1,240 in January to $1,610 in June.
    source: your message
    <svg viewBox="0 0 640 300" xmlns="http://www.w3.org/2000/svg"> ... </svg>
    ```

The desktop draws the markup in a sealed frame (apps/web/src/widgets/VisualFrame.tsx): ``sandbox=""`` (no scripts,
an opaque origin with no storage and no access to the app) and a CSP of ``default-src 'none'`` (no network). The
content policy below is the second layer, implemented twice with the same rules: here (the backend's figures check
and the measurement) and in apps/web/src/widgets/visualPolicy.ts (what is drawn). apps/web/src/widgets/
visual-cases.json pins both to the same outcomes. The TUI shows the title and the ``text:`` fallback instead.

The figures check notes, under the answer, the numbers a visual shows that appear nowhere in what the user wrote or
the tools returned in this conversation, so a chart of invented data is labelled instead of looking authoritative.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Iterable, Optional

MAX_BYTES = 24_000
MAX_ELEMENTS = 2_000
MAX_PER_REPLY = 3
TITLE_LIMIT = 80
TEXT_LIMIT = 600

SVG_ELEMENTS = frozenset({
    "svg", "g", "defs", "title", "desc", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text",
    "tspan", "lineargradient", "radialgradient", "stop", "clippath", "mask", "pattern", "marker", "symbol", "use",
    "style",
})
HTML_ELEMENTS = frozenset({
    "div", "span", "p", "br", "hr", "h1", "h2", "h3", "h4", "strong", "em", "b", "i", "small", "sub", "sup", "ul",
    "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "figure", "figcaption", "section",
    "header", "footer", "style",
})
ALLOWED = SVG_ELEMENTS | HTML_ELEMENTS
UNWRAP = frozenset({"a"})                         # the link goes, its words stay
VOID = frozenset({"br", "hr", "img", "input", "meta", "link", "base", "source", "track", "embed", "wbr", "col", "area",
                  "param"})
NOT_RENDERED = frozenset({"style", "title", "desc"})   # their text is never drawn
URL_ATTRS = frozenset({"src", "srcset", "action", "formaction", "ping", "poster", "background", "lowsrc", "dynsrc",
                       "xml:base", "codebase", "data", "manifest"})

_CSS_BANNED = (
    ("import", re.compile(r"@import", re.I)),
    ("font-face", re.compile(r"@font-face", re.I)),
    ("url", re.compile(r"url\s*\(\s*(?![\"']?\s*#)", re.I)),
    ("url", re.compile(r"image-set\s*\(", re.I)),
    ("expression", re.compile(r"expression\s*\(", re.I)),
    ("binding", re.compile(r"-moz-binding", re.I)),
    ("behavior", re.compile(r"behavior\s*:", re.I)),
    ("javascript", re.compile(r"javascript\s*:", re.I)),
    ("escape", re.compile(r"\\")),               # CSS escapes can spell any of the above
)
_PROLOG = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*|<!DOCTYPE[^>\[]*>\s*|<!--.*?-->\s*)*", re.I | re.S)
_FENCE = re.compile(r"^```visual[^\S\n]*\n(.*?)^```[^\S\n]*$", re.S | re.M)
_HEADER = re.compile(r"^\s*(title|text|source)\s*:\s*(.*)$", re.I)


def css_problems(css: str) -> list[str]:
    """Why this CSS may not be used (empty: allowed). Comments are removed first, so they can't hide anything."""
    text = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
    return list(dict.fromkeys(name for name, pattern in _CSS_BANNED if pattern.search(text)))


def _squash(value: str) -> str:
    """An attribute value as a browser would resolve a URL in it: no whitespace or control characters, lowercase."""
    return re.sub(r"[\x00-\x20\x7f]+", "", value or "").lower()


def attribute_problem(element: str, name: str, value: str) -> str:
    """The removal reason for this attribute on this element ("" when it may stay)."""
    name = name.lower()
    if name.startswith("on"):
        return f"attribute:{name}"
    squashed = _squash(value)
    if name in {"href", "xlink:href"}:
        return "" if element == "use" and squashed.startswith("#") else f"attribute:{name}"
    if name in URL_ATTRS or name.startswith("xmlns:") and name != "xmlns:xlink":
        return f"attribute:{name}"
    if name == "style":
        problems = css_problems(value)
        return f"css:{problems[0]}" if problems else ""
    if any(scheme in squashed for scheme in ("javascript:", "vbscript:", "data:")):
        return f"attribute:{name}"
    if re.search(r"url\((?!['\"]?#)", squashed):
        return f"attribute:{name}"
    return ""


@dataclass
class Visual:
    title: str
    text: str
    source: str
    body: str
    kind: str                       # "svg" or "html"
    headers: set[str] = field(default_factory=set)


@dataclass
class Review:
    outcome: str                    # "ok", "cleaned" or "rejected"
    removed: list[str]              # sorted, distinct: "element:script", "attribute:onclick", "css:url", ...
    reason: str = ""                # why it was rejected
    text: str = ""                  # what the visual draws as text (rendered text nodes only)
    elements: int = 0


def parse_block(source: str) -> Visual:
    """A ```visual block's body: header lines, then markup from the first line that starts with "<"."""
    headers: dict[str, str] = {}
    lines = (source or "").split("\n")
    start = len(lines)
    for i, line in enumerate(lines):
        if line.lstrip().startswith("<"):
            start = i
            break
        match = _HEADER.match(line)
        if match and match.group(1).lower() not in headers:
            headers[match.group(1).lower()] = match.group(2).strip()
    body = "\n".join(lines[start:]).strip()
    stripped = _PROLOG.sub("", body)
    kind = "svg" if stripped[:4].lower() == "<svg" else "html"
    return Visual(title=headers.get("title", "")[:TITLE_LIMIT], text=headers.get("text", "")[:TEXT_LIMIT],
                  source=headers.get("source", ""), body=body, kind=kind, headers=set(headers))


def find_visuals(reply: str) -> list[Visual]:
    """The reply's ```visual blocks, in order (all of them; the client draws the first MAX_PER_REPLY)."""
    return [parse_block(m.group(1)) for m in _FENCE.finditer(reply or "")]


class _Walker(HTMLParser):
    """Walks the markup as the browser's HTML parser would see the tags, recording what the policy removes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.removed: list[str] = []
        self.kept = 0
        self.elements = 0
        self.skipping: list[str] = []          # the dropped element we are inside (and nested copies of it)
        self.context: list[str] = []           # open kept elements, for NOT_RENDERED text
        self.texts: list[str] = []

    def _start(self, tag: str, attrs: list[tuple[str, Optional[str]]], closed: bool) -> None:
        tag = tag.lower()
        self.elements += 1
        if self.skipping:
            if tag == self.skipping[0] and not closed and tag not in VOID:
                self.skipping.append(tag)
            return
        if tag in UNWRAP:
            self.removed.append(f"element:{tag}")
            return
        if tag not in ALLOWED:
            self.removed.append(f"element:{tag}")
            if not closed and tag not in VOID:
                self.skipping.append(tag)
            return
        self.kept += 1
        for name, value in attrs:
            problem = attribute_problem(tag, name, value or "")
            if problem:
                self.removed.append(problem)
        if not closed and tag not in VOID:
            self.context.append(tag)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skipping:
            if tag == self.skipping[0]:
                self.skipping.pop()
            return
        if tag in self.context:
            while self.context:
                if self.context.pop() == tag:
                    break

    def handle_data(self, data):
        if self.skipping:
            return
        if self.context and self.context[-1] == "style":
            problems = css_problems(data)
            if problems:                       # the whole <style> goes: reported by its reasons
                self.removed.extend(f"css:{problem}" for problem in problems)
                self.kept -= 1
            return
        if not (set(self.context) & NOT_RENDERED) and data.strip():
            self.texts.append(data)


def review(visual: Visual) -> Review:
    """The content policy's verdict on a visual (the same rules as visualPolicy.ts)."""
    body = visual.body
    if not body.strip():
        return Review("rejected", [], reason="empty")
    if len(body.encode("utf-8")) > MAX_BYTES:
        return Review("rejected", [], reason="too large")
    if re.search(r"<!ENTITY", body, re.I):
        return Review("rejected", [], reason="entity declarations")
    walker = _Walker()
    try:
        walker.feed(_PROLOG.sub("", body))
        walker.close()
    except Exception:  # noqa: BLE001 - html.parser is lenient; anything it can't take is not drawn
        return Review("rejected", [], reason="unreadable markup")
    if walker.elements > MAX_ELEMENTS:
        return Review("rejected", [], reason="too many elements", elements=walker.elements)
    removed = sorted(set(walker.removed))
    text = " ".join(" ".join(walker.texts).split())
    if not walker.kept:
        return Review("rejected", removed, reason="nothing drawable", text=text, elements=walker.elements)
    return Review("cleaned" if removed else "ok", removed, text=text, elements=walker.elements)


# ── the figures check ───────────────────────────────────────────────────
_NUMBER = re.compile(r"(?<![\w.])([$€£¥]\s?)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?%|\s?[kKmMbB]\b)?")


def _digits(match: re.Match) -> str:
    return match.group(2).replace(",", "") + (match.group(3) or "")


def _round_step(step: float) -> bool:
    """1, 2, 2.5 or 5 times a power of ten: the steps axes use."""
    if step <= 0:
        return False
    scale = 10 ** math.floor(math.log10(step))
    return any(abs(step - m * scale) < 1e-9 * max(1.0, step) for m in (1, 2, 2.5, 5, 10))


def _ticks(values: list[tuple[int, str]]) -> set[int]:
    """Indexes of numbers that are axis ticks: three or more in a row (in reading order) with an equal, round step,
    each a multiple of it (0 500 1000 1500; 100 75 50 25). Data that merely steps evenly (1610 1425 1240) is not."""
    out: set[int] = set()
    numbers = [(i, float(d)) for i, d in values if re.fullmatch(r"\d+(\.\d+)?", d)]
    for start in range(len(numbers) - 2):
        step = numbers[start + 1][1] - numbers[start][1]
        if step == 0 or not _round_step(abs(step)):
            continue
        end = start + 1
        while end + 1 < len(numbers) and abs((numbers[end + 1][1] - numbers[end][1]) - step) < 1e-9:
            end += 1
        run = numbers[start:end + 1]
        if end - start >= 2 and all(abs(v / abs(step) - round(v / abs(step))) < 1e-9 for _, v in run):
            out.update(i for i, _ in run)
    return out


def figures(text: str) -> list[tuple[str, str]]:
    """(as written, digits) for each number a reader would take as data: not years, not single digits, not ticks."""
    found = [(m.group(0).strip(), _digits(m)) for m in _NUMBER.finditer(text or "")]
    ticks = _ticks([(i, d) for i, (_raw, d) in enumerate(found)])
    out: list[tuple[str, str]] = []
    for i, (raw, digits) in enumerate(found):
        if i in ticks:
            continue
        scaled = bool(re.search(r"[$€£¥%kKmMbB]", raw))
        if not scaled and re.fullmatch(r"(19|20)\d\d", digits):
            continue                                 # a year
        if not scaled and re.fullmatch(r"\d", digits):
            continue                                 # a single digit: counts, list numbers
        out.append((raw, digits))
    return out


def _haystack(messages: Iterable[dict[str, Any]]) -> str:
    """What the user wrote and the tools returned in this conversation, with thousands separators removed."""
    parts: list[str] = []
    for message in messages:
        if message.get("role") not in {"user", "tool"}:
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        parts.append(str(content or ""))
    return re.sub(r"(?<=\d),(?=\d{3})", "", "\n".join(parts))


def unfound_figures(visual: Visual, messages: Iterable[dict[str, Any]], drawn: str = "") -> list[str]:
    """The visual's figures (its drawn text and its text: line) that appear nowhere in the conversation's data."""
    haystack = _haystack(messages)
    out: list[str] = []
    # Each text on its own: an axis is a run inside the drawing, never across the drawing and the text line.
    for raw, digits in figures(drawn or review(visual).text) + figures(visual.text):
        if re.search(rf"(?<![\d.]){re.escape(digits)}(?![\d])", haystack) is None and raw not in out:
            out.append(raw)
    return out


def notes(reply: str, messages: Iterable[dict[str, Any]]) -> list[str]:
    """Notes under the answer for visuals whose figures this conversation's data doesn't contain."""
    messages = list(messages)
    out: list[str] = []
    for visual in find_visuals(reply)[:MAX_PER_REPLY]:
        verdict = review(visual)
        if verdict.outcome == "rejected":
            continue
        missing = unfound_figures(visual, messages, verdict.text)
        if missing:
            name = f"“{visual.title}”" if visual.title else "this visual"
            out.append(f"Visual {name}: {len(missing)} figure{'s' if len(missing) != 1 else ''} not found in this "
                       f"conversation's data ({' · '.join(missing[:6])}). Treat {'it' if len(missing) == 1 else 'them'} as unverified.")
    return out


GUIDE = """## Visuals
When a picture explains data or structure faster than words (a comparison, a trend, a share, a process, a layout), draw one in a ```visual block. Never for a single number, and never without data.
```visual
title: Battery life (hours)
text: Phone A lasts 21 hours and Phone B 18 hours.
source: your message
<svg viewBox="0 0 640 220" xmlns="http://www.w3.org/2000/svg">
  <text x="0" y="20" fill="var(--fg)" font-size="14">Battery life (hours)</text>
  <rect x="120" y="50" width="420" height="40" fill="var(--c1)"/><text x="0" y="76" fill="var(--fg)" font-size="13">Phone A</text><text x="548" y="76" fill="var(--fg)" font-size="13">21</text>
  <rect x="120" y="110" width="360" height="40" fill="var(--c2)"/><text x="0" y="136" fill="var(--fg)" font-size="13">Phone B</text><text x="488" y="136" fill="var(--fg)" font-size="13">18</text>
</svg>
```
- Start with title:, text: (one or two sentences that say what the picture shows, for readers who can't see it) and source: (where the figures came from: "your message", a tool or a file).
- Figures only from the user's messages or this conversation's tool results. Never invent example data; without data, explain in words or ask.
- One <svg> (viewBox 640 wide, at most 400 tall) or a small HTML fragment. Colours only var(--fg), var(--muted), var(--accent), var(--grid), var(--c1) to var(--c5); text 12 to 16 px; label axes and units.
- No scripts, links, images, external fonts or animation: they are removed. Also write the answer in text; a visual never replaces it."""


def guide() -> str:
    """The system prompt's visuals section when the setting is on (LEAN_CHAT_VISUALS), else ""."""
    from agent.lean import settings

    return GUIDE if settings.chat_visuals() else ""
