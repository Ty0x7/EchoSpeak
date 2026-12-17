import { describe, expect, it } from "vitest";
import { DRAFT_PAGES } from "./launch/drafts";

// An unreleased launch page (today: 12.0.0) must not reach the published site: not linked, no address, not in the
// build. launch/drafts.ts builds ./drafts/ only when the site is built with VITE_SITE_DRAFTS=1. These tests read the
// site's own source, as deployTrigger.test.ts reads the workflow.
const sources = import.meta.glob(["./**/*.{ts,tsx}", "!./**/*.test.{ts,tsx}"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const content = import.meta.glob("../../content/**/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const publicFiles = import.meta.glob("../../public/*.{txt,xml}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const siteHtml = import.meta.glob("../../site/*.html", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const workflow = import.meta.glob("../../../../.github/workflows/website.yml", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

const isDraft = (path: string) => path.startsWith("./launch/drafts/");
const published = Object.entries(sources).filter(([path]) => !isDraft(path));

describe("unreleased launch pages", () => {
  it("are not routed in an ordinary build", () => {
    expect(import.meta.env.VITE_SITE_DRAFTS).toBeUndefined();
    expect(DRAFT_PAGES).toEqual([]);
  });

  it("are reached only through launch/drafts.ts, and only by a build-time switch", () => {
    expect(Object.keys(sources).some(isDraft), "there is a draft to guard").toBe(true);
    for (const [path, text] of published) {
      if (path === "./launch/drafts.ts") continue;
      expect(/drafts\//.test(text), `${path} names the drafts folder`).toBe(false);
    }
    const gate = sources["./launch/drafts.ts"];
    expect(gate).toMatch(/import\.meta\.env\.VITE_SITE_DRAFTS === "1"\s*\?/);
    // Loaded on demand inside the switch, never imported at the top of the file.
    expect(gate).not.toMatch(/^import .*drafts\//m);
    expect(gate).toMatch(/lazy\(\(\) => import\("\.\/drafts\/Launch12"\)\)/);
  });

  it("are not linked from the menu, the front page, any content, the robots file or a sitemap", () => {
    for (const [path, text] of [...published.filter(([p]) => p !== "./launch/drafts.ts"), ...Object.entries(content), ...Object.entries(publicFiles), ...Object.entries(siteHtml)]) {
      expect(/releases\/12/.test(text), `${path} links to the 12.0.0 page`).toBe(false);
    }
  });

  it("are never switched on by the Website workflow", () => {
    const text = Object.values(workflow)[0];
    expect(text, "website.yml was read").toContain("npm run build:site");
    expect(text).not.toContain("VITE_SITE_DRAFTS");
  });

  it("say they are drafts and ask not to be indexed", () => {
    const page = sources["./launch/drafts/Launch12.tsx"];
    expect(page).toContain('<b>Draft</b>');
    expect(page).toContain("12.0.0 is not released");
    expect(page).toContain('robots.content = "noindex, nofollow"');
  });
});
