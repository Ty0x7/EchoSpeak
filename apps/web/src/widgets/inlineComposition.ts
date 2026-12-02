import type { Widget } from "./types";
import { validateWidget } from "./validate";

type PresentationWidget = Extract<Widget, { type: "chart" | "stat" | "timeline" }>;
export type InlineComposition = { version: 1; fallback: string; blocks: PresentationWidget[] };

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** The first composition schema carries presentation data only. */
export function parseInlineComposition(input: string): InlineComposition | null {
  if (input.length > 16_000) return null;
  let candidate: unknown;
  try {
    candidate = JSON.parse(input);
  } catch {
    return null;
  }
  if (!record(candidate) || candidate.version !== 1 || Object.keys(candidate).length !== 3) return null;
  const { blocks, fallback } = candidate;
  if (typeof fallback !== "string" || !fallback.trim() || fallback.length > 800) return null;
  if (!Array.isArray(blocks) || !blocks.length || blocks.length > 6) return null;

  const views: PresentationWidget[] = [];
  for (const block of blocks) {
    if (!record(block) || Object.keys(block).length !== 2 || !record(block.data)) return null;
    if (block.type !== "chart" && block.type !== "stat" && block.type !== "timeline") return null;
    if (block.type === "chart" && block.data.source_url) return null;
    const view = validateWidget(block);
    if (!view || (view.type !== "chart" && view.type !== "stat" && view.type !== "timeline")) return null;
    views.push(view);
  }
  return { version: 1, fallback: fallback.trim(), blocks: views };
}
