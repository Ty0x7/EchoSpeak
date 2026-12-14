/**
 * The content policy for ```visual blocks: what a free-form SVG or HTML visual may contain before it is drawn.
 *
 * This is the second layer. The first is the sealed frame (VisualFrame.tsx): `sandbox=""` means no scripts and an
 * opaque origin with no storage and no access to the app, and its CSP `default-src 'none'` means no network. The
 * same rules run in the backend (apps/backend/agent/lean/visuals.py) for the figures check and the measurement;
 * visual-cases.json pins both to the same verdicts. The browser half is checked in a real browser:
 * apps/desktop/scripts/check-visual-frame-browser.cjs.
 */

export const MAX_BYTES = 24_000;
export const MAX_ELEMENTS = 2_000;
export const MAX_PER_REPLY = 3;
/**
 * Elements drawn again by <use> and by markers, in all. A nested <use> is refused outright (a 1.7 KB visual froze
 * Chromium), and markers never draw markers (three levels reached 1.35 GB at 10^5 copies, review round 2).
 */
export const MAX_COPIES = 20_000;
const TITLE_LIMIT = 80;
const TEXT_LIMIT = 600;

export const SVG_ELEMENTS = new Set([
  "svg", "g", "defs", "title", "desc", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text",
  "tspan", "lineargradient", "radialgradient", "stop", "clippath", "mask", "pattern", "marker", "symbol", "use",
  "style",
]);
export const HTML_ELEMENTS = new Set([
  "div", "span", "p", "br", "hr", "h1", "h2", "h3", "h4", "strong", "em", "b", "i", "small", "sub", "sup", "ul",
  "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "figure", "figcaption", "section",
  "header", "footer", "style",
]);
const ALLOWED = new Set([...SVG_ELEMENTS, ...HTML_ELEMENTS]);
const UNWRAP = new Set(["a"]);
const NOT_RENDERED = new Set(["style", "title", "desc"]);
/** Outside <svg> a browser draws these (desc as an unknown element), so there they go. */
const SVG_ONLY = new Set(["title", "desc"]);
const SVG_NS = "http://www.w3.org/2000/svg";
const URL_ATTRS = new Set(["src", "srcset", "action", "formaction", "ping", "poster", "background", "lowsrc", "dynsrc",
  "xml:base", "codebase", "data", "manifest"]);
/** <ol start> and <li value> draw numbers the backend's figures check can't read. */
const NUMBERING_ATTRS = new Set(["start", "value"]);
/**
 * url(#id) points inside the visual. It stays only where it is never loaded as an image: Chromium fetched the page's
 * own address for background: url(#x) and cursor="url(#x)", and for none of these.
 */
const URL_REFERENCE = new Set(["fill", "stroke", "clip-path", "mask", "marker", "marker-start", "marker-mid", "marker-end"]);
/**
 * Markers draw a copy of their content at a shape's vertices. A marker reference stays only on a shape (markers
 * inherit, so one on a group would reach every shape in it) outside the elements whose content is drawn by reference;
 * there a marker would draw markers. The backend (visuals.py) uses the same rules.
 */
const MARKER_ATTRS = ["marker", "marker-start", "marker-mid", "marker-end"];
const MARKER_SHAPES = new Set(["path", "line", "polyline", "polygon"]);
const RESOURCES = new Set(["marker", "pattern", "mask", "clippath", "symbol"]);
const MARKER_PROPERTY = /(?<![\w-])(marker(?:-start|-mid|-end)?)\s*:\s*([^;}]*)/gi;
/**
 * What a copy paints beyond its elements: a mask, clip path, filter or group opacity is a layer per copy, and dashes
 * can split a path into a million segments per copy. Content drawn by reference (a marker, pattern or symbol, the
 * element itself included) and a <use> draw plainly; a <use> of anything carrying one is refused; a style sheet setting
 * one goes when the visual has copies; and dashes, which are inherited, go everywhere when it has copies. As the backend.
 */
