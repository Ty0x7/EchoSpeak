import { describe, expect, it } from "vitest";
import { POSTS, findPost } from "./posts";

// Drafts live in content/research/drafts/ and must never reach the site: not listed, not at an address, not in the
// bundle. posts.ts only reads content/research/*.md, which does not descend into drafts/.
const drafts = import.meta.glob("../../../content/research/drafts/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

function slugOf(raw: string): string {
  return /^slug:\s*(.+)$/m.exec(raw)?.[1].trim() ?? "";
}

describe("research drafts", () => {
  it("are neither listed nor reachable", () => {
    for (const [path, raw] of Object.entries(drafts)) {
      const slug = slugOf(raw);
      expect(slug, path).not.toBe("");
      expect(POSTS.map((p) => p.slug), path).not.toContain(slug);
      expect(findPost(slug), path).toBeUndefined();
    }
  });

  it("say they are drafts", () => {
    for (const [path, raw] of Object.entries(drafts)) {
      expect(/^draft:\s*true$/m.test(raw), path).toBe(true);
    }
  });
});
