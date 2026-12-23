import { describe, expect, it } from "vitest";

// A small spacing rule, pinned as declared (this runner has no layout engine; the measured before and after are
// in the pull request). The stylesheets are read from disk as text: the runner stubs CSS imports, and this
// project's tsconfig has no Node types, so the module is named at run time.
const nodeFs = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(path: URL, encoding: "utf8"): string };
const css = (file: string) => readFileSync(new URL(file, import.meta.url), "utf8");

/** [top, right, bottom, left] of a CSS padding shorthand, in px. */
function sides(padding: string): number[] {
  const v = padding.trim().split(/\s+/).map((x) => Number.parseFloat(x));
  return [v[0], v[1] ?? v[0], v[2] ?? v[0], v[3] ?? v[1] ?? v[0]];
}
const declared = (source: string, selector: string, property: string) => {
  const body = source.match(new RegExp(`(?:^|[},\\n])\\s*${selector.replace(/[.\\[\]#]/g, "\\$&")}\\s*\\{([^}]*)\\}`))?.[1] || "";
  return body.match(new RegExp(`(?:^|[;\\s])${property}\\s*:\\s*([^;]+)`))?.[1]?.trim();
};

describe("sidebar: the conversation list", () => {
  it("is inset the same on both sides, so its rows end where the box above them ends", () => {
    const [, right, , left] = sides(declared(css("../lean/lean.css"), ".es-sec-list", "padding")!);
    expect(right).toBe(left);
  });
});
