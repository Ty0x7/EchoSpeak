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
the tools returned in this conversation, so a chart of invented data is labelled instead of looking authoritative. It
reads at least everything a browser draws (its title: and text: lines, and the markup's text, removed parts included),
and both sides find visuals by one fence grammar (visual_fences here, visualFenceLines on the desktop), so the desktop
draws nothing the check did not read. Numbers drawn without text (bar lengths) are beyond any text check.
"""
from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Iterable, Optional

MAX_BYTES = 24_000
MAX_ELEMENTS = 2_000
MAX_PER_REPLY = 3
MAX_COPIES = 20_000                 # elements drawn again by <use> and by markers, in all (s12 phase9/cost: 10^5 flat
                                    # copies 166 ms; nested markers reached 1.35 GB at 10^5 copies, review round 2)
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
NOT_RENDERED = frozenset({"style", "title", "desc"})   # their text is never drawn (title and desc: inside <svg> only)
SVG_ONLY = frozenset({"title", "desc"})        # outside <svg> a browser draws them (desc as an unknown element)
DOCUMENT = frozenset({"html", "head", "body"})  # inside the frame's <body> a browser ignores these tags
URL_ATTRS = frozenset({"src", "srcset", "action", "formaction", "ping", "poster", "background", "lowsrc", "dynsrc",
                       "xml:base", "codebase", "data", "manifest"})
NUMBERING_ATTRS = frozenset({"start", "value"})   # <ol start> and <li value> draw numbers the figures check can't read
# url(#id) points inside the visual (a gradient, a clip path, a marker). It stays only where it is never loaded as an
# image: Chromium fetched the page's own address for background: url(#x) and cursor="url(#x)", and for none of these
# (s12 evidence phase9/cost/local-ref-chromium-r1.json).
URL_REFERENCE = frozenset({"fill", "stroke", "clip-path", "mask", "marker", "marker-start", "marker-mid", "marker-end"})
# Markers draw a copy of their content at a shape's vertices. A marker reference stays only on a shape (markers
# inherit, so one on a group would reach every shape in it) outside the elements whose content is drawn by reference;
# there a marker would draw markers (100 vertices, three levels: 10^6 copies, renderer killed at 2 GB, review round 2).
MARKER_ATTRS = frozenset({"marker", "marker-start", "marker-mid", "marker-end"})
MARKER_SHAPES = frozenset({"path", "line", "polyline", "polygon"})
RESOURCES = frozenset({"marker", "pattern", "mask", "clippath", "symbol"})
# What a copy paints, beyond its elements: a mask, clip path, filter or group opacity is a layer per copy, and dashes
# can split one path into a million segments per copy (review rounds 3 and 4). Content drawn by reference (a marker,
# pattern or symbol, the element itself included) and a <use> draw plainly; a <use> of anything carrying one is refused;
# a style sheet setting one goes when the visual has copies; and dashes, which are inherited (from the marker's
# ancestors, or the <use>'s), go everywhere when the visual has copies.
# Text shadows, blend modes and isolation make a layer too (review round 5).
COPY_EFFECTS = frozenset({"mask", "clip-path", "stroke-dasharray", "filter", "opacity", "text-shadow", "mix-blend-mode",
                          "isolation"})
COPY_EFFECT_PROPERTY = re.compile(
    r"(?<![\w-])(?:-webkit-)?(?:mask(?:-[a-z-]+)?|clip-path|stroke-dasharray|filter|opacity|text-shadow"
    r"|mix-blend-mode|isolation)\s*:", re.I)
DASH_PROPERTY = re.compile(r"(?<![\w-])stroke-dasharray\s*:", re.I)
COPIED_CONTENT = frozenset({"marker", "pattern", "symbol"})
MARKER_PROPERTY = re.compile(r"(?<![\w-])(marker(?:-start|-mid|-end)?)\s*:\s*([^;}]*)", re.I)
_NUMBERS = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# Checked against the CSS as written, nothing removed first: a comment can open inside a string ("/*") and hide what
# follows from a checker that strips comments, so no comment is allowed at all.
_CSS_BANNED = (
    ("comment", re.compile(r"/\*")),
    ("import", re.compile(r"@import", re.I)),
    ("font-face", re.compile(r"@font-face", re.I)),
    ("url", None),                               # _url_problem
    ("url", re.compile(r"image-set\s*\(", re.I)),
    ("url", re.compile(r"(?<![\w-])(?:src|image)\s*\(", re.I)),   # load nothing in Chromium 158; other engines may
    ("expression", re.compile(r"expression\s*\(", re.I)),
    ("binding", re.compile(r"-moz-binding", re.I)),
    ("behavior", re.compile(r"behavior\s*:", re.I)),
    ("javascript", re.compile(r"javascript\s*:", re.I)),
    ("escape", re.compile(r"\\")),               # CSS escapes can spell any of the above
    # Text that CSS draws (content:, counters, list markers) is invisible to the figures check.
    ("generated text", re.compile(r"(?<![\w-])(?:content|counter-reset|counter-increment|counter-set)\s*:|@counter-style"
                                  r"|(?<![\w-])attr\s*\(|(?<![\w-])symbols\s*\(|(?<![\w-])list-style(?:-type)?\s*:[^;}]*[\"']",
                                  re.I)),
)
_URL = re.compile(r"url\s*\(", re.I)
# A reference inside the visual is accepted in one strict spelling only: "#id" or url(#id), the id letters, digits, "_"
# and "-". A browser resolves other spellings by its own rules ("#a 0" is the id "a 0", "#%61" is "a" in Chromium,
# url(#\6d) is "m") where the policy would look up something else and count no copies (review round 3: a 1.1 KB
# <use> bomb passed as "ok" spelled that way). A reference the policy can't read the same way is removed.
_ID = r"[A-Za-z_][A-Za-z0-9_-]{0,63}"
_C0 = "".join(chr(c) for c in range(0x21))     # what a URL parser strips from either end
_HREF = re.compile(rf"#({_ID})")
_STRICT_URL = re.compile(rf"url\(\s*([\"']?)#({_ID})\1\s*\)", re.I)
_PROLOG = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*|<!DOCTYPE[^>\[]*>\s*|<!--.*?-->\s*)*", re.I | re.S)
_HEADER = re.compile(r"^\s*(title|text|source)\s*:\s*(.*)$", re.I)


def _url_problem(css: str) -> bool:
    """A url() that may load something: not a #reference, or a #reference on a property that loads images."""
    for match in _URL.finditer(css):
        if not _STRICT_URL.match(css, match.start()):
            return True
        declaration = re.fullmatch(r"\s*([\w-]+)\s*:\s*", re.split(r"[;{}]", css[:match.start()])[-1])
        if not declaration or declaration.group(1).lower() not in URL_REFERENCE:
            return True
    return False


def css_problems(css: str) -> list[str]:
    """Why this CSS may not be used (empty: allowed), in a fixed order (visualPolicy.ts uses the same)."""
    text = css or ""
    found = [name for name, pattern in _CSS_BANNED if (_url_problem(text) if pattern is None else pattern.search(text))]
    return list(dict.fromkeys(found))


CDATA_MARKS = re.compile(r"<!\[CDATA\[|\]\]>")   # stripped in one pass, as visualPolicy.ts does


def _comment_end(raw: str, start: int) -> int:
    """Where a comment that opens at START ("<!--") ends, by the HTML tokenizer's rules: "<!-->" and "<!--->" end at
    once, otherwise the first "-->" or "--!>" after the opening ends it; an unended comment runs to the end."""
    after = start + 4
    if raw.startswith(">", after):
        return after + 1
    if raw.startswith("->", after):
        return after + 2
    ends = [found + len(mark) for mark in ("-->", "--!>") if (found := raw.find(mark, after)) >= 0]
    return min(ends) if ends else len(raw)


def svg_style_text(raw: str) -> str:
    """The text a browser gives as textContent for an svg <style> whose source is RAW. Inside <svg> the HTML parser
    reads a <style> as ordinary content: character references are decoded, comments are dropped (the text around
    one joins up), and a CDATA section's content is kept as written. Any other "<" stays: a tag there becomes an
    element, and either way the policy counts it as markup. (A bogus comment such as "<!x>" or "<?x>", or an end tag,
    is also kept, so the backend reports markup where a browser might drop it: it errs towards removing the sheet.)
    Two known differences remain, both only in what the backend reports (the desktop's policy decides what is drawn):
    html.unescape drops a reference to a control character (&#1;) that a browser keeps; and the parser here ends a
    <style> at its first "</style", even inside a CDATA section or a comment, where a browser reads on."""
    out: list[str] = []
    text_from = position = 0
    while (position := raw.find("<", position)) >= 0:
        if raw.startswith("<!--", position):
            end = _comment_end(raw, position)
            out.append(html.unescape(raw[text_from:position]))
        elif raw.startswith("<![CDATA[", position):
            close = raw.find("]]>", position + 9)
            content_end = len(raw) if close < 0 else close
            end = content_end if close < 0 else close + 3
            # The DOM text holds the section's content only, as written; not its markers.
            out.append(html.unescape(raw[text_from:position]) + raw[position + 9:content_end])
        else:
            position += 1
            continue
        text_from = position = end
    out.append(html.unescape(raw[text_from:]))
    return "".join(out)


def _squash(value: str) -> str:
    """An attribute value as a browser would resolve a URL in it: no whitespace or control characters, lowercase."""
    return re.sub(r"[\x00-\x20\x7f]+", "", value or "").lower()


def _strict_urls(value: str) -> bool:
    return all(_STRICT_URL.match(value, m.start()) for m in _URL.finditer(value))


def attribute_problem(element: str, name: str, value: str) -> str:
    """The removal reason for this attribute on this element ("" when it may stay)."""
    name = name.lower()
    if name.startswith("on"):
        return f"attribute:{name}"
    squashed = _squash(value)
    if name in {"href", "xlink:href"}:
        return "" if element == "use" and _reference(value) else f"attribute:{name}"
    if name in URL_ATTRS or name in NUMBERING_ATTRS or name.startswith("xmlns:") and name != "xmlns:xlink":
        return f"attribute:{name}"
    if name == "style":
        problems = css_problems(value)
        return f"css:{problems[0]}" if problems else ""
    if "\\" in (value or ""):
        # A presentation attribute is read as CSS, where an escape can spell url( (cursor="\75rl(...)"): no escapes.
        return f"attribute:{name}"
    if any(pattern is not None and pattern.search(value or "") for _, pattern in _CSS_BANNED):
        # The same ban list as for CSS (image-set(), src(), image() load from a presentation attribute too; review
        # round 4: mask="image-set('http://...' 1x)" passed both policies). url() is checked below.
        return f"attribute:{name}"
    if any(scheme in squashed for scheme in ("javascript:", "vbscript:", "data:")):
        return f"attribute:{name}"
    if "url(" in squashed and (re.search(r"url\((?!['\"]?#)", squashed) or name not in URL_REFERENCE
                               or not _strict_urls(value)):
        return f"attribute:{name}"
    return ""


def _url_id(value: str) -> str:
    value = value or ""
    match = _STRICT_URL.match(value, len(value) - len(value.lstrip()))
    return match.group(2) if match else ""


def marker_problem(element: str, name: str, value: str, in_resource: bool) -> str:
    """The removal reason for a marker reference that may not stay ("" otherwise): only a shape outside the elements
    drawn by reference may carry one (visualPolicy.ts markerProblem is the same)."""
    name = name.lower()
    if name in MARKER_ATTRS:
        reason = f"attribute:{name}"
    elif name == "style" and MARKER_PROPERTY.search(value or ""):
        reason = "css:marker"
    else:
        return ""
    return "" if element in MARKER_SHAPES and not in_resource else reason


def _vertices(element: str, values: dict[str, str]) -> int:
    """A shape's points: exact for a line, polyline or polygon; for a path an upper bound, every number and every
    close counted as a point ("h 1 1 1" steps one number a point, where pairs counted half of them; review round 3)."""
    if element == "line":
        return 2
    if element in {"polyline", "polygon"}:
        return max(2, len(_NUMBERS.findall(values.get("points", ""))) // 2)
    if element == "path":
        d = values.get("d", "")
        return max(2, len(_NUMBERS.findall(d)) + len(re.findall(r"[Zz]", d)))
    return 0


def paint_weight(element: str, values: dict[str, str]) -> int:
    """What drawing one copy of this element costs, counted toward MAX_COPIES: 1, plus its points for a shape (a
    marker holding a 5,000-point path on a 5,000-point path paints 25 million segments, not 5,000 copies)."""
    return 1 + _vertices(element, values)


def copy_effect_problem(name: str, value: str, in_copied: bool) -> str:
    """The removal reason for a mask, clip path, dash pattern or filter on content drawn by reference."""
    if not in_copied:
        return ""
    name = name.lower()
    if name in COPY_EFFECTS:
        return f"attribute:{name}"
    if name == "style" and COPY_EFFECT_PROPERTY.search(value or ""):
        return "css:copied-effect"
    return ""


def marker_copies(element: str, values: dict[str, str]) -> list[tuple[int, str]]:
    """(copies, marker id) for each marker a kept shape draws: one at its start and end, one per middle vertex."""
    if element not in MARKER_SHAPES:
        return []
    vertices = _vertices(element, values)
    per = {"marker-start": 1, "marker-end": 1, "marker-mid": max(0, vertices - 2), "marker": vertices}
    out = [(per[name], _url_id(values[name])) for name in ("marker", "marker-start", "marker-mid", "marker-end")
           if name in values and _url_id(values[name])]
    for match in MARKER_PROPERTY.finditer(values.get("style", "")):
        target = _url_id(match.group(2))
        if target:
            out.append((per[match.group(1).lower()], target))
    return out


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
    figure_text: str = ""           # what the figures check reads: at least everything drawn (see _Walker)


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


_OPEN_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_CLOSE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


def visual_fences(reply: str) -> list[tuple[int, str]]:
    """(line index, body) of each visual block, by the one grammar the desktop also draws by (visualPolicy.ts
    visualFenceLines): a fence of three or more backticks or tildes at the start of a line (at most three spaces in),
    whose info string's first word is "visual" in any case, closed by a fence of the same character at least as long,
    or by the end of the reply. Fences inside other fenced blocks are code, not visuals. A block inside a list item
    or a quote ("> ```visual") is not drawn by the desktop and not read here.
    """
    lines = (reply or "").replace("\r\n", "\n").split("\n")
    out: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        opening = _OPEN_FENCE.match(lines[i])
        if not opening or (opening.group(2)[0] == "`" and "`" in opening.group(3)):
            i += 1
            continue
        indent, fence, info = len(opening.group(1)), opening.group(2), opening.group(3)
        body: list[str] = []
        j = i + 1
        while j < len(lines):
            closing = _CLOSE_FENCE.match(lines[j])
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                break
            line = lines[j]
            body.append(line[min(indent, len(line) - len(line.lstrip(" "))):])
            j += 1
        if (info.split() or [""])[0].lower() == "visual":
            out.append((i, "\n".join(body)))
        i = j + 1
    return out


def find_visuals(reply: str) -> list[Visual]:
    """The reply's visual blocks, in order (all of them; the client draws the first MAX_PER_REPLY)."""
    return [parse_block(body) for _line, body in visual_fences(reply)]


def has_visual(reply: str) -> bool:
    return "visual" in (reply or "").lower() and bool(visual_fences(reply))


INLINE = frozenset({"tspan", "span", "strong", "em", "b", "i", "small", "sub", "sup", "a"})   # no break in drawn text


def _reference(value: str) -> str:
    """The id a <use> href names, in the one spelling the policy and a browser read the same way ("" otherwise)."""
    match = _HREF.fullmatch((value or "").strip(_C0))
    return match.group(1) if match else ""


class _Walker(HTMLParser):
    """Walks the markup as the browser's HTML parser would see the tags, recording what the policy removes.

    It also collects ``figure_text`` for the figures check, which must read at least everything a browser draws. So it
    keeps the text of removed elements too (more is checked, never less), joins text inside one line of drawn text
    without a break (``<tspan>4</tspan><tspan>8</tspan>`` draws "48"), and reads CDATA sections as text.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.removed: list[str] = []
        self.kept = 0
        self.elements = 0
        self.skipping: list[str] = []          # the dropped element we are inside (and nested copies of it)
        self.context: list[str] = []           # open kept elements, for NOT_RENDERED text
        self.texts: list[str] = []
        self.segments: list[str] = []          # figure text, one entry per unbroken run of drawn text
        self.joined = False                    # the next text continues the last segment
        self.records: list[dict[str, Any]] = []   # open kept elements (parallel to context), for <use> sizes
        self.sizes: dict[str, tuple[int, bool, bool, bool]] = {}   # first element with each id, in document order
        # (as a browser resolves it): (paint weight, holds a <use>, holds a marker reference, carries a copy effect)
        self.seen_ids: set[str] = set()
        self.weight = 0                        # paint weight of the kept elements so far
        self.effect_sheets: list[dict[str, Any]] = []   # kept <style> sheets that set a copy effect
        self.dashed: list[str] = []            # removal reasons for kept dashes, if the visual turns out to have copies
        self.uses: list[str] = []              # each kept <use>'s target id
        self.markers: list[tuple[int, str]] = []   # (copies, marker id) for each marker a kept shape draws

    def _in_svg(self) -> bool:
        return "svg" in self.context

    def _boundary(self, tag: str) -> None:
        if tag not in INLINE:
            self.joined = False

    def _figure(self, data: str) -> None:
        if self.joined and self.segments:
            self.segments[-1] += data
        else:
            self.segments.append(data)
        self.joined = True

    def _close(self, record: dict[str, Any]) -> None:
        if record["tag"] == "style":
            # Checked whole, once it ends, on the text visualPolicy.ts gets from the browser (textContent, CDATA
            # markers stripped). Inside <svg> a browser decodes character references in a <style> (@&#105;mport),
            # drops comments and reads tags as elements: any markup there and the <style> goes. An HTML <style> is
            # raw text: a browser decodes nothing there.
            css = CDATA_MARKS.sub("", svg_style_text(record["css"]) if record["svg"] else record["css"])
            problems = css_problems(css)
            if "<" in css:
                problems.append("markup")
            if MARKER_PROPERTY.search(css):
                problems.append("marker")      # a selector can reach inside a marker: only shapes' own markers count
            if problems:                       # the whole <style> goes: reported by its reasons
                self.removed.extend(f"css:{problem}" for problem in problems)
                self.kept -= 1
                self.weight -= 1                # (a <style> holds no elements; visualPolicy.ts counts it gone)
            elif COPY_EFFECT_PROPERTY.search(css):
                self.effect_sheets.append(record)   # stays unless the visual turns out to have copies
        if record["first"]:
            self.sizes[record["id"]] = (self.weight - record["wstart"], record["use"], record["marker"], record["effect"])

    def _start(self, tag: str, attrs: list[tuple[str, Optional[str]]], closed: bool) -> None:
        tag = tag.lower()
        if tag in DOCUMENT:
            return
        self._boundary(tag)
        self.elements += 1
        if tag == "image" and not self._in_svg():
            tag = "img"                        # what a browser's parser makes of <image> outside <svg>
        void = tag in VOID
        if self.skipping:
            if tag == self.skipping[0] and not closed and not void:
                self.skipping.append(tag)
            return
        if tag in UNWRAP:
            self.removed.append(f"element:{tag}")
            return
        if tag not in ALLOWED or (tag in SVG_ONLY and not self._in_svg()):
            self.removed.append(f"element:{tag}")
            if not closed and not void:
                self.skipping.append(tag)
            return
        if tag == "use" and set(self.context) & (RESOURCES - {"symbol"}):
            # A <use> inside a marker, pattern, mask or clip path would draw its copies at every place that resource
            # is drawn. (Inside a <symbol> it is a <use> of something that holds a <use> once the symbol is used.)
            self.removed.append("element:use")
            if not closed:
                self.skipping.append(tag)
            return
        self.kept += 1
        values = {}
        in_resource = bool(set(self.context) & RESOURCES)
        in_copied = bool(set(self.context) & COPIED_CONTENT) or tag in COPIED_CONTENT or tag == "use"
        for name, value in attrs:
            problem = (attribute_problem(tag, name, value or "") or marker_problem(tag, name, value or "", in_resource)
                       or copy_effect_problem(name, value or "", in_copied))
            if problem:
                self.removed.append(problem)
            elif name.lower() not in values:
                values[name.lower()] = value or ""
        if "stroke-dasharray" in values:
            self.dashed.append("attribute:stroke-dasharray")
        if DASH_PROPERTY.search(values.get("style", "")):
            self.dashed.append("css:copied-effect")
        copies = marker_copies(tag, values)
        if copies:
            self.markers.extend(copies)
            for record in self.records:
                record["marker"] = True
        if tag == "use":
            href = values.get("href", values.get("xlink:href", ""))
            self.uses.append(_reference(href))
            for record in self.records:
                record["use"] = True
        effect = bool(set(values) & COPY_EFFECTS) or bool(COPY_EFFECT_PROPERTY.search(values.get("style", "")))
        if effect:
            for record in self.records:
                record["effect"] = True
        element_id = values.get("id", "")
        record = {"tag": tag, "id": element_id, "start": self.kept - 1, "use": tag == "use", "css": "",
                  "marker": bool(copies), "svg": self._in_svg() or tag == "svg", "effect": effect,
                  "wstart": self.weight, "first": bool(element_id) and element_id not in self.seen_ids}
        if element_id:
            self.seen_ids.add(element_id)
        self.weight += paint_weight(tag, values)
        if not closed and tag not in VOID:
            self.context.append(tag)
            self.records.append(record)
        else:
            self._close(record)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DOCUMENT:
            return
        self._boundary(tag)
        if self.skipping:
            if tag == self.skipping[0]:
                self.skipping.pop()
                return
            if tag not in self.context:
                return
            # The end tag of an open ancestor closes the dropped element as well (</div> after an unclosed <video>,
            # </svg> after an unclosed <animate>): what follows is drawn again.
            self.skipping.clear()
        if tag in self.context:
            while self.context:
                self._close(self.records.pop())
                if self.context.pop() == tag:
                    break

    def close(self):
        super().close()
        while self.records:
            self._close(self.records.pop())
            self.context.pop()

    def unknown_decl(self, data):
        if data.startswith("CDATA["):           # inside <svg> a browser draws a CDATA section's text
            content = data[len("CDATA["):]
            if self.skipping or not self._in_svg():
                if content.strip():
                    self._figure(content)
            else:
                self.handle_data(content)

    def _raw_markup(self, data: str) -> None:
        """Inside <svg> a browser reads tags in a <style> or <script> as elements, and some (<p>, <b>, <div>) leave the
        SVG and draw their text, while this parser keeps it all as raw text: read its words too (review round 2)."""
        if self._in_svg() and re.search(r"<[A-Za-z/]", data):
            self._figure(re.sub(r"<[^>]*>?", " ", data))

    def handle_data(self, data):
        if self.skipping:
            if self.skipping[0] not in {"script", "style"} and data.strip():
                self._figure(data)             # not drawn, but read: the browser may disagree about where it ends
            elif self.skipping[0] in {"script", "style"}:
                self._raw_markup(data)
            return
        if self.context and self.context[-1] == "style":
            self.records[-1]["css"] += data
            self._raw_markup(data)
            return
        hidden = "style" in self.context or (self._in_svg() and set(self.context) & SVG_ONLY)
        if not hidden and data.strip():
            self.texts.append(data)
            self.weight += len("".join(data.split()))   # each glyph is painted again in every copy (review round 4)
        if not hidden:
            self._figure(data)


def _copies(walker: _Walker) -> Optional[int]:
    """The paint weight drawn again by <use> and by markers; None for a <use> of something that holds a <use>, a
    marker reference or a copy effect (copies of copies, a loop, or a layer per copy)."""
    copies = 0
    for target in walker.uses:
        weight, nested, marked, effect = walker.sizes.get(target, (0, False, False, False))
        if nested or marked or effect:
            return None
        copies += weight
    for count, target in walker.markers:
        copies += count * walker.sizes.get(target, (0, False, False, False))[0]
    return copies


def _as_browser_reads(markup: str) -> str:
    """Comments as a browser's parser ends them: "<!-->" and "<!--->" are whole (empty) comments and "--!>" closes
    one, where html.parser would read on to the next "-->" and miss what the browser draws (review round 2)."""
    return re.sub(r"<!---?>", "<!---->", markup).replace("--!>", "-->")


def _walked(body: str) -> Optional[_Walker]:
    walker = _Walker()
    try:
        walker.feed(_as_browser_reads(_PROLOG.sub("", body)))
        walker.close()
    except Exception:  # noqa: BLE001 - html.parser is lenient; anything it can't take is not drawn
        return None
    return walker


# Between two separately drawn texts: a date is read as one only inside one text (review round 3: "Jan" and "24" in
# two <text> elements are a month's label and its value, and an invented value hid as a date).
SEGMENT_BREAK = " \u2063 "


def _figure_text(walker: Optional[_Walker], body: str) -> str:
    if walker is None:                         # unreadable: every word between the tags is read
        return " ".join(re.sub(r"<[^>]*>?", " ", body).split())
    return SEGMENT_BREAK.join(" ".join(segment.split()) for segment in walker.segments if segment.strip())


def review(visual: Visual) -> Review:
    """The content policy's verdict on a visual (the same rules as visualPolicy.ts)."""
    body = visual.body
    if not body.strip():
        return Review("rejected", [], reason="empty")
    oversized = len(body.encode("utf-8")) > MAX_BYTES
    if oversized or re.search(r"<!ENTITY", body, re.I):
        # Refused, but its words are still read: the desktop's copy of this block can be shorter than this one (a
        # visual in a list item ends where the item does) and draw what is in it (review round 2).
        return Review("rejected", [], reason="too large" if oversized else "entity declarations",
                      figure_text=_figure_text(_walked(body), body))
    walker = _walked(body)
    if walker is None:
        # notes() says its figures were not checked, so none are listed from a guess at its text.
        return Review("rejected", [], reason="unreadable markup")
    figure_text = _figure_text(walker, body)
    if walker.elements > MAX_ELEMENTS:
        return Review("rejected", [], reason="too many elements", elements=walker.elements, figure_text=figure_text)
    copies = _copies(walker)
    if copies and walker.effect_sheets:
        # A selector can reach content drawn by reference, so in a visual with copies a sheet that sets a mask, clip
        # path, dash pattern, filter or opacity goes (visualPolicy.ts does the same).
        walker.removed.extend("css:copied-effect" for _ in walker.effect_sheets)
        walker.kept -= len(walker.effect_sheets)
    if copies:
        walker.removed.extend(walker.dashed)    # dashes are inherited into copies: none anywhere
    removed = sorted(set(walker.removed))
    text = " ".join(" ".join(walker.texts).split())
    if copies is None or copies > MAX_COPIES:
        return Review("rejected", removed, reason="too many copies", elements=walker.elements, figure_text=figure_text)
    if not walker.kept:
        return Review("rejected", removed, reason="nothing drawable", text=text, elements=walker.elements,
                      figure_text=figure_text)
    return Review("cleaned" if removed else "ok", removed, text=text, elements=walker.elements, figure_text=figure_text)


# ── the figures check ───────────────────────────────────────────────────
_SCALE = r"(?:[kKMB]|bn)\b"                    # 12k, $1.2M, 3B, 4bn ("m" alone is metres or minutes too often)
SCALES = {"k": 1e3, "m": 1e6, "b": 1e9, "bn": 1e9, "mn": 1e6, "mm": 1e6,
          "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
          r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?(?![a-z])")
# Dates, times and ratios are not magnitudes (12/13/2026, 2026-12-13, 10:30, 16:9, Jan 15, 15 Jan): read whole, they
# are left out, where read digit by digit they gave false notes ("12 · 13"). An invented date is not caught.
_DAY = r"(?:[12]\d|3[01]|0?[1-9])"
_DATES = re.compile(rf"(?i)\b\d{{1,4}}[/-]\d{{1,2}}[/-]\d{{1,4}}\b|\b\d{{1,2}}/\d{{1,2}}\b|\b\d{{1,2}}:\d{{1,2}}(?::\d{{2}})?\b"
                    rf"|\b{_MONTH}\s+{_DAY}(?:st|nd|rd|th)?\b(?![,.]?\d)|\b{_DAY}(?:st|nd|rd|th)?\s+{_MONTH}")
# (A day after a month is read as a date, as the review asked: "Mar 18" drawn as a value for March goes unchecked.)
# A figure: currency, the number (1,950 is one; "Jan,4875000" is one; 9,87 is a European decimal), then a percent sign
# or a scale: a letter touching it (12k, $1.2M, 4bn) or a word ($1.61 billion). A lowercase m or b, mn and mm count
# only after a currency sign (£1,240m; 12 mm is millimetres). A spaced letter is a label ("$100 B $200").
_FIGURE = re.compile(r"(?<![\d.])(?<!\d,)([$€£¥]\s?)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+|,\d{1,2}(?![\d,]))?"
                     r"(?:(\s?%)|\s?((?i:thousand|million|billion|trillion))s?\b|((?i:bn|mn|mm|[kmb]))\b)?")
_YEAR_WORDS = {"in", "since", "by", "from", "to", "until", "till", "through", "thru", "year", "years", "fy", "cy",
               "of", "during", "before", "after", "around", "circa", "ca", "c", "and", "or", "vs", "as", "at", "end",
               "mid", "early", "late", "spring", "summer", "autumn", "fall", "winter", "q", "h"}


@dataclass
class Figure:
    raw: str                        # as written
    digits: str                     # the number without separators ("1950", "9.87")
    scale: float = 1.0              # 1e6 for $1,240M or "1.2 million"
    percent: bool = False
    marked: bool = False            # a currency sign, percent sign or scale
    start: int = 0


def _scale(match: re.Match) -> float:
    word, letters = match.group(5), match.group(6)
    if word:
        return SCALES[word.lower()]
    if not letters:
        return 1.0
    if letters in {"k", "K", "M", "B"} or letters.lower() == "bn":
        return SCALES[letters.lower()]
    return SCALES[letters.lower()] if match.group(1) else 1.0   # m, b, mn, mm: only after a currency sign


def _lists(text: str) -> str:
    """12,13,99 is a list of three numbers, not one (1,234,567, whose groups are all three digits, stays one)."""
    def split(m: re.Match) -> str:
        groups = m.group(0).split(",")
        return m.group(0) if all(len(g) == 3 for g in groups[1:]) else ", ".join(groups)
    return re.sub(r"(?<![\d.,])\d+(?:,\d+){2,}(?![\d,])", split, text)


def _read(text: str) -> tuple[list[Figure], str]:
    """Every number a reader would take as a quantity, and the text with dates and times blanked (see _DATES)."""
    text = _DATES.sub(lambda m: " " * len(m.group(0)), _lists(text or ""))
    out: list[Figure] = []
    for m in _FIGURE.finditer(text):
        before = text[m.start() - 1] if m.start() else ""
        if (before.isalpha() or before == "_") and not m.group(1) and len(m.group(2)) <= 2 and not m.group(3):
            word = re.search(r"[A-Za-z_]+$", text[:m.start()]).group(0)
            if not (len(word) == 1 and word.isupper() and len(m.group(2)) == 2):
                continue                             # part of a word: Q3, x86, H2O, FY24 (USD4875000 is a figure)
            # One capital glued to two digits is a label and its value: A99 (review round 2).
        scale, percent = _scale(m), bool(m.group(4))
        end = m.end() if (percent or scale != 1.0) else (m.end(3) if m.group(3) else m.end(2))
        decimals = (m.group(3) or "").replace(",", ".")
        out.append(Figure(text[m.start():end].strip(), m.group(2).replace(",", "") + decimals, scale, percent,
                          bool(m.group(1)) or percent or scale != 1.0, m.start()))
    for figure in out:
        figure.raw = re.sub(r"\s+", " ", figure.raw)
    return out, text


def _round_step(step: float) -> bool:
    """1, 2, 2.5 or 5 times a power of ten: the steps axes use."""
    if step <= 0:
        return False
    scale = 10 ** math.floor(math.log10(step))
    return any(abs(step - m * scale) < 1e-9 * max(1.0, step) for m in (1, 2, 2.5, 5, 10))


def _runs(values: list[tuple[int, float]]) -> list[tuple[list[int], float]]:
    """Runs of three or more numbers in reading order with an equal, round step, each a multiple of it: (indexes,
    step). One pass (a run can share its last number with the next): 4,000 numbers took 2.5 s before."""
    runs: list[tuple[list[int], float]] = []
    start = 0
    while start < len(values) - 2:
        step = values[start + 1][1] - values[start][1]
        if step == 0 or not _round_step(abs(step)):
            start += 1
            continue
        end = start + 1
        while end + 1 < len(values) and abs((values[end + 1][1] - values[end][1]) - step) < 1e-9:
            end += 1
        if end - start < 2:
            start += 1
            continue
        run = values[start:end + 1]
        if all(abs(v / abs(step) - round(v / abs(step))) < 1e-9 for _, v in run):
            runs.append(([i for i, _ in run], abs(step)))
        start = end
    return runs


def _figures(text: str, index: Optional["DataIndex"] = None) -> list[Figure]:
    """The figures to check: not years written as years, not single digits, not axis ticks.

    A run of ticks is an axis when it starts from zero (0 500 1000), is a run of years, or is four or more plain
    numbers (100 75 50 25). Any other run (three values, or values with a currency or percent sign: "$100 $200 $300
    $400" could be invented bars) is an axis only when it brackets a figure that is in the data (1200 1400 1600 around
    a drawn $1,240), which needs the data index."""
    found_all, masked = _read(text)
    numeric = [(i, float(f.digits)) for i, f in enumerate(found_all) if re.fullmatch(r"\d+(\.\d+)?", f.digits)]
    runs = _runs(numeric)
    in_run = {i for indexes, _ in runs for i in indexes}
    month_values = _month_values(masked)
    checked = {i for i, f in enumerate(found_all) if not _exempt(f, masked, month_values)}
    # Only a figure that is itself checked can show a run is an axis (a "3" in the data made $10 $20 $30 an axis).
    known = {i for i in checked if i not in in_run and index.has_figure(found_all[i])} if index else set()
    ticks: set[int] = set()
    for indexes, step in runs:
        values = [float(found_all[i].digits) for i in indexes]
        plain = not any(found_all[i].marked for i in indexes)
        years = all(1900 <= v <= 2099 and float(v).is_integer() for v in values) and step <= 10
        lo, hi = min(values) - step, max(values) + step
        brackets = any(lo <= float(found_all[j].digits) <= hi for j in known)
        if 0 in values or years or (len(indexes) >= 4 and plain) or brackets:
            ticks.update(indexes)
    return [f for i, f in enumerate(found_all) if i in checked and i not in ticks]


def _exempt(figure: Figure, masked: str, month_values: bool) -> bool:
    """A single digit (counts, list numbers), or a year written as one (1,950 and $2,048 are figures)."""
    if re.fullmatch(r"\d", figure.raw):
        return True
    return bool(re.fullmatch(r"(19|20)\d\d", figure.raw)) and _year_context(masked, figure.start, month_values)


def _month_values(text: str) -> bool:
    """Months labelling values ("Jan 1240", "Jan" then "$1,610"): a month then says nothing about the next number."""
    for m in re.finditer(rf"(?i)\b{_MONTH}[\s\u2063]*[$€£¥]?\s?(\d[\d,]*(?:\.\d+)?)", text):
        number = m.group(1).replace(",", "")
        if not re.fullmatch(r"(19|20)\d\d", number):
            return True
    return False


def _year_context(text: str, start: int, month_values: bool = False) -> bool:
    """A four-digit 19xx/20xx is a year when what comes right before it is about time: "in 2024", "Q3 2024", "FY 2025",
    "2019 2020", a dash, or nothing; "Jan 2026" too, unless months label values in this text ("Jan 1240 Feb 1999").
    After a plain word ("Calories 1999") or another number ("1240 1999") it is a figure."""
    token = re.search(r"(\S+)\s*$", text[:start].rstrip(" \u2063"))
    if not token:
        return True
    raw = token.group(1).strip(".,:;()'’\"")
    word = raw.lower()
    if re.fullmatch(r"[\d.,]+", raw):
        return bool(re.fullmatch(r"(19|20)\d\d", raw))   # a year after a year; any other number: a figure
    if not re.fullmatch(r"[a-z]+", word):
        return True                              # a dash, a symbol, or "Q3"/"FY24"-like: time context
    if re.fullmatch(_MONTH, word):
        return not month_values
    return word in _YEAR_WORDS


def figures(text: str) -> list[tuple[str, str]]:
    """(as written, digits) for each number a reader would take as data: not years, not single digits, not ticks.
    Without the data, a run that would need to bracket a figure in it counts as figures."""
    return [(f.raw, f.digits) for f in _figures(text)]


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


def _key(value: float) -> str:
    return f"{value:.10g}"


_CURRENCY_WORDS = r"(?:dollars|euros|pounds|yen|usd|eur|gbp)"
# Where the data states its unit once ("Revenue ($M)", "in millions"), 1,240 in it may be drawn as $1,240M. Only a
# statement of the unit counts: "12 mm" (millimetres) or "billions of stars" anywhere in the data does not.
_UNITS = {
    1e3: re.compile(rf"(?i:\bin\s+thousands\b|\bthousands\s+of\s+{_CURRENCY_WORDS}\b)"
                    r"|\(\s*[$€£¥]?\s*(?:[kK]|(?i:thousands?))\s*\)|[$€£¥][kK]\b"),
    1e6: re.compile(rf"(?i:\bin\s+millions\b|\bmillions\s+of\s+{_CURRENCY_WORDS}\b)"
                    r"|\(\s*[$€£¥]?\s*(?:M|(?i:millions?|mn))\s*\)|\(\s*[$€£¥]\s*(?i:m|mm)\s*\)|[$€£¥](?:(?i:m)|(?i:mm|mn))\b"),
    1e9: re.compile(rf"(?i:\bin\s+billions\b|\bbillions\s+of\s+{_CURRENCY_WORDS}\b)"
                    r"|\(\s*[$€£¥]?\s*(?:B|(?i:billions?|bn))\s*\)|[$€£¥](?:(?i:b)|(?i:bn))\b"),
}
_DATA_SCALED = re.compile(r"(?i)(?<![\d.])(\d+)(\.\d+)?\s?(thousand|million|billion|trillion)s?\b"
                          r"|[$€£¥]\s?(\d+)(\.\d+)?(mm|mn|bn|[kmb])\b")


class DataIndex:
    """Every number in the conversation's data, read once: a figure is then a set lookup, not a search of the whole
    conversation (1 MB of tool output and 4,000 drawn numbers took 47 s before)."""

    def __init__(self, messages: Iterable[dict[str, Any]]) -> None:
        haystack = _haystack(messages)
        self.digits: set[str] = set()
        self.values: set[str] = set()
        self.scaled: set[tuple[str, float]] = set()
        for m in re.finditer(rf"(?<![\d.])(\d+)(\.\d+)?({_SCALE})?", haystack):
            whole, number = m.group(1), m.group(1) + (m.group(2) or "")
            self.digits.update({whole, number})      # 1240 is in 1240.5, as a search would have found it
            self.values.add(_key(float(number)))
            suffix = (m.group(3) or "").strip().lower()
            if suffix in SCALES:
                self._scaled(number, SCALES[suffix])
        for m in re.finditer(r"(?<![\d.,])(\d+),(\d{1,2})(?![\d,])", haystack):   # 9,87: a European decimal
            number = f"{m.group(1)}.{m.group(2)}"
            self.digits.update({number, m.group(2)})
            self.values.add(_key(float(number)))
        for m in _DATA_SCALED.finditer(haystack):    # 1.61 million, $12m, $4bn
            if m.group(1):
                self._scaled(m.group(1) + (m.group(2) or ""), SCALES[m.group(3).lower()])
            else:
                self._scaled(m.group(4) + (m.group(5) or ""), SCALES[m.group(6).lower()])
        self.units = {scale for scale, pattern in _UNITS.items() if pattern.search(haystack)}
        # Numbers the data writes as a percentage: 0.45 drawn is found where the data says 45%, not any 45.
        self.percents = {_key(float(m.group(1))) for m in
                         re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", haystack, re.I)}

    def _scaled(self, number: str, scale: float) -> None:
        self.scaled.add((number, scale))
        self.values.add(_key(float(number) * scale))

    def has_figure(self, figure: Figure) -> bool:
        digits, value = figure.digits, float(figure.digits)
        if figure.scale != 1.0:
            # $1,240M is in the data as 1240M, as 1240000000 or 1.24B, or as 1240 where the data states "millions".
            return ((digits, figure.scale) in self.scaled or _key(value * figure.scale) in self.values
                    or (digits in self.digits and figure.scale in self.units))
        if figure.percent:
            return digits in self.digits or _key(value) in self.values or _key(value / 100) in self.values
        # 0.45 drawn where the data says 45%.
        return (digits in self.digits or _key(value) in self.values
                or (value <= 1 and _key(value * 100) in self.percents))

    def has(self, raw: str, digits: str) -> bool:
        """For a figure as figures() gives it (raw, digits)."""
        for figure in _read(raw)[0]:
            if figure.digits == digits:
                return self.has_figure(figure)
        return self.has_figure(Figure(raw, digits))


def unfound_figures(visual: Visual, messages: Iterable[dict[str, Any]], drawn: str = "",
                    index: Optional[DataIndex] = None) -> list[str]:
    """The visual's figures (its title: line, its drawn text and its text: line) that appear nowhere in the
    conversation's data."""
    index = index or DataIndex(messages)
    out: list[str] = []
    # Each text on its own: an axis is a run inside the drawing, never across the drawing and the text line.
    for text in (visual.title, drawn or review(visual).figure_text, visual.text):
        for figure in _figures(text, index):
            if not index.has_figure(figure) and figure.raw not in out:
                out.append(figure.raw)
    return out


def notes(reply: str, messages: Iterable[dict[str, Any]]) -> list[str]:
    """Notes under the answer: figures a visual shows that this conversation's data doesn't contain, and visuals whose
    figures could not be checked. No note means every figure the check could read was found."""
    messages = list(messages)
    index: Optional[DataIndex] = None
    out: list[str] = []
    # Every visual, not the first three: the desktop draws up to three per text segment (review round 2).
    for visual in find_visuals(reply):
        name = f"“{visual.title}”" if visual.title else "this visual"
        verdict = review(visual)
        # A refused visual is still checked: the desktop shows its title and text: line instead, and its markup's
        # text where this parser read it (the desktop's may draw what this one refused).
        if verdict.reason == "unreadable markup":
            out.append(f"Visual {name}: its drawing could not be read here, so its figures were not checked. Treat its "
                       "numbers as unverified.")
        index = index or DataIndex(messages)
        missing = unfound_figures(visual, messages, verdict.figure_text or " ", index)
        if missing:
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
- No scripts, links, images, external fonts, animation, CSS comments or text drawn by CSS (content:): they are removed. Also write the answer in text; a visual never replaces it."""


def guide() -> str:
    """The system prompt's visuals section when the setting is on (LEAN_CHAT_VISUALS), else ""."""
    from agent.lean import settings

    return GUIDE if settings.chat_visuals() else ""
