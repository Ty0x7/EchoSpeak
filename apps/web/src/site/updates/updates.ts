/**
 * Updates: Markdown files in apps/web/content/updates with a small front-matter header, one file per update. Each has
 * its own page at /updates/<slug>. The newest of all leads the front page's news and the Updates page.
 *
 * Publishing rule (docs/publishing.md): every number links to a committed file that contains it. A link names the
 * file by its repository path and quotes the words that hold the number:
 * `[47 sandbox tests](docs/releases/v11.18.14.md "47 sandbox tests pass")`.
 * The page opens the file on GitHub and shows the quote when the link is pointed at; evidence.test.ts checks that the
 * file still says those words and that they hold the number.
 */
import { POSTS, parseFrontMatter, REPO_BLOB } from "../research/posts";

export type UpdateKind = "harness" | "model" | "launch";

export interface Update {
  kind: UpdateKind;
  /** Its address: /updates/<slug>. */
  slug: string;
  /** What was updated, with its version if it has one: "EchoSpeak 11.18.14", "Qwen4-35B-A3B". */
  name: string;
  title: string;
  /** A few words for headings, cut word for word from the title. Optional. */
  headline: string;
  /** ISO date, 2026-12-16. */
  date: string;
  /** What the date is, when it is not the release date: "Measured". */
  dated: string;
  /** The full record behind it: a repository path (a release note or a model page). */
  page: string;
  /** The animated picture on its card and page (scenes/Scenes.tsx). */
  art: string;
  /** One or two sentences, inline Markdown. */
  summary: string;
  /** Where it stands, inline Markdown: what was checked and what was not. */
  status: string;
  /** The details, Markdown: `## ` sections, and `::scene name` on a line of its own for a picture. */
  body: string;
}

export const KIND_LABEL: Record<UpdateKind, string> = {
  harness: "Harness",
  model: "Model",
  launch: "Release",
};

const files = import.meta.glob("../../../content/updates/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

function parse(raw: string): Update {
  const { head, body } = parseFrontMatter(raw);
  return {
    kind: (head.kind as UpdateKind) || "harness",
    slug: head.slug || "",
    name: head.name || "",
    title: head.title || "",
    headline: head.headline || "",
    date: head.date || "",
    dated: head.dated || "",
    page: head.page || "",
    art: head.art || "",
    summary: head.summary || "",
    status: head.status || "",
    body: body.trim(),
  };
}

/** Newest first. */
export const UPDATES: Update[] = Object.values(files)
  .map(parse)
  .filter((u) => u.slug && u.name && u.title && u.date && u.page)
  .sort((a, b) => b.date.localeCompare(a.date));

export function latestUpdate(kind?: UpdateKind): Update | undefined {
  return kind ? UPDATES.find((u) => u.kind === kind) : UPDATES[0];
}

/** A link target as written in content: a site route, a full address, or a path in the repository. */
export function evidenceHref(target: string): string {
  return /^(#\/|https?:)/.test(target) ? target : REPO_BLOB + target;
}

export function formatUpdateDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

export function findUpdate(slug: string | undefined): Update | undefined {
  return UPDATES.find((u) => u.slug === slug);
}

/** One line of the news: an update or a research article. Each kind keeps its own page (docs/publishing.md, section 2). */
export interface NewsItem {
  kind: UpdateKind | "research";
  label: string;
  /** Site route. */
  to: string;
  title: string;
  summary: string;
  date: string;
  dated: string;
  art: string;
}

const news = (u: Update): NewsItem => ({
  kind: u.kind, label: u.kind === "model" ? KIND_LABEL.model : u.name, to: `/updates/${u.slug}`,
  title: u.headline || u.title, summary: u.summary, date: u.date, dated: u.dated, art: u.art,
});

/** Updates and research findings together, newest first. A method page is not news. */
export const NEWS: NewsItem[] = [
  ...UPDATES.map(news),
  ...POSTS.filter((p) => p.status !== "method").map((p): NewsItem => ({
    kind: "research", label: "Research", to: `/research/${p.slug}`, title: p.title, summary: p.summary, date: p.date, dated: "", art: p.slug,
  })),
].sort((a, b) => b.date.localeCompare(a.date));

/** The front page's three: the newest item, then the newest of each other kind. */
export function headlines(): NewsItem[] {
  const [first] = NEWS;
  if (!first) return [];
  const others = (["harness", "model", "research"] as const).filter((kind) => kind !== first.kind);
  return [first, ...others.map((kind) => NEWS.find((n) => n.kind === kind)).filter((n): n is NewsItem => Boolean(n))];
}
