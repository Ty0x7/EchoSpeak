import { describe, expect, it } from "vitest";

// This project's tsconfig has no Node types, so the module is named at run time (as in polishInsets.test.ts).
const nodeFs = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(path: URL, encoding: "utf8"): string };

// The Website workflow publishes the public site. The owner's rule (15 Dec 2026): only website files trigger it, never
// app screens or a release's version bump. This reads the real workflow's push `paths` and applies GitHub's matching
// (in order, `!` excludes, the last matching pattern wins; `**` crosses folders (including none), `*` does not).
const workflow = readFileSync(new URL("../../../../.github/workflows/website.yml", import.meta.url), "utf8");

function pushPaths(text: string): string[] {
  const lines = text.split("\n");
  const start = lines.findIndex((l) => /^\s{4}paths:\s*$/.test(l));
  expect(start, "website.yml has push paths").toBeGreaterThan(-1);
  const out: string[] = [];
  for (const line of lines.slice(start + 1)) {
    const m = line.match(/^\s{6}-\s+"([^"]+)"/);
    if (m) out.push(m[1]);
    else if (/^\s*#/.test(line)) continue;
    else break;
  }
  return out;
}

function toRegExp(glob: string): RegExp {
  let re = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*" && glob[i + 1] === "*" && glob[i + 2] === "/") {
      re += "(?:.*/)?"; // "**/" also matches no folder at all
      i += 2;
    } else if (c === "*" && glob[i + 1] === "*") {
      re += ".*";
      i++;
    } else if (c === "*") re += "[^/]*";
    else re += c.replace(/[.+?^${}()|[\]\\]/g, "\\$&");
  }
  return new RegExp(`^${re}$`);
}

function triggers(file: string, patterns: string[]): boolean {
  let hit = false;
  for (const p of patterns) {
    const neg = p.startsWith("!");
    if (toRegExp(neg ? p.slice(1) : p).test(file)) hit = !neg;
  }
  return hit;
}

const paths = pushPaths(workflow);

describe("Website deploy trigger", () => {
  it.each([
    "apps/web/src/site/Home.tsx",
    "apps/web/src/site/research/posts.ts",
    "apps/web/content/research/2026-12-15-post.md",
    "apps/web/site/index.html",
    "apps/web/vite.site.config.ts",
    ".github/workflows/website.yml",
  ])("a website file deploys: %s", (file) => {
    expect(triggers(file, paths)).toBe(true);
  });

  it.each([
    "apps/web/src/components/ProjectSidebar.tsx",
    "apps/web/src/dashboard/chatPolish.css",
    "apps/web/src/lean/lean.css",
    "apps/web/src/App.tsx",
    "apps/web/package.json",
    "apps/web/package-lock.json",
    "apps/web/vite.config.ts",
    "apps/web/src/site/deployTrigger.test.ts",
    "apps/web/src/site/research/posts.test.ts",
  ])("an app screen, a test or version bump does not deploy: %s", (file) => {
    expect(triggers(file, paths)).toBe(false);
  });
});
