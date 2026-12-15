import { describe, expect, it } from "vitest";

// Two small spacing rules, pinned as declared (this runner has no layout engine; the measured before and after are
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

describe("composer: the project folder row at the bottom of the card", () => {
  // The rule that wins for the row inside the card. It was written when the row sat at the top of the card
  // ("4px 8px 0"); the row is the card's last line now, so with no bottom padding its text touched the card's edge.
  const padding = () => sides(declared(css("../dashboard/chatPolish.css"), ".echo-root.echo-root .composer-card .session-folder-strip", "padding")!);

  it("keeps its text clear of the card's bottom edge", () => {
    const [top, , bottom] = padding();
    expect(bottom).toBeGreaterThanOrEqual(8);
    expect(bottom).toBeGreaterThanOrEqual(top);  // the last row of a rounded card: at least as much room below as above
  });

  it("starts in line with the text box above it, the same on both sides", () => {
    const [, right, , left] = padding();
    expect(left).toBe(right);
    expect(left).toBe(16);  // the text box's own side padding (theme/workspace.css: "padding:10px 16px")
  });
});

describe("sidebar: the conversation list", () => {
  it("is inset the same on both sides, so its rows end where the box above them ends", () => {
    const [, right, , left] = sides(declared(css("../lean/lean.css"), ".es-sec-list", "padding")!);
    expect(right).toBe(left);
  });
});
