import { describe, expect, it } from "vitest";
import { RESEARCH_TEASER_TEXT } from "./Home";
import { findPost } from "./research/posts";
import { ALSO_LEARNED } from "./research/Research";
import { RELEASES } from "./updates/history";
import { NEWS, UPDATES, headlines, latestUpdate } from "./updates/updates";
import { ECHOBENCH_TEXT, MODELS } from "./bench/echobench";
import { RESULTS, readLine, type ResultLine } from "./bench/results";
import { LAUNCH_12_TEXT } from "./launch/drafts/launch12";

// The publishing rule (docs/publishing.md, section 3): every number on a page links to a committed file that
// contains it. This reads the text of the updates, of the research teaser, of the Research page, of the EchoBench page and of the 12.0.0 launch draft
// and checks, for each:
//   - no number stands outside a link (the name of the release the page is about, "12.0.0", is the one exception);
//   - a link with a number names a file in the repository and quotes the words of that file that hold the number:
//     [47 sandbox tests](docs/releases/v11.18.14.md "47 sandbox tests pass")
//   - the file exists and still says the quoted words (bold marks, code marks and line breaks aside);
//   - every number of the link stands in the quote as a whole number, so "37" is not found inside "137" or "3.7";
//   - a link to a pull request or issue is labelled with that request's own number;
//   - a link to a research article on the site quotes the article in the same way.
// What it cannot check is whether the sentence on the page says the same thing as the quoted words. A person reads
// each claim against its quote; the quote is shown on the page when the link is pointed at.

// This project's tsconfig has no Node types, so the module is named at run time (as in deployTrigger.test.ts).
const nodeFs = "node:fs";
const { readFileSync, existsSync } = (await import(/* @vite-ignore */ nodeFs)) as {
  readFileSync(path: URL, encoding: "utf8"): string;
  existsSync(path: URL): boolean;
};
const REPO = new URL("../../../../", import.meta.url);
const repoFile = (path: string) => new URL(path.split("#")[0], REPO);

const LINK = /\[([^\]]+)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)/g;
const TRACKER = /^https:\/\/github\.com\/Ty0x7\/EchoSpeak\/(?:pull|issues)\/(\d+)$/;

