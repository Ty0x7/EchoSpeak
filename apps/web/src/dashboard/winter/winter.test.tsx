import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { isLit, plan } from "./draw";
import { isWinter } from "./season";

const saved = new Map<string, string>();
beforeEach(() => { saved.clear(); vi.resetModules(); vi.stubGlobal("localStorage", { getItem: (key: string) => saved.get(key) ?? null, setItem: (key: string, value: string) => void saved.set(key, value) }); });
afterEach(() => { vi.unstubAllGlobals(); });

describe("the winter look", () => {
  it("shows from 1 December to 6 January", () => {
    const days: [number, number, number, boolean][] = [[2026, 10, 30, false], [2026, 11, 1, true], [2026, 11, 31, true], [2027, 0, 1, true], [2027, 0, 6, true], [2027, 0, 7, false], [2027, 6, 1, false]];
    for (const [year, month, day, shown] of days) expect(isWinter(new Date(year, month, day, 12))).toBe(shown);
  });

  it("saves the choice to hide it, and is gone after the season", async () => {
    vi.useFakeTimers({ now: new Date(2026, 11, 24, 12) });
    const look = async () => { const { WinterScene } = await import("./WinterScene"); return renderToStaticMarkup(<WinterScene />); };
    expect(await look()).toContain("Hide the winter look");
    (await import("./season")).setWinterHidden(true); vi.resetModules();
    expect(saved.get("echospeak.winter")).toBe("off");
    vi.setSystemTime(new Date(2027, 1, 1)); expect(await look()).toBe("");
    vi.useRealTimers();
  });

  it("keeps the tree inside the window and off the message box", () => {
    for (const w of [180, 260, 326, 558, 950, 1400]) for (const h of [220, 350, 430, 650]) {
      const boxW = Math.min(w - 24, 390), boxLeft = (w - boxW) / 2, boxBottom = h * 0.55;
      const { unit, tree, room } = plan({ w, h, boxLeft, boxRight: boxLeft + boxW, boxBottom, dark: true });
      if (!room) continue;
      expect(tree - 19.5 * unit).toBeGreaterThanOrEqual(0);
      expect(tree + 19.5 * unit).toBeLessThanOrEqual(w);
      // At the height of the box, the tree is the narrow top: right of the box, or wholly below it.
      const rowsBeside = 67 - (h - boxBottom) / unit;
      if (rowsBeside > 0) expect(tree - Math.min(19, 3 + rowsBeside / 4) * unit).toBeGreaterThanOrEqual(boxLeft + boxW - 1);
    }
    expect(plan({ w: 494, h: 392, boxLeft: 77, boxRight: 417, boxBottom: 268, dark: true })).toMatchObject({ unit: 2, room: true });
  });

  it("lets every bulb rest at some moment, and never all at once", () => {
    const bulbs = [0, 1, 2, 3, 4, 5].map(phase => ({ x: 0, y: 0, size: 2, color: "#fff", phase }));
    for (const bulb of bulbs) expect(new Set([...Array(12)].map((_, n) => isLit(bulb, n / 1.6))).size).toBe(2);
    for (let n = 0; n < 12; n++) expect(bulbs.some(bulb => isLit(bulb, n / 1.6 + 0.01))).toBe(true);
  });
});
