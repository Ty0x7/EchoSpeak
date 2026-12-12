import React from "react";
import { CreationCard } from "../creations/CreationCard";
import { Comparison, MapCard, StatTiles, Timeline } from "./Blocks";
import { CitationChips, MediaGallery, ProductCarousel, ScoreCard } from "./Cards";
import { ChartView } from "./Chart";
import { useWidgetEnv } from "./env";
import type { InlineComposition, PresentationWidget } from "./inlineComposition";
import type { ArtifactRef, Widget } from "./types";
import { validateWidget } from "./validate";
import { WeatherCard } from "./Weather";
import { ObservationView } from "./ObservationCard";
import { McpAppView } from "./McpAppView";
import "./widgets.css";

/** One broken widget never takes the message down: it falls back to its plain-text fallback. */
class WidgetBoundary extends React.Component<{ fallback: React.ReactNode; children: React.ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: unknown) {
    console.warn("Widget failed to render; showing text instead.", error);
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

function PresentationView({ widget }: { widget: PresentationWidget }) {
  switch (widget.type) {
    case "chart": return <ChartView data={widget.data} />;
    case "stat": return <StatTiles data={widget.data} />;
    case "timeline": return <Timeline data={widget.data} />;
  }
}

export function InlineCompositionView({ composition }: { composition: InlineComposition }) {
  const descriptionId = React.useId();
  return (
    <WidgetBoundary fallback={<p className="wg-composition-text">{composition.fallback}</p>}>
      <div className="wg-composition" role="group" aria-label="Inline visualization" aria-describedby={descriptionId}>
        <span id={descriptionId} className="wg-sr">{composition.fallback}</span>
        {composition.blocks.map((widget, i) => <PresentationView key={i} widget={widget} />)}
      </div>
    </WidgetBoundary>
  );
}

const KIND_LABEL: Record<string, string> = { html: "App", svg: "SVG image", mermaid: "Diagram", markdown: "Document", code: "Code" };

export function ArtifactCard({ data }: { data: ArtifactRef }) {
  const { openArtifact } = useWidgetEnv();
  return (
    <button type="button" className="wg wg-artifact" onClick={() => openArtifact?.(data.id, data.version)} disabled={!openArtifact}>
      <span className="wg-artifact-icon" aria-hidden>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
          {data.kind === "html" ? <path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14" /> : data.kind === "mermaid" ? <path d="M5 5h5v5H5zM14 14h5v5h-5zM7.5 10v4.5h6.5" /> : <path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20zM14 3.5V8h4M9.5 12h5M9.5 15.5h5" />}
        </svg>
      </span>
      <span className="wg-artifact-text">
        <strong>{data.title}</strong>
        <small>{KIND_LABEL[data.kind] || data.kind}{data.language ? ` · ${data.language}` : ""} · v{data.version}</small>
      </span>
      <span className="wg-artifact-open">Open</span>
    </button>
  );
}

/** A plain-text fallback for any widget, used when it can't be drawn. */
function fallbackText(widget: Widget): string {
  switch (widget.type) {
    case "weather":
      return `${widget.data.location}: ${Math.round(widget.data.current.temp)}°${widget.data.units}`;
    case "product_carousel":
      return widget.data.items.map((i) => `${i.title} - ${i.price}`).join("\n");
    case "media":
    case "citations":
      return widget.data.items.map((i) => `${i.title || ""} ${i.url}`).join("\n");
    default:
      return "";
  }
}

export function WidgetView({ widget }: { widget: unknown }) {
  const { apiBase } = useWidgetEnv();
  const checked = validateWidget(widget);
  if (!checked) return null;
  const fallback = fallbackText(checked);
  const body = (() => {
    switch (checked.type) {
      case "weather":
        return <WeatherCard data={checked.data} />;
      case "chart":
      case "stat":
      case "timeline":
        return <PresentationView widget={checked} />;
      case "product_carousel":
        return <ProductCarousel data={checked.data} />;
      case "media":
        return <MediaGallery data={checked.data} />;
      case "citations":
        return <CitationChips data={checked.data} />;
      case "score_card":
        return <ScoreCard data={checked.data} />;
      case "comparison":
        return <Comparison data={checked.data} />;
      case "map":
        return <MapCard data={checked.data} />;
      case "creation":
        return <CreationCard id={checked.data.id} apiBase={apiBase} />;
      case "observation":
        return <ObservationView data={checked.data} apiBase={apiBase} />;
      case "mcp_app":
        return <McpAppView data={checked.data} apiBase={apiBase} />;
      case "artifact":
        return <ArtifactCard data={checked.data} />;
      default:
        return null;
    }
  })();
  return <WidgetBoundary fallback={fallback ? <pre className="wg-fallback">{fallback}</pre> : null}>{body}</WidgetBoundary>;
}