/** Words that carry a digit, without the punctuation around them: "1,350", "9.42", "18/18", "Qwen4-35B-A3B". */
function numbers(text: string): string[] {
  return text.split(/\s+/).map((w) => w.replace(/^[^\p{L}\p{N}#]+|[^\p{L}\p{N}%]+$/gu, "")).filter((w) => /\d/.test(w));
}

/** Text as it reads: without Markdown's bold and code marks, and with every run of spaces or line breaks as one space. */
const plain = (text: string) => text.replace(/[*`]/g, "").replace(/\s+/g, " ").trim();

/** True when `text` holds `number` as a whole: not as part of a longer number or word. Letters compare without case. */
function holds(text: string, number: string): boolean {
  const escaped = number.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  const before = /^\d/.test(number) ? "(?<![\\d.,/])" : "(?<![\\p{L}\\p{N}])";
  const after = /\d$/.test(number) ? "(?![\\d/]|[.,]\\d)" : "(?![\\p{L}\\p{N}])";
  return new RegExp(before + escaped + after, "iu").test(text);
}

function problems(text: string, where: string): string[] {
  const out: string[] = [];
  const bare = numbers(text.replace(LINK, " ")).filter((n) => n !== "12.0.0");
  if (bare.length) out.push(`${where}: number outside a link: ${bare.join(", ")}`);
  for (const [, label, target, quote] of text.matchAll(LINK)) {
    const tracker = TRACKER.exec(target);
    if (tracker) {
      if (label !== `#${tracker[1]}`) out.push(`${where}: "${label}" links to request ${tracker[1]}`);
      continue;
    }
    const wanted = numbers(label);
    let source: string;
    if (target.startsWith("#/research/")) {
      const post = findPost(target.slice("#/research/".length));
      if (!post) { out.push(`${where}: no research article at ${target}`); continue; }
      source = `${post.title}\n${post.summary}\n${post.body}`;
      // A research article's own title, linked to the article, needs no quote: the numbers must be in the article.
      if (quote === undefined) {
        for (const n of wanted) if (!holds(plain(source), n)) out.push(`${where}: "${n}" is not in the article at ${target}`);
        continue;
      }
    } else if (/^(#\/|https?:)/.test(target)) {
      if (wanted.length) out.push(`${where}: "${label}" links to ${target}, which is not a file in the repository`);
      continue;
    } else {
      if (!existsSync(repoFile(target))) { out.push(`${where}: ${target} does not exist`); continue; }
      source = readFileSync(repoFile(target), "utf8");
    }
    if (quote === undefined) {
      if (wanted.length) out.push(`${where}: "${label}" links to ${target} without quoting the words that hold its number`);
      continue;
    }
    if (!/\p{L}{3,}/u.test(quote)) out.push(`${where}: the quote "${quote}" for "${label}" has no words around the number`);
    if (!plain(source).includes(plain(quote))) out.push(`${where}: ${target} does not say "${quote}"`);
    for (const n of wanted) if (!holds(plain(quote), n)) out.push(`${where}: "${n}" is not in the quote "${quote}"`);
  }
  return out;
}

const NOTE = "docs/releases/v11.18.14.md";
const PULL = "https://github.com/Ty0x7/EchoSpeak/pull";

describe("the evidence check itself", () => {
  it("accepts a number whose quoted words are in the linked file", () => {
    expect(problems(`[47 sandbox tests](${NOTE} "47 sandbox tests pass") ([#423](${PULL}/423)).`, "t")).toEqual([]);
  });
  it("refuses a number with no link", () => {
    expect(problems("61 new tests pass.", "t")).toEqual(["t: number outside a link: 61"]);
  });
  it("refuses a number that is linked without a quote", () => {
    expect(problems(`[61 new tests](${NOTE})`, "t")).toEqual([`t: "61 new tests" links to ${NOTE} without quoting the words that hold its number`]);
  });
  it("refuses a quote the file does not say", () => {
    expect(problems(`[61 new tests](${NOTE} "61 new tests failed")`, "t")).toEqual([`t: ${NOTE} does not say "61 new tests failed"`]);
  });
  it("refuses a number that is elsewhere in the file but not in the quoted words", () => {
    // 61 is in the note, but not in this sentence of it.
    expect(problems(`[61 sandbox tests](${NOTE} "47 sandbox tests pass")`, "t")).toEqual(['t: "61" is not in the quote "47 sandbox tests pass"']);
  });
  it("refuses a number that is only part of a longer number in the quote", () => {
    // The note says "5,862 passed": neither 862 nor 5 is a number in it.
    expect(problems(`[862 passed](${NOTE} "backend: 5,862 passed, 54 skipped")`, "t")).toEqual(['t: "862" is not in the quote "backend: 5,862 passed, 54 skipped"']);
    expect(problems(`[5 passed](${NOTE} "backend: 5,862 passed, 54 skipped")`, "t")).toEqual(['t: "5" is not in the quote "backend: 5,862 passed, 54 skipped"']);
    expect(problems(`[5,862 passed](${NOTE} "backend: 5,862 passed, 54 skipped")`, "t")).toEqual([]);
  });
  it("refuses a quote that is only the number", () => {
    expect(problems(`[61 new tests](${NOTE} "61")`, "t")).toEqual(['t: the quote "61" for "61 new tests" has no words around the number']);
  });
  it("reads a quote across bold marks and line breaks", () => {
    expect(problems('[16% less time, 19/21 passes](docs/local-models/qwen4.md "16% less total time, half the tokens, 19/21 passes as with High")', "t")).toEqual([]);
    expect(problems('[1,350 tokens a second](docs/local-models/qwen4.md "~1,350 tok/s prompt reading and ~37 tok/s generation once warm")', "t")).toEqual([]);
  });
  it("refuses a link to a file that is not in the repository", () => {
    expect(problems('[61 tests](docs/releases/v0.0.0.md "61 tests")', "t")).toEqual(["t: docs/releases/v0.0.0.md does not exist"]);
  });
  it("refuses a request link labelled with another number", () => {
    expect(problems(`[#424](${PULL}/423)`, "t")).toEqual(['t: "#424" links to request 423']);
  });
  it("refuses a number that links outside the repository", () => {
    expect(problems("[61 tests](https://example.com/)", "t")).toHaveLength(1);
  });
});

describe("updates", () => {
  it("has a latest update, a harness update and a model update", () => {
    expect(latestUpdate()).toBeDefined();
    expect(latestUpdate("harness")).toBeDefined();
    expect(latestUpdate("model")).toBeDefined();
  });

  it.each(UPDATES.map((u) => [u.name, u] as const))("%s: every number links to a file that says it", (_name, u) => {
    expect(problems(`${u.summary}\n${u.status}\n${u.body}`, u.name)).toEqual([]);
  });

  // The name, the title and the date are shown inside the link to the update's full page, so they must be in that
  // page's heading lines (its first five lines), not just somewhere in it.
  it.each(UPDATES.map((u) => [u.name, u] as const))("%s: its full page is headed by its name, its title's numbers and its date", (_name, u) => {
    expect(u.page.startsWith("#/"), "a full page in the repository").toBe(false);
    expect(existsSync(repoFile(u.page)), u.page).toBe(true);
    const heading = plain(readFileSync(repoFile(u.page), "utf8").split("\n").slice(0, 5).join("\n"));
    for (const n of numbers(`${u.name} ${u.title}`)) expect(holds(heading, n), `${n} in the heading lines of ${u.page}`).toBe(true);
    const [year, month, day] = u.date.split("-").map(Number);
    const monthName = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][month - 1];
    expect(heading, `${day} ${monthName} ${year} in the heading lines of ${u.page}`).toMatch(new RegExp(`(?<!\\d)${day} ${monthName}[a-z]* ${year}\\b`));
  });

  // The front page's heading may be shorter than the title, but it is cut from it, not written afresh.
  it("an update's short heading is its title's own words", () => {
    expect(UPDATES[0].headline, "the latest update has a short heading").toBeTruthy();
    for (const u of UPDATES) {
      if (!u.headline) continue;
      expect(u.title, u.name).toContain(u.headline);
      expect(u.headline.split(/\s+/).length, `${u.name}: a few words`).toBeLessThanOrEqual(8);
    }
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

describe("the news", () => {
  it("gives every update an address of its own", () => {
    expect(new Set(UPDATES.map((u) => u.slug)).size).toBe(UPDATES.length);
  });

  it("lists updates and findings newest first, and never the method page", () => {
    expect(NEWS.map((n) => n.date)).toEqual(NEWS.map((n) => n.date).sort().reverse());
    expect(NEWS.map((n) => n.to)).not.toContain("/research/research-methodology");
  });

  it("leads the front page with the newest item, then one of each other kind", () => {
    const shown = headlines();
    expect(shown[0]).toBe(NEWS[0]);
    expect(new Set(shown.map((n) => n.kind)).size).toBe(shown.length);
  });
});

describe("the release log", () => {
  const changes = readFileSync(repoFile("CHANGES.md"), "utf8");

  // It may lag behind the changelog: a version bump must not have to touch the website, which would publish it.
  it("skips no release between 11.18.0 and the newest it lists", () => {
    const logged = [...changes.matchAll(/^## v(11\.18\.\d+) — /gm)].map((m) => m[1]);
    expect(RELEASES.map((r) => r.version)).toEqual(logged.slice(logged.indexOf(RELEASES[0].version)));
  });

  it.each(RELEASES.map((r) => [r.version, r] as const))("%s: the changelog's title, and the date in its note", (_version, r) => {
    expect(changes).toContain(`## v${r.version} — ${r.title}\n`);
    const [year, month, day] = r.date.split("-").map(Number);
    expect([year, month]).toEqual([2026, 12]);
    const heading = readFileSync(repoFile(`docs/releases/v${r.version}.md`), "utf8").split("\n").slice(0, 5).join("\n");
    expect(heading).toMatch(new RegExp(`(?<!\\d)${day} December ${year}`));
  });
});

describe("the Research page", () => {
  it("every number in its short findings links to the article that says it", () => {
    expect(ALSO_LEARNED.flatMap(({ title, text }) => problems(`${title}\n${text}`, title))).toEqual([]);
  });
});

describe("front-page research teaser", () => {
  it("every number links to a report that says it", () => {
    expect(RESEARCH_TEASER_TEXT.length).toBeGreaterThan(5);
    expect(RESEARCH_TEASER_TEXT.flatMap((text) => problems(text, text.slice(0, 48)))).toEqual([]);
  });
});

describe("12.0.0 launch draft", () => {
  it("has text to check", () => {
    expect(LAUNCH_12_TEXT.length).toBeGreaterThan(10);
  });

  it("every number links to a file that says it", () => {
    expect(LAUNCH_12_TEXT.flatMap((text) => problems(text, text.slice(0, 48)))).toEqual([]);
  });
});

describe("the EchoBench page", () => {
  it("every number links to a file that says it", () => {
    expect(ECHOBENCH_TEXT.length).toBeGreaterThan(40);
    expect(ECHOBENCH_TEXT.flatMap((text) => problems(text, text.slice(0, 48)))).toEqual([]);
  });

  /** What is wrong with a result, given the text of its report ("" when there is no such file). */
  const wrong = ({ model, line }: ResultLine, report: string): string[] => {
    const out: string[] = [];
    if (!MODELS.some((m) => m.id === model)) out.push(`no model ${model}`);
    if (!report.split("\n").includes(line)) out.push("the report does not hold the line");
    const { runs, levels } = readLine(line);
    for (const cell of levels) {
      if (!cell) continue;
      if (cell.perRun.reduce((a, b) => a + b, 0) !== cell.passed) out.push(`runs do not add up to ${cell.passed}`);
      if (cell.passed > cell.tries) out.push(`${cell.passed} passed of ${cell.tries}`);
      if (cell.perRun.length > runs) out.push(`more counts than ${runs} runs`);
    }
    return out;
  };

  it("every result is a line of a committed report, for a model once, and adds up", () => {
    expect(new Set(RESULTS.map((r) => r.model)).size).toBe(RESULTS.length);
    for (const r of RESULTS) {
      expect(r.report).toMatch(/^docs\/research\/[\w.-]+\.md$/);
      expect(existsSync(repoFile(r.report)), r.report).toBe(true);
      expect(wrong(r, readFileSync(repoFile(r.report), "utf8")), r.model).toEqual([]);
    }
  });

  // Invented lines, only to test the check itself. They are nobody's results.
  it("refuses a result that is not in its report, does not add up, or is not the scorer's line", () => {
    const line = "| made-up | 2 (provisional) | 3 of 4 (per run 1, 2 of 2) | – | – | – |";
    expect(wrong({ model: "qwen4", report: "", line }, `# Report\n${line}\n`)).toEqual([]);
    expect(wrong({ model: "qwen4", report: "", line }, "# Report\n")).toEqual(["the report does not hold the line"]);
    const bad = line.replace("3 of 4", "4 of 4");
    expect(wrong({ model: "qwen4", report: "", line: bad }, bad)).toEqual(["runs do not add up to 4"]);
    expect(() => readLine("| made-up | 2 | 75% | – | – | – |")).toThrow("not a cell");
    expect(() => readLine("| made-up | 2 | – |")).toThrow("not a line");
  });
});