// Text shadows, blend modes and isolation make a layer too (review round 5).
const COPY_EFFECTS = ["mask", "clip-path", "stroke-dasharray", "filter", "opacity", "text-shadow", "mix-blend-mode", "isolation"];
const COPY_EFFECT_PROPERTY = /(?<![\w-])(?:-webkit-)?(?:mask(?:-[a-z-]+)?|clip-path|stroke-dasharray|filter|opacity|text-shadow|mix-blend-mode|isolation)\s*:/i;
const DASH_PROPERTY = /(?<![\w-])stroke-dasharray\s*:/i;
const COPIED_CONTENT = new Set(["marker", "pattern", "symbol"]);
/**
 * A reference inside the visual is accepted in one strict spelling only, "#id" or url(#id), the id letters, digits,
 * "_" and "-": a browser resolves other spellings by its own rules ("#a 0", "#%61", url(#\6d)) where the policy would
 * look up something else and count no copies (review round 3). A reference the policy can't read the same way goes.
 */
const ID = "[A-Za-z_][A-Za-z0-9_-]{0,63}";
const HREF = new RegExp(`^#(${ID})$`);
const STRICT_URL = new RegExp(`^url\\(\\s*(["']?)#(${ID})\\1\\s*\\)`, "i");
// eslint-disable-next-line no-control-regex
const C0_EDGES = /^[\x00-\x20]+|[\x00-\x20]+$/g;

