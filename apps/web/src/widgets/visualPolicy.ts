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
const URL_ATTRS = new Set(["src", "srcset", "action", "formaction", "ping", "poster", "background", "lowsrc", "dynsrc",
  "xml:base", "codebase", "data", "manifest"]);

const CSS_BANNED: Array<[string, RegExp]> = [
  ["import", /@import/i],
  ["font-face", /@font-face/i],
  ["url", /url\s*\(\s*(?!["']?\s*#)/i],
  ["url", /image-set\s*\(/i],
  ["expression", /expression\s*\(/i],
  ["binding", /-moz-binding/i],
  ["behavior", /behavior\s*:/i],
  ["javascript", /javascript\s*:/i],
  ["escape", /\\/],
];
const PROLOG = /^\s*(?:<\?xml[^>]*\?>\s*|<!DOCTYPE[^>[]*>\s*|<!--[\s\S]*?-->\s*)*/i;
const HEADER = /^\s*(title|text|source)\s*:\s*(.*)$/i;

/** Why this CSS may not be used (empty: allowed). Comments go first, so they can't hide anything. */
export function cssProblems(css: string): string[] {
  const text = (css || "").replace(/\/\*[\s\S]*?\*\//g, "");
  const out: string[] = [];
  for (const [name, pattern] of CSS_BANNED) if (pattern.test(text) && !out.includes(name)) out.push(name);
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
  if (name === "href" || name === "xlink:href") return element === "use" && squashed.startsWith("#") ? "" : `attribute:${name}`;
  if (URL_ATTRS.has(name) || (name.startsWith("xmlns:") && name !== "xmlns:xlink")) return `attribute:${name}`;
  if (name === "style") {
    const problems = cssProblems(value);
    return problems.length ? `css:${problems[0]}` : "";
  }
  if (["javascript:", "vbscript:", "data:"].some((scheme) => squashed.includes(scheme))) return `attribute:${name}`;
  if (/url\((?!['"]?#)/.test(squashed)) return `attribute:${name}`;
  return "";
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
    if (!ALLOWED.has(tag)) {
      removed.push(`element:${tag}`);
      el.remove();
      return;
    }
    kept += 1;
    for (const attr of Array.from(el.attributes)) {
      const problem = attributeProblem(tag, attr.name, attr.value);
      if (problem) {
        removed.push(problem);
        el.removeAttributeNode(attr);
      }
    }
    if (tag === "style") {
      const problems = cssProblems(el.textContent || "");
      if (problems.length) {            // the whole <style> goes, reported by its reasons
        problems.forEach((p) => removed.push(`css:${p}`));
        el.remove();
        kept -= 1;
        return;
      }
    }
    Array.from(el.childNodes).forEach(dispatch);
  };
  Array.from(root.childNodes).forEach(dispatch);

  const distinct = Array.from(new Set(removed)).sort();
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
