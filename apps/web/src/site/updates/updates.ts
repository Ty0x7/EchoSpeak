/**
 * Updates shown on the front page: Markdown files in apps/web/content/updates with a small front-matter header.
 * One file per update. The newest file of all is the "latest update" near the top; the newest of each kind
 * (harness, model) is shown further down.
 *
 * Publishing rule (docs/publishing.md): every number links to a committed file that contains it. A repository path
 * in a link (`[61 new tests](docs/releases/v11.18.14.md)`) becomes a link to that file on GitHub, and
 * updates.test.ts checks that the file exists and holds the number.
 */
import { parseFrontMatter, REPO_BLOB } from "../research/posts";

export type UpdateKind = "harness" | "model" | "launch";

export interface Update {
  kind: UpdateKind;
  /** What was updated, with its version if it has one: "EchoSpeak 11.18.14", "Qwen4-35B-A3B". */
  name: string;
  title: string;
  /** ISO date, 2026-12-16. */
  date: string;
  /** Its full page: a repository path (a release note or a model page), or a site route starting with "#/". */
  page: string;
  /** One or two sentences, inline Markdown. */
  summary: string;
  /** Where it stands, inline Markdown: what was checked and what was not. */
  status: string;
  /** The details, Markdown. */
  body: string;
}

export const KIND_LABEL: Record<UpdateKind, string> = {
  harness: "Harness update",
  model: "Model update",
  launch: "Release",
};

const files = import.meta.glob("../../../content/updates/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

function parse(raw: string): Update {
  const { head, body } = parseFrontMatter(raw);
  return {
    kind: (head.kind as UpdateKind) || "harness",
    name: head.name || "",
    title: head.title || "",
    date: head.date || "",
    page: head.page || "",
    summary: head.summary || "",
    status: head.status || "",
    body: body.trim(),
  };
}

/** Newest first. */
export const UPDATES: Update[] = Object.values(files)
  .map(parse)
  .filter((u) => u.name && u.title && u.date && u.page)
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