function strictUrls(value: string): boolean {
  const urls = /url\s*\(/gi;
  for (let m = urls.exec(value); m; m = urls.exec(value)) {
    if (!STRICT_URL.test(value.slice(m.index))) return false;
  }
  return true;
}
const NUMBERS = /[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/g;

// Checked against the CSS as written, nothing removed first: a comment can open inside a string ("/*") and hide what
// follows from a checker that strips comments, so no comment is allowed at all. Same order as the backend.
const CSS_BANNED: Array<[string, RegExp | null]> = [
  ["comment", /\/\*/],
  ["import", /@import/i],
  ["font-face", /@font-face/i],
  ["url", null],                    // urlProblem
  ["url", /image-set\s*\(/i],
  ["url", /(?<![\w-])(?:src|image)\s*\(/i],   // load nothing in Chromium 158; other engines may
  ["expression", /expression\s*\(/i],
  ["binding", /-moz-binding/i],
  ["behavior", /behavior\s*:/i],
  ["javascript", /javascript\s*:/i],
  ["escape", /\\/],
  // Text that CSS draws (content:, counters, list markers) is invisible to the figures check.
  ["generated text", /(?<![\w-])(?:content|counter-reset|counter-increment|counter-set)\s*:|@counter-style|(?<![\w-])attr\s*\(|(?<![\w-])symbols\s*\(|(?<![\w-])list-style(?:-type)?\s*:[^;}]*["']/i],
];
const PROLOG = /^\s*(?:<\?xml[^>]*\?>\s*|<!DOCTYPE[^>[]*>\s*|<!--[\s\S]*?-->\s*)*/i;
const HEADER = /^\s*(title|text|source)\s*:\s*(.*)$/i;

/** A url() that may load something: not a #reference, or a #reference on a property that loads images. */
function urlProblem(css: string): boolean {
  const urls = /url\s*\(/gi;
  for (let m = urls.exec(css); m; m = urls.exec(css)) {
    if (!STRICT_URL.test(css.slice(m.index))) return true;
    const declaration = /^\s*([\w-]+)\s*:\s*$/.exec(css.slice(0, m.index).split(/[;{}]/).pop() || "");
    if (!declaration || !URL_REFERENCE.has(declaration[1].toLowerCase())) return true;
  }
  return false;
}

/** Why this CSS may not be used (empty: allowed), in a fixed order (the backend uses the same). */
export function cssProblems(css: string): string[] {
  const text = css || "";
  const out: string[] = [];
  for (const [name, pattern] of CSS_BANNED) {
    if ((pattern ? pattern.test(text) : urlProblem(text)) && !out.includes(name)) out.push(name);
  }
  return out;
}

function squash(value: string): string {
  // eslint-disable-next-line no-control-regex
  return (value || "").replace(/[\x00-\x20\x7f]+/g, "").toLowerCase();
}

/** The removal reason for this attribute on this element ("" when it may stay). */
export function attributeProblem(element: string, attrName: string, value: string): string {
  const name = attrName.toLowerCase();
  if (name.startsWith("on")) return `attribute:${name}`;
  const squashed = squash(value);
  if (name === "href" || name === "xlink:href") return element === "use" && reference(value) ? "" : `attribute:${name}`;
  if (URL_ATTRS.has(name) || NUMBERING_ATTRS.has(name) || (name.startsWith("xmlns:") && name !== "xmlns:xlink")) return `attribute:${name}`;
  if (name === "style") {
    const problems = cssProblems(value);
    return problems.length ? `css:${problems[0]}` : "";
  }
  // A presentation attribute is read as CSS, where an escape can spell url( (cursor="\75rl(...)"): no escapes.
  if ((value || "").includes("\\")) return `attribute:${name}`;
  // The same ban list as for CSS: image-set(), src() and image() load from a presentation attribute too (review
  // round 4). url() is checked below.
  if (CSS_BANNED.some(([, pattern]) => pattern !== null && pattern.test(value || ""))) return `attribute:${name}`;
  if (["javascript:", "vbscript:", "data:"].some((scheme) => squashed.includes(scheme))) return `attribute:${name}`;
  if (squashed.includes("url(") && (/url\((?!['"]?#)/.test(squashed) || !URL_REFERENCE.has(name) || !strictUrls(value))) {
    return `attribute:${name}`;
  }
  return "";
}

function urlId(value: string): string {
  const m = STRICT_URL.exec((value || "").trimStart());
  return m ? m[2] : "";
}

/** A shape's points: exact for a line, polyline or polygon; for a path an upper bound (every number and close). */
function vertices(el: Element): number {
  const tag = el.localName.toLowerCase();
  if (tag === "line") return 2;
  if (tag === "polyline" || tag === "polygon") return Math.max(2, Math.floor(((el.getAttribute("points") || "").match(NUMBERS) || []).length / 2));
  if (tag === "path") {
    const d = el.getAttribute("d") || "";
    return Math.max(2, (d.match(NUMBERS) || []).length + (d.match(/[Zz]/g) || []).length);
  }
  return 0;
}

/**
 * What drawing one copy of an element and everything in it costs: 1 per element, plus each shape's points, plus each
 * drawn character of its text (a glyph is painted again in every copy; review round 4).
 */
function paintWeight(el: Element): number {
  let total = [el, ...Array.from(el.querySelectorAll("*"))].reduce((sum, e) => sum + 1 + vertices(e), 0);
  const walker = el.ownerDocument.createTreeWalker(el, 4 | 8 /* SHOW_TEXT | SHOW_CDATA_SECTION */);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    let hidden = false;
    for (let p = node.parentElement; p; p = p.parentElement) {
      if (NOT_RENDERED.has(p.localName.toLowerCase())) { hidden = true; break; }
      if (p === el) break;
    }
    if (!hidden) total += (node.nodeValue || "").replace(/\s/g, "").length;
  }
  return total;
}

function hasCopyEffect(el: Element): boolean {
  return COPY_EFFECTS.some((name) => el.hasAttribute(name)) || COPY_EFFECT_PROPERTY.test(el.getAttribute("style") || "");
}

/** The removal reason for a mask, clip path, dash pattern or filter on content drawn by reference. */
export function copyEffectProblem(attrName: string, value: string, inCopied: boolean): string {
  if (!inCopied) return "";
  const name = attrName.toLowerCase();
  if (COPY_EFFECTS.includes(name)) return `attribute:${name}`;
  if (name === "style" && COPY_EFFECT_PROPERTY.test(value || "")) return "css:copied-effect";
  return "";
}

function hasMarkerProperty(css: string): boolean {
  MARKER_PROPERTY.lastIndex = 0;
  return MARKER_PROPERTY.test(css || "");
}

/** The removal reason for a marker reference that may not stay ("" otherwise). The backend's marker_problem. */
export function markerProblem(element: string, attrName: string, value: string, inResource: boolean): string {
  const name = attrName.toLowerCase();
  let reason = "";
  if (MARKER_ATTRS.includes(name)) reason = `attribute:${name}`;
  else if (name === "style" && hasMarkerProperty(value)) reason = "css:marker";
  else return "";
  return MARKER_SHAPES.has(element) && !inResource ? "" : reason;
}

/** [copies, marker id] for each marker a kept shape draws: one at its start and end, one per middle vertex. */
function markerCopies(el: Element): Array<[number, string]> {
  const tag = el.localName.toLowerCase();
  if (!MARKER_SHAPES.has(tag)) return [];
  const points = vertices(el);
  const per: Record<string, number> = { "marker-start": 1, "marker-end": 1, "marker-mid": Math.max(0, points - 2), marker: points };
  const out: Array<[number, string]> = [];
  for (const name of ["marker", "marker-start", "marker-mid", "marker-end"]) {
    const value = el.getAttribute(name);
    const target = value === null ? "" : urlId(value);
    if (target) out.push([per[name], target]);
  }
  const style = el.getAttribute("style") || "";
  MARKER_PROPERTY.lastIndex = 0;
  for (let m = MARKER_PROPERTY.exec(style); m; m = MARKER_PROPERTY.exec(style)) {
    const target = urlId(m[2]);
    if (target) out.push([per[m[1].toLowerCase()], target]);
  }
  return out;
}

/** Inside an element whose content is drawn by reference (`except` leaves one out). */
function inResource(el: Element, root: Element, except = ""): boolean {
  for (let p = el.parentElement; p && p !== root; p = p.parentElement) {
    const tag = p.localName.toLowerCase();
    if (RESOURCES.has(tag) && tag !== except) return true;
  }
  return false;
}

/** Inside a marker, pattern or symbol: content drawn again wherever it is used. */
function inCopied(el: Element, root: Element): boolean {
  for (let p = el.parentElement; p && p !== root; p = p.parentElement) {
    if (COPIED_CONTENT.has(p.localName.toLowerCase())) return true;
  }
  return false;
}

export type VisualBlock = { title: string; text: string; source: string; body: string; kind: "svg" | "html" };

/** A ```visual block: header lines (title:, text:, source:), then markup from the first line that starts with "<". */
export function parseVisualBlock(source: string): VisualBlock {
  const headers: Record<string, string> = {};
  const lines = (source || "").split("\n");
  let start = lines.length;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].trimStart().startsWith("<")) { start = i; break; }
    const match = HEADER.exec(lines[i]);
    if (match && !(match[1].toLowerCase() in headers)) headers[match[1].toLowerCase()] = match[2].trim();
  }
  const body = lines.slice(start).join("\n").trim();
  const kind = body.replace(PROLOG, "").slice(0, 4).toLowerCase() === "<svg" ? "svg" : "html";
  return { title: (headers.title || "").slice(0, TITLE_LIMIT), text: (headers.text || "").slice(0, TEXT_LIMIT),
    source: headers.source || "", body, kind };
}

export type VisualVerdict = {
  outcome: "ok" | "cleaned" | "rejected";
  removed: string[];
  reason: string;
  text: string;      // what the visual draws as text
  markup: string;    // what may be drawn ("" when rejected)
};

const ELEMENT = 1, TEXT = 3;

function defaultParse(html: string): Document {
  return new DOMParser().parseFromString(html, "text/html");
}

/** The policy's verdict, and the cleaned markup to draw. `parse` is the browser's HTML parser. */
export function sanitizeVisual(body: string, parse: (html: string) => Document = defaultParse): VisualVerdict {
  const rejected = (reason: string, removed: string[] = []): VisualVerdict => ({ outcome: "rejected", removed, reason, text: "", markup: "" });
  if (!body.trim()) return rejected("empty");
  if (new TextEncoder().encode(body).length > MAX_BYTES) return rejected("too large");
  if (/<!ENTITY/i.test(body)) return rejected("entity declarations");
  let doc: Document;
  try {
    // An explicit <body>: without it a leading <meta> or <link> would be parsed into <head>.
    doc = parse(`<!DOCTYPE html><html><head></head><body>${body.replace(PROLOG, "")}</body></html>`);
  } catch {
    return rejected("unreadable markup");
  }
  const root = doc.body;
  if (root.querySelectorAll("*").length > MAX_ELEMENTS) return rejected("too many elements");
  const removed: string[] = [];
  const effectSheets: Element[] = [];
  const dashed: Element[] = [];          // kept dashes, removed if the visual turns out to have copies
  let kept = 0;

  const dispatch = (node: Node): void => {
    if (node.nodeType === TEXT) return;
    if (node.nodeType !== ELEMENT) { node.parentNode?.removeChild(node); return; }   // comments, processing instructions
    const el = node as Element;
    const tag = el.localName.toLowerCase();
    if (UNWRAP.has(tag)) {
      removed.push(`element:${tag}`);
      const kids = Array.from(el.childNodes);
      for (const kid of kids) el.parentNode?.insertBefore(kid, el);
      el.remove();
      kids.forEach(dispatch);
      return;
    }
    if (!ALLOWED.has(tag) || (SVG_ONLY.has(tag) && el.namespaceURI !== SVG_NS)) {
      removed.push(`element:${tag}`);
      el.remove();
      return;
    }
    if (tag === "use" && inResource(el, root, "symbol")) {
      // A <use> inside a marker, pattern, mask or clip path would draw its copies wherever that resource is drawn.
      removed.push("element:use");
      el.remove();
      return;
    }
    kept += 1;
    const resource = inResource(el, root);
    const copied = inCopied(el, root) || COPIED_CONTENT.has(tag) || tag === "use";
    for (const attr of Array.from(el.attributes)) {
      const problem = attributeProblem(tag, attr.name, attr.value) || markerProblem(tag, attr.name, attr.value, resource)
        || copyEffectProblem(attr.name, attr.value, copied);
      if (problem) {
        removed.push(problem);
        el.removeAttributeNode(attr);
      }
    }
    if (tag === "style") {
      // Inside <svg> a browser reads tags in a <style> as elements, and removing them would join the text around them
      // (ur<x/>l becomes url): any markup there, CDATA aside, and the whole <style> goes, before its children are seen.
      const css = (el.textContent || "").replace(/<!\[CDATA\[|\]\]>/g, "");
      const problems = cssProblems(css);
      if (el.children.length || css.includes("<")) problems.push("markup");
      if (hasMarkerProperty(css)) problems.push("marker");   // a selector can reach inside a marker
      if (problems.length) {            // the whole <style> goes, reported by its reasons
        problems.forEach((p) => removed.push(`css:${p}`));
        el.remove();
        kept -= 1;
        return;
      }
      if (COPY_EFFECT_PROPERTY.test(css)) effectSheets.push(el);   // stays unless the visual has copies
    }
    if (el.hasAttribute("stroke-dasharray") || DASH_PROPERTY.test(el.getAttribute("style") || "")) dashed.push(el);
    Array.from(el.childNodes).forEach(dispatch);
  };
  Array.from(root.childNodes).forEach(dispatch);

  const total = copies(root);
  if (total && effectSheets.length) {
    // A selector can reach content drawn by reference: in a visual with copies, a sheet setting a copy effect goes.
    for (const sheet of effectSheets) { removed.push("css:copied-effect"); sheet.remove(); kept -= 1; }
  }
  if (total) {
    // Dashes are inherited into copies (from a marker's ancestors, or a <use>'s): none anywhere.
    for (const el of dashed) {
      if (el.hasAttribute("stroke-dasharray")) { removed.push("attribute:stroke-dasharray"); el.removeAttribute("stroke-dasharray"); }
      if (DASH_PROPERTY.test(el.getAttribute("style") || "")) { removed.push("css:copied-effect"); el.removeAttribute("style"); }
    }
  }
  const distinct = Array.from(new Set(removed)).sort();
  if (total === null || total > MAX_COPIES) return rejected("too many copies", distinct);
  const texts: string[] = [];
  const walker = doc.createTreeWalker(root, 4 /* NodeFilter.SHOW_TEXT */);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    let hidden = false;
    for (let p = node.parentElement; p && p !== root; p = p.parentElement) {
      if (NOT_RENDERED.has(p.localName.toLowerCase())) { hidden = true; break; }
    }
    const data = (node as Text).data;
    if (!hidden && data.trim()) texts.push(data);
  }
  const text = texts.join(" ").split(/\s+/).filter(Boolean).join(" ");
  if (!kept) return rejected("nothing drawable", distinct);
  return { outcome: distinct.length ? "cleaned" : "ok", removed: distinct, reason: "", text, markup: root.innerHTML };
}

/** The id a <use> href names, in the one spelling the policy and a browser read the same way ("" otherwise). */
function reference(value: string): string {
  const m = HREF.exec((value || "").replace(C0_EDGES, ""));
  return m ? m[1] : "";
}

/**
 * The paint weight drawn again by <use> and by markers; null for a <use> of something that holds a <use>, a marker
 * reference or a copy effect (copies of copies, a loop, or a layer per copy).
 */
function copies(root: Element): number | null {
  const ids = new Map<string, Element>();
  for (const el of Array.from(root.querySelectorAll("[id]"))) {
    const id = el.getAttribute("id") || "";
    if (!ids.has(id)) ids.set(id, el);                 // the first in document order, as the browser resolves it
  }
  const all = (el: Element): Element[] => [el, ...Array.from(el.querySelectorAll("*"))];
  // Each target is walked once, however many times it is used (review round 5: ~4M visits at the limits).
  const weights = new Map<Element, number>();
  const weight = (el: Element): number => {
    if (!weights.has(el)) weights.set(el, paintWeight(el));
    return weights.get(el)!;
  };
  const refused = new Map<Element, boolean>();
  const copiesCopies = (el: Element): boolean => {
    if (!refused.has(el)) {
      refused.set(el, all(el).some((e) => e.localName === "use" || markerCopies(e).length > 0 || hasCopyEffect(e)));
    }
    return refused.get(el)!;
  };
  let total = 0;
  for (const use of Array.from(root.querySelectorAll("use"))) {
    const target = ids.get(reference(use.getAttribute("href") ?? use.getAttribute("xlink:href") ?? ""));
    if (!target) continue;
    if (copiesCopies(target)) return null;
    total += weight(target);
  }
  for (const el of Array.from(root.querySelectorAll("*"))) {
    for (const [count, id] of markerCopies(el)) {
      const target = ids.get(id);
      if (target) total += count * weight(target);
    }
  }
  return total;
}

/**
 * The start offset of the line of each visual block's opening fence, by the one grammar the backend also reads by
 * (agent/lean/visuals.py visual_fences): three or more backticks or tildes at the start of a line, at most three
 * spaces in, whose info string's first word is "visual" in any case; closed by a fence of the same character at least
 * as long, or by the end of the reply. Fences inside other fenced blocks are code. A visual inside a list item or a
 * quote is not drawn: the backend's figures check doesn't read it.
 */
export function visualFenceLines(markdown: string): number[] {
  const out: number[] = [];
  const lines = (markdown || "").split("\n");
  const starts: number[] = [];
  let offset = 0;
  for (const line of lines) { starts.push(offset); offset += line.length + 1; }
  const clean = (line: string) => line.replace(/\r$/, "");
  for (let i = 0; i < lines.length; i++) {
    const opening = /^( {0,3})(`{3,}|~{3,})(.*)$/.exec(clean(lines[i]));
    if (!opening || (opening[2][0] === "`" && opening[3].includes("`"))) continue;
    const fence = opening[2];
    let j = i + 1;
    for (; j < lines.length; j++) {
      const closing = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(clean(lines[j]));
      if (closing && closing[1][0] === fence[0] && closing[1].length >= fence.length) break;
    }
    if ((opening[3].trim().split(/\s+/)[0] || "").toLowerCase() === "visual") out.push(starts[i]);
    i = j;
  }
  return out;
}

export type VisualTheme = {
  fg: string; muted: string; accent: string; grid: string; font: string; series: string[];
  /** The page's color-scheme. It must match, or Chromium paints the frame an opaque (white) backdrop. */
  scheme?: string;
};

const SAFE_VALUE = /^[#(),.%\w\s'"-]{1,120}$/;

function themeValue(value: string, fallback: string): string {
  const v = (value || "").trim();
  return SAFE_VALUE.test(v) && !/[<>;{}\\]/.test(v) ? v : fallback;
}

/** The frame's whole document: a CSP that allows no fetch of any kind, the theme as variables, then the markup. */
export function buildSrcdoc(markup: string, kind: "svg" | "html", theme: VisualTheme): string {
  const series = Array.from({ length: 5 }, (_, i) => `--c${i + 1}:${themeValue(theme.series[i] || "", "#3987e5")};`).join("");
  const vars = `--fg:${themeValue(theme.fg, "#e6e6e6")};--muted:${themeValue(theme.muted, "#9a9a9a")};`
    + `--accent:${themeValue(theme.accent, "#3987e5")};--grid:${themeValue(theme.grid, "#444444")};`
    + `--font:${themeValue(theme.font, "system-ui, sans-serif")};${series}`
    + `color-scheme:${/^(normal|light|dark)( (light|dark))?$/.test(theme.scheme || "") ? theme.scheme : "normal"};`;
  const layout = kind === "svg"
    ? "svg{display:block;width:100%;height:auto;max-height:100vh}"
    : "table{border-collapse:collapse}th,td{border-bottom:1px solid var(--grid);padding:4px 8px;text-align:left}"
      + "h1,h2,h3,h4{margin:.2em 0 .4em}";
  return "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
    + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">"
    + `<style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--fg);font:13px/1.45 var(--font)}${layout}</style>`
    + `</head><body>${markup}</body></html>`;
}

/** width / height of the root <svg>'s viewBox, for the frame's aspect ratio (null: use a fixed height). */
export function viewBoxRatio(markup: string): number | null {
  const match = /<svg\b[^>]*\bviewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(markup);
  if (!match) return null;
  const w = Number(match[1]), h = Number(match[2]);
  return w > 0 && h > 0 ? w / h : null;
}

/**
 * A height for an HTML visual. The frame has no scripts, so it can't measure itself: estimate from the rows it
 * draws (block elements and table rows, or wrapped text at ~90 characters a line). It scrolls inside if short.
 */
export function estimateHtmlHeight(markup: string, text: string): number {
  const blocks = (markup.match(/<(?:p|div|li|tr|h[1-4]|br|hr|caption|figcaption|section|header|footer)\b/gi) || []).length;
  const rows = Math.max(1, blocks, Math.ceil((text || "").length / 90));
  return Math.min(480, Math.max(64, 24 + rows * 24));
}
