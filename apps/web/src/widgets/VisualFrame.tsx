import React from "react";
import { SERIES_COLORS } from "./Chart";
import { buildSrcdoc, estimateHtmlHeight, parseVisualBlock, sanitizeVisual, viewBoxRatio, type VisualTheme } from "./visualPolicy";

/**
 * A ```visual block drawn in a sealed frame.
 *
 * - `sandbox=""` (nothing allowed): no scripts, no forms, no pop-ups, no navigation of the app, and an opaque origin,
 *   so no cookies or storage and no reach into this page, its data or the desktop's IPC.
 * - The frame's own CSP (buildSrcdoc) is `default-src 'none'`: no image, font, style sheet or frame is fetched from
 *   anywhere, the network or this machine. A srcdoc document also inherits the app's CSP; both apply.
 * - The markup has passed the content policy first (visualPolicy.ts). A rejected visual shows its text instead.
 * - The frame takes no pointer input (widgets.css .vf-frame): a link the policy missed can't be clicked, and nothing
 *   inside can pose as the app's own controls. The model's source: line is shown as stated, not as checked.
 * Without scripts the frame can't size itself: an SVG takes its viewBox's proportions (320 px tall without one),
 * HTML a height estimated from its rows.
 */
const SVG_HEIGHT = 320;
const MAX_HEIGHT = 480;

function readTheme(): VisualTheme {
  if (typeof document === "undefined") {
    return { fg: "#e6e6e6", muted: "#9a9a9a", accent: "#3987e5", grid: "#444444", font: "system-ui, sans-serif", series: SERIES_COLORS.slice(0, 5) };
  }
  // Theme tokens can be built from other variables (rgba(var(--es-edge-rgb), …)) that don't exist inside the
  // frame: resolve each to a computed colour here.
  const probe = document.createElement("span");
  probe.style.display = "none";
  document.body.appendChild(probe);
  const color = (name: string, fallback: string) => {
    probe.style.color = "";
    probe.style.color = `var(${name}, ${fallback})`;
    return getComputedStyle(probe).color || fallback;
  };
  const root = getComputedStyle(document.documentElement);
  const theme = {
    fg: color("--es-text", "#e6e6e6"), muted: color("--es-text-3", "#9a9a9a"), accent: color("--es-accent", "#3987e5"),
    grid: color("--es-line-2", "#444444"), font: root.getPropertyValue("--es-font").trim() || "system-ui, sans-serif",
    series: SERIES_COLORS.slice(0, 5), scheme: root.colorScheme,
  };
  probe.remove();
  return theme;
}

/** Re-render when the app switches theme (an attribute on <html> changes), so the frame's colours follow. */
function useThemeVersion(): number {
  const [version, setVersion] = React.useState(0);
  React.useEffect(() => {
    if (typeof MutationObserver === "undefined") return;
    const observer = new MutationObserver(() => setVersion((n) => n + 1));
    observer.observe(document.documentElement, { attributes: true });
    return () => observer.disconnect();
  }, []);
  return version;
}

export function VisualFrame({ source, streaming = false, beyondLimit = false, nested = false }: {
  source: string; streaming?: boolean; beyondLimit?: boolean;
  /** Inside a list item or a quote, or a fence the backend doesn't read as a visual: shown as text only. */
  nested?: boolean;
}) {
  const block = React.useMemo(() => parseVisualBlock(source), [source]);
  const verdict = React.useMemo(
    () => (streaming || beyondLimit || nested ? null : sanitizeVisual(block.body)), [block, streaming, beyondLimit, nested]);
  const themeVersion = useThemeVersion();
  const srcDoc = React.useMemo(
    () => (verdict && verdict.outcome !== "rejected" ? buildSrcdoc(verdict.markup, block.kind, readTheme()) : ""),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [verdict, block.kind, themeVersion],
  );
  const title = block.title || "Visual";
  if (streaming) return <div className="wg-diagram-wait" role="status">Preparing visual…</div>;
  const fallbackText = block.text || verdict?.text || "";
  if (!verdict || verdict.outcome === "rejected") {
    const why = beyondLimit ? "only the first three visuals of a reply are drawn"
      : nested ? "not drawn: a visual must start its own line, outside lists and quotes"
      : `not drawn: ${verdict?.reason || "unreadable"}`;
    return (
      <figure className="vf vf-fallback" data-visual-outcome="rejected">
        <figcaption className="vf-title">{title}</figcaption>
        {fallbackText ? <p className="vf-text">{fallbackText}</p> : null}
        <small className="vf-meta">{why}</small>
      </figure>
    );
  }
  const ratio = block.kind === "svg" ? viewBoxRatio(verdict.markup) : null;
  const frameStyle: React.CSSProperties = ratio
    ? { aspectRatio: String(ratio), maxHeight: MAX_HEIGHT }
    : { height: block.kind === "html" ? estimateHtmlHeight(verdict.markup, verdict.text) : SVG_HEIGHT };
  const removed = verdict.removed.length;
  return (
    <figure className="vf" data-visual-outcome={verdict.outcome}>
      <iframe
        className="vf-frame"
        sandbox=""
        // Out of the Tab order: pointer-events: none stops the mouse, not the keyboard (review round 2: Tab reached a
        // raw link in the frame and Enter loaded it).
        tabIndex={-1}
        referrerPolicy="no-referrer"
        loading="lazy"
        title={title}
        srcDoc={srcDoc}
        style={frameStyle}
      />
      <figcaption className="vf-meta">
        <span className="vf-title">{title}</span>
        {block.source ? <span> · stated source: {block.source}</span> : null}
        {removed ? <span> · {removed} item{removed === 1 ? "" : "s"} removed</span> : null}
      </figcaption>
      {fallbackText ? <p className="vf-alt">{fallbackText}</p> : null}
    </figure>
  );
}
