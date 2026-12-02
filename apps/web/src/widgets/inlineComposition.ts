import type { Widget } from "./types";
import { validateWidget } from "./validate";

export type PresentationWidget = Extract<Widget, { type: "chart" | "stat" | "timeline" }>;
export type InlineComposition = { fallback: string; blocks: PresentationWidget[] };
const UNAVAILABLE = { fallback: "Inline visualization unavailable.", blocks: null };

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** The first composition schema carries presentation data only. */
export function parseInlineComposition(input: string): InlineComposition | typeof UNAVAILABLE {
  if (input.length > 16_000) return UNAVAILABLE;
  let candidate: unknown;
  try {
    candidate = JSON.parse(input);
  } catch {
    return UNAVAILABLE;
  }
  if (!record(candidate)) return UNAVAILABLE;
  const { blocks, fallback: text } = candidate;
  if (typeof text !== "string" || text.length > 800 || !text.trim()) return UNAVAILABLE;
  const fallback = text.trim();
  const unreadable = { fallback, blocks: null };
  if (candidate.version !== 1 || Object.keys(candidate).length !== 3) return unreadable;
  if (!Array.isArray(blocks) || !blocks.length || blocks.length > 6) return unreadable;

  const views: PresentationWidget[] = [];
  for (const block of blocks) {
    if (!record(block) || Object.keys(block).length !== 2 || !record(block.data)) return unreadable;
    if (block.type !== "chart" && block.type !== "stat" && block.type !== "timeline") return unreadable;
    if (block.type === "chart" && "source_url" in block.data) return unreadable;
    const view = validateWidget(block);
    if (!view || (view.type !== "chart" && view.type !== "stat" && view.type !== "timeline")) return unreadable;
    views.push(view);
  }
  return { fallback, blocks: views };
}
