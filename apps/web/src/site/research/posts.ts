/** Research posts: Markdown files in apps/web/content/research with a small front-matter header. */

export type PostStatus = "verified" | "measured" | "negative" | "hypothesis" | "method" | "philosophy";

export interface Post {
  slug: string;
  title: string;
  date: string;
  summary: string;
  status: PostStatus;
  tags: string[];
  evidence: string[];
  /** False for a page kept at its address but left out of the research list (front matter `listed: false`). */
  listed: boolean;
  body: string;
}

export const STATUS_LABEL: Record<PostStatus, string> = {
  verified: "Verified finding",
  measured: "Measured on one machine",
  negative: "Negative result",
  hypothesis: "Hypothesis",
  method: "Method",
  philosophy: "Project note",
};

const files = import.meta.glob("../../../content/research/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

function parseList(value: string): string[] {
  const inner = value.trim().replace(/^\[/, "").replace(/\]$/, "");
  return inner ? inner.split(",").map((s) => s.trim()).filter(Boolean) : [];
}

/** The small `key: value` header between `---` lines at the top of a content file, and the text after it. */
export function parseFrontMatter(raw: string): { head: Record<string, string>; body: string } {
  const match = /^---\n([\s\S]*?)\n---\n?([\s\S]*)$/.exec(raw);
  const head: Record<string, string> = {};
  if (match) {
    for (const line of match[1].split("\n")) {
      const at = line.indexOf(":");
      if (at > 0) head[line.slice(0, at).trim()] = line.slice(at + 1).trim().replace(/^"(.*)"$/, "$1").replace(/\\"/g, '"');
    }
  }
  return { head, body: match ? match[2] : raw };
}

function parse(raw: string): Post {
  const { head, body } = parseFrontMatter(raw);
  return {
    slug: head.slug || "",
    title: head.title || "",
    date: head.date || "",
    summary: head.summary || "",
    status: (head.status as PostStatus) || "method",
    tags: parseList(head.tags || ""),
    evidence: parseList(head.evidence || ""),
    listed: head.listed !== "false",
    body,
  };
}

/** Reading order for a newcomer. */
const ORDER = ["same-model-better-harness", "bonsai-27b-on-8gb", "evidence-based-execution", "facts-that-look-alike", "one-harness-five-models", "research-methodology"];

const ALL: Post[] = Object.values(files)
  .map(parse)
  .filter((p) => p.slug)
  .sort((a, b) => (ORDER.indexOf(a.slug) + 1 || 99) - (ORDER.indexOf(b.slug) + 1 || 99) || b.date.localeCompare(a.date));

/** The research list. A page marked `listed: false` keeps its address (see findPost) but is not research. */
export const POSTS: Post[] = ALL.filter((p) => p.listed);

export function findPost(slug: string | undefined): Post | undefined {
  return ALL.find((p) => p.slug === slug);
}

export const REPO_BLOB = "https://github.com/Ty0x7/EchoSpeak/blob/main/";
