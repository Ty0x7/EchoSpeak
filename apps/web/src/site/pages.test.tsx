import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { EchoBench, Results } from "./bench/EchoBench";
import { RESULTS } from "./bench/results";
import { Docs } from "./Docs";
import { Home } from "./Home";
import Launch12 from "./launch/drafts/Launch12";
import { ResearchIndex } from "./research/Research";
import { REPO_BLOB } from "./research/posts";
import { UpdatePage, UpdatesIndex } from "./updates/Updates";
import { NEWS, UPDATES, headlines, latestUpdate } from "./updates/updates";

// The pages as they are drawn (to HTML, without a browser).
const render = (page: React.ReactElement) => renderToStaticMarkup(<MemoryRouter>{page}</MemoryRouter>);
const position = (html: string, mark: string) => {
  const at = html.indexOf(mark);
  expect(at, `${mark} is on the page`).toBeGreaterThan(-1);
  return at;
};
/** One section's HTML, from the element carrying `mark` to the end of its <section>. */
const section = (html: string, mark: string) => {
  const from = html.lastIndexOf("<section", position(html, mark));
  return html.slice(from, html.indexOf("</section>", from));
};
/** The page without its animated pictures, which are hidden from screen readers and nest deeper than a pattern can match. */
const withoutScenes = (html: string): string => {
  const from = html.indexOf('<div class="sc ');
  if (from < 0) return html;
  let depth = 0;
  for (const tag of html.slice(from).matchAll(/<(\/?)div\b/g)) {
    depth += tag[1] ? -1 : 1;
    if (!depth) return html.slice(0, from) + withoutScenes(html.slice(from + tag.index + "</div>".length));
  }
  throw new Error("a picture is not closed");
};
/** The words of a piece of HTML that are not inside a link, a date or a decoration. */
const outsideLinks = (html: string) => withoutScenes(html)
  .replace(/<(a|time)\b[^>]*>[\s\S]*?<\/\1>/g, " ")
  .replace(/<([a-z]+)\b[^>]*aria-hidden="true"[^>]*>[\s\S]*?<\/\1>/g, " ")
  .replace(/<[^>]+>/g, " ")
  .replace(/&#?\w+;/g, "'");

describe("front page", () => {
  const html = render(<Home />);

  it("leads its news with the latest update, linked to its page", () => {
    const news = section(html, 'id="news-title"');
    const update = latestUpdate()!;
    expect(news).toContain(update.name);
    expect(news).toContain(update.headline);
    for (const item of headlines()) expect(news).toContain(`href="${item.to}"`);
    expect(news).toContain('href="/updates"');
  });

  it("keeps its sections in order: news, agent walkthrough, local work, research, download", () => {
    const order = ['id="hero-title"', 'id="news-title"', 'id="agents-title"', 'id="local-title"', 'id="research-title"', 'id="download-title"']
      .map((mark) => position(html, mark));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    for (const kept of ["Give an agent a job to finish.", "On your computer. On your terms.", "Give Echo a"]) expect(html).toContain(kept);
  });

  it("shows the quoted words of the file on a number's link", () => {
    expect(section(html, 'id="research-title"')).toMatch(/title="In the file: Execution success[^"]*48% \| 83%"/);
  });

  it("still has the place the menu's See it work link goes to", () => {
    expect(html.match(/id="watch"/g)).toHaveLength(1);
    expect(section(html, 'id="agents-title"')).toContain('id="watch"');
  });

  it("puts every number of the news and of the research teaser inside a link", () => {
    for (const mark of ['id="news-title"', 'id="research-title"']) {
      expect(outsideLinks(section(html, mark)).match(/\S*\d\S*/g) ?? []).toEqual([]);
    }
  });
});

describe("Updates page", () => {
  const html = render(<UpdatesIndex />);

  it("links every update and finding to its page", () => {
    for (const item of NEWS) expect(html).toContain(`href="${item.to}"`);
  });

  it("puts every number inside a link", () => {
    const main = html.slice(position(html, "<main"), position(html, "</main>"));
    expect(outsideLinks(main).match(/\S*\d\S*/g) ?? []).toEqual([]);
  });
});

describe("an update's page", () => {
  const page = (slug: string) => renderToStaticMarkup(
    <MemoryRouter initialEntries={[`/updates/${slug}`]}><Routes><Route path="/updates/:slug" element={<UpdatePage />} /></Routes></MemoryRouter>);

  it.each(UPDATES.map((u) => [u.slug, u] as const))("%s: says where it stands before the details, draws its pictures, and links its record", (slug, u) => {
    const html = page(slug);
    expect(position(html, "u-status")).toBeLessThan(position(html, "a-body"));
    expect(html).toContain(`href="${REPO_BLOB}${u.page}"`);
    expect(html).toContain("sc-fit");
    expect(html).not.toContain("::scene");
  });

  it("says so when there is no such update", () => {
    expect(page("nothing")).toContain("Update not found");
  });
});

describe("Research page", () => {
  const html = render(<ResearchIndex />);

  it("lists findings, and keeps the method apart from them", () => {
    const list = html.slice(position(html, 'class="r-list"'), position(html, 'id="also-title"'));
    expect(list).not.toContain("research-methodology");
    expect(html.indexOf('href="/research/research-methodology"')).toBeGreaterThan(position(html, 'id="method-title"'));
  });

  it("doesn't link the project note on hardware, which is not research", () => {
    expect(html).not.toContain("accessible-hardware");
  });
});

describe("EchoBench page", () => {
  const html = render(<EchoBench />);
  const main = html.slice(position(html, "<main"), position(html, "</main>"));

  it("puts every number inside a link", () => {
    expect(outsideLinks(main).match(/\S*\d\S*/g) ?? []).toEqual([]);
  });

  it("says the example is invented, and tells it in words for a screen reader", () => {
    expect(main).toContain("An invented job, to show the idea.");
    expect(main).toMatch(/role="img" aria-label="An invented example\./);
  });

  it("shows no score while there is none", () => {
    if (RESULTS.length) return;
    const results = section(html, 'id="results-title"');
    expect(main.slice(0, main.indexOf("</header>"))).toContain("No model has been ranked yet.");
    expect(results).toContain("No model has taken these tasks");
    expect(results.match(/class="b-empty"/g)).toHaveLength(12);
    expect(results).not.toContain("b-share");
    expect(main).not.toMatch(/\d+(\.\d+)?\s?%/);
  });

  // An invented line, only to check the drawing. It is nobody's result.
  it("draws a result from the scorer's line, each count linked to its report", () => {
    const line = "| made-up | 2 (provisional) | 3 of 4 (per run 1, 2 of 2) | – | – | – |";
    const drawn = render(<Results results={[{ model: "bonsai", report: "docs/research/made-up.md", line }]} />);
    expect(drawn).not.toContain("No model has taken these tasks");
    expect(drawn).toMatch(new RegExp(`<a href="${REPO_BLOB}docs/research/made-up.md"[^>]*><strong>3 of 4</strong>`));
    expect(drawn).toContain("Per run: 1, 2");
    expect(drawn).toContain("too few runs to rely on");
    expect(outsideLinks(drawn).match(/\S*\d\S*/g) ?? []).toEqual([]);
  });

  it("is reached from the Research page and the footer, and leaves the menu as it was", () => {
    const research = render(<ResearchIndex />);
    expect(section(research, 'id="bench-title"')).toContain('href="/echobench"');
    expect(html.slice(html.indexOf("<footer"))).toContain('href="/echobench"');
    expect(html.slice(html.indexOf('aria-label="Main"'), html.indexOf("<main"))).not.toContain('href="/echobench"');
  });
});

describe("12.0.0 launch draft, as drawn", () => {
  const html = render(<Launch12 />);
  const main = html.slice(position(html, "<main"), position(html, "</main>"));

  it("opens with the draft notice", () => {
    expect(main.indexOf("l-draft")).toBeLessThan(main.indexOf("<h1"));
    expect(main).toContain("EchoSpeak 12.0.0 is not released.");
  });

  it("ends with the download, which offers nothing yet", () => {
    const last = main.slice(main.lastIndexOf("<section"));
    expect(last).toContain('id="download-title"');
    expect(last).toMatch(/<button[^>]*disabled/);
    expect(last).not.toMatch(/href="[^"]*\.(exe|msi|AppImage|deb|rpm)"/);
  });

  it("marks every chapter as shipped or coming", () => {
    const chapters = main.match(/<section class="l-chapter"[^>]*>/g) ?? [];
    expect(chapters.length).toBeGreaterThan(3);
    for (const chapter of chapters) expect(chapter).toMatch(/data-tag="(shipped|coming)"/);
    expect(main).toContain("Coming in 12.0.0");
  });

  it("puts every number inside a link (the release's own name aside)", () => {
    expect(outsideLinks(main).replace(/12\.0\.0/g, "").match(/\S*\d\S*/g) ?? []).toEqual([]);
  });
});

// Linux only until 12.0.0 (docs/release-gates-12.0.0.md); the website shows Windows as "coming later".
describe("Windows is coming later, on every page", () => {
  const sources = import.meta.glob(["./**/*.{ts,tsx}", "!./**/*.test.{ts,tsx}"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
  const pages: [string, string][] = [["front page", render(<Home />)], ["docs", render(<Docs />)], ["12.0.0 draft", render(<Launch12 />)]];

  it.each(pages)("%s: no Windows download, and no claim that Windows works now", (_name, html) => {
    expect(html).not.toMatch(/Download for Windows|Windows installer|Windows 10|Windows 11|x64 installer/);
    expect(html).not.toMatch(/href="[^"]*(\.exe|\.msi|releases\/latest)[^"]*"/);
    // Every sentence that names Windows says it is coming later.
    const text = html.replace(/<(script|style)\b[\s\S]*?<\/\1>/g, " ").replace(/<[^>]+>/g, " ").replace(/&#?\w+;/g, "'");
    const mentions = text.split(/(?<=[.?!])\s+|\s{2,}/).filter((sentence) => /\bWindows\b/.test(sentence));
    expect(mentions.length, "Windows is named").toBeGreaterThan(0);
    // A question that names Windows ("Windows, Mac or Linux?") is answered by the sentence after it.
    for (const sentence of mentions.filter((m) => !m.trim().endsWith("?"))) expect(sentence, sentence).toMatch(/coming later/);
  });

  it.each(pages)("%s: the way in is the Linux setup", (_name, html) => {
    expect(html).toMatch(/Set up on Linux|Download for Linux/);
  });

  it("the site no longer looks up a Windows installer", () => {
    for (const [path, text] of Object.entries(sources)) {
      expect(/exeUrl|msiUrl|\.exe\b|\.msi\b|api\.github\.com/.test(text), `${path} still reaches for an installer`).toBe(false);
    }
  });
});
