import { describe, expect, it } from "vitest";
import { parseInlineComposition } from "./inlineComposition";

const envelope = (blocks: unknown[]) => JSON.stringify({ version: 1, fallback: "Evidence summary", blocks });
const stat = { type: "stat", data: { items: [{ label: "Cases", value: "10" }] } };
const timeline = { type: "timeline", data: { items: [{ title: "Independent review" }] } };
const chart = { type: "chart", data: { labels: ["A"], series: [{ name: "Verified", values: [1] }] } };

describe("presentation-only inline composition", () => {
  it("composes multiple existing native blocks and keeps the fallback", () => {
    const view = parseInlineComposition(envelope([stat, timeline, chart]));
    expect(view.fallback).toBe("Evidence summary");
    expect(view.blocks?.map(block => block.type)).toEqual(["stat", "timeline", "chart"]);
  });
  it.each(["mcp_app", "artifact", "map", "media", "html", "action"])("excludes %s blocks", type => {
    expect(parseInlineComposition(envelope([stat, { type, data: {} }]))).toEqual({
      fallback: "Evidence summary", blocks: null,
    });
  });
  it("rejects authority fields, external resources and invalid or oversized input", () => {
    expect(parseInlineComposition(envelope([{ ...stat, approval: "allow" }])).blocks).toBeNull();
    expect(parseInlineComposition(envelope([{ ...chart, data: { ...chart.data, source_url: "https://example.test" } }])).blocks).toBeNull();
    expect(parseInlineComposition(envelope([{ ...chart, data: { ...chart.data, source_url: null } }])).blocks).toBeNull();
    expect(parseInlineComposition(envelope(Array.from({ length: 6 }, () => stat))).blocks).toHaveLength(6);
    expect(parseInlineComposition(envelope(Array.from({ length: 7 }, () => stat))).blocks).toBeNull();
    expect(parseInlineComposition(" ".repeat(16_001)).blocks).toBeNull();
    expect(parseInlineComposition("invalid")).toEqual({ fallback: "Inline visualization unavailable.", blocks: null });
  });
  it("projects nested fields through native validators", () => {
    const malicious = { ...stat, data: { items: [{ label: "Cases", value: "10", action: "run" }] } };
    expect(parseInlineComposition(envelope([malicious])).blocks).toEqual(parseInlineComposition(envelope([stat])).blocks);
  });
});
