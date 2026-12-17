import { describe, expect, it } from "vitest";
import { findPost } from "./research/posts";
import { UPDATES, latestUpdate } from "./updates/updates";
import { LAUNCH_12_TEXT } from "./launch/drafts/launch12";

// The publishing rule (docs/publishing.md, section 3): every number on a page links to a committed file that
// contains it. This reads the text of the front-page updates and of the 12.0.0 launch draft and checks, for each:
//   - no number stands outside a link (the name of the release the page is about, "12.0.0", is the one exception);
//   - a link to a repository path points at a file that exists and holds every number in the link's text;
//   - a link to a pull request or issue is labelled with that request's own number;
//   - a link to a research article on the site points at an article that holds the numbers.

// This project's tsconfig has no Node types, so the module is named at run time (as in deployTrigger.test.ts).
const nodeFs = "node:fs";
const { readFileSync, existsSync } = (await import(/* @vite-ignore */ nodeFs)) as {
  readFileSync(path: URL, encoding: "utf8"): string;
  existsSync(path: URL): boolean;
};
const REPO = new URL("../../../../", import.meta.url);
const repoFile = (path: string) => new URL(path.split("#")[0], REPO);

const LINK = /\[([^\]]+)\]\(([^)\s]+)\)/g;
const TRACKER = /^https:\/\/github\.com\/Ty0x7\/EchoSpeak\/(?:pull|issues)\/(\d+)$/;

/** Words that carry a digit, without the punctuation around them: "1,350", "9.42", "18/18", "Qwen4-35B-A3B". */
function numbers(text: string): string[] {
  return text.split(/\s+/).map((w) => w.replace(/^[^\p{L}\p{N}#]+|[^\p{L}\p{N}%]+$/gu, "")).filter((w) => /\d/.test(w));
}

function problems(text: string, where: string): string[] {
  const out: string[] = [];
  const bare = numbers(text.replace(LINK, " ")).filter((n) => n !== "12.0.0");
  if (bare.length) out.push(`${where}: number outside a link: ${bare.join(", ")}`);
  for (const [, label, target] of text.matchAll(LINK)) {
    const tracker = TRACKER.exec(target);
    if (tracker) {
      if (label !== `#${tracker[1]}`) out.push(`${where}: "${label}" links to request ${tracker[1]}`);
      continue;
    }
    let source: string;
    if (target.startsWith("#/research/")) {
      const post = findPost(target.slice("#/research/".length));
      if (!post) { out.push(`${where}: no research article at ${target}`); continue; }
      source = `${post.title}\n${post.summary}\n${post.body}`;
    } else if (/^(#\/|https?:)/.test(target)) {
      if (numbers(label).length) out.push(`${where}: "${label}" links to ${target}, which is not a file in the repository`);
      continue;
    } else {
      if (!existsSync(repoFile(target))) { out.push(`${where}: ${target} does not exist`); continue; }
      source = readFileSync(repoFile(target), "utf8");
    }
    for (const n of numbers(label)) if (!source.includes(n)) out.push(`${where}: "${n}" is not in ${target}`);
  }
  return out;
}

describe("the evidence check itself", () => {
  it("accepts a number that its linked file holds", () => {
    expect(problems("[61 new tests](docs/releases/v11.18.14.md) pass ([#423](https://github.com/Ty0x7/EchoSpeak/pull/423)).", "t")).toEqual([]);
  });
  it("refuses a number with no link", () => {
    expect(problems("61 new tests pass.", "t")).toEqual(["t: number outside a link: 61"]);
  });
  it("refuses a number its linked file does not hold", () => {
    expect(problems("[9,999 new tests](docs/releases/v11.18.14.md)", "t")).toEqual(['t: "9,999" is not in docs/releases/v11.18.14.md']);
  });
  it("refuses a link to a file that is not in the repository", () => {
    expect(problems("[61 tests](docs/releases/v0.0.0.md)", "t")).toEqual(["t: docs/releases/v0.0.0.md does not exist"]);
  });
  it("refuses a request link labelled with another number", () => {
    expect(problems("[#424](https://github.com/Ty0x7/EchoSpeak/pull/423)", "t")).toEqual(['t: "#424" links to request 423']);
  });
  it("refuses a number that links outside the repository", () => {
    expect(problems("[61 tests](https://example.com/)", "t")).toHaveLength(1);
  });
});

describe("front-page updates", () => {
  it("has a latest update, a harness update and a model update", () => {
    expect(latestUpdate()).toBeDefined();
    expect(latestUpdate("harness")).toBeDefined();
    expect(latestUpdate("model")).toBeDefined();
  });

  it.each(UPDATES.map((u) => [u.name, u] as const))("%s: every number links to a file that holds it", (_name, u) => {
    expect(problems(`${u.summary}\n${u.status}\n${u.body}`, u.name)).toEqual([]);
  });

  // The name, the title and the date are shown inside the link to the update's full page.
  it.each(UPDATES.map((u) => [u.name, u] as const))("%s: its full page exists and holds its name, title numbers and date", (_name, u) => {
    expect(u.page.startsWith("#/"), "a full page in the repository").toBe(false);
    expect(existsSync(repoFile(u.page)), u.page).toBe(true);
    const page = readFileSync(repoFile(u.page), "utf8");
    for (const n of numbers(`${u.name} ${u.title}`)) expect(page, `${n} in ${u.page}`).toContain(n);
    const [year, month, day] = u.date.split("-").map(Number);
    const monthName = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][month - 1];
    expect(page, `${day} ${monthName} ${year} in ${u.page}`).toMatch(new RegExp(`\\b${day} ${monthName}[a-z]* ${year}\\b`));
  });

  it("a harness update carries the changelog's own title for that version", () => {
    const changes = readFileSync(repoFile("CHANGES.md"), "utf8");
    for (const u of UPDATES.filter((x) => x.kind === "harness")) {
      const version = /(\d+\.\d+\.\d+)$/.exec(u.name)?.[1];
      expect(version, u.name).toBeTruthy();
      expect(changes, u.name).toContain(`## v${version} — ${u.title}\n`);
    }
  });
});

describe("12.0.0 launch draft", () => {
  it("has text to check", () => {
    expect(LAUNCH_12_TEXT.length).toBeGreaterThan(10);
  });

  it("every number links to a file that holds it", () => {
    expect(LAUNCH_12_TEXT.flatMap((text) => problems(text, text.slice(0, 48)))).toEqual([]);
  });
});
