import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { Home } from "./Home";
import Launch12 from "./launch/drafts/Launch12";
import { REPO_BLOB } from "./research/posts";
import { latestUpdate } from "./updates/updates";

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
/** The words of a piece of HTML that are not inside a link, a date or a decoration. */
const outsideLinks = (html: string) => html
  .replace(/<(a|time)\b[^>]*>[\s\S]*?<\/\1>/g, " ")
  .replace(/<([a-z]+)\b[^>]*aria-hidden="true"[^>]*>[\s\S]*?<\/\1>/g, " ")
  .replace(/<[^>]+>/g, " ")
  .replace(/&#?\w+;/g, "'");

describe("front page", () => {
  const html = render(<Home />);

  it("shows the latest update where the recorded demo was, linked to its full page", () => {
    const update = latestUpdate()!;
    const latest = section(html, 'id="latest-title"');
    expect(latest).toContain("Latest update");
    expect(latest).toContain(update.name);
    expect(latest).toContain(`href="${REPO_BLOB}${update.page}"`);
    expect(latest).toContain("Read the full update");
    // The demo is gone: no desktop and terminal tabs, no recorded screenshots.
    expect(html).not.toContain('role="tablist"');
    expect(html).not.toContain("h-workspace");
    expect(html).not.toContain("Recorded in EchoSpeak");
  });

  it("keeps its sections in order: latest update, agent walkthrough, local work, updates, research, download", () => {
    const order = ['id="hero-title"', 'id="latest-title"', 'id="agents-title"', 'id="local-title"', 'id="streams-title"', 'id="research-title"', 'id="download-title"']
      .map((mark) => position(html, mark));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    for (const kept of ["Give an agent a job to finish.", "On your computer. At your discretion.", "EchoSpeak Research", "Give Echo", "a project."]) {
      expect(html).toContain(kept);
    }
  });

  it("shows the latest harness update and the latest model update further down", () => {
    const streams = section(html, 'id="streams-title"');
    for (const kind of ["harness", "model"] as const) {
      const update = latestUpdate(kind)!;
      expect(streams).toContain(update.name);
      expect(streams).toContain(`href="${REPO_BLOB}${update.page}"`);
    }
  });

  it("shows the quoted words of the file on a number's link", () => {
    expect(section(html, 'id="streams-title"')).toContain('title="In the file: 47 sandbox tests pass"');
    expect(section(html, 'id="research-title"')).toMatch(/title="In the file: Execution success[^"]*48% \| 83%"/);
  });

  it("still has the place the menu's See it work link goes to", () => {
    expect(html.match(/id="watch"/g)).toHaveLength(1);
    expect(section(html, 'id="agents-title"')).toContain('id="watch"');
  });

  it("puts every number of the updates and of the research teaser inside a link", () => {
    for (const mark of ['id="latest-title"', 'id="streams-title"', 'id="research-title"']) {
      expect(outsideLinks(section(html, mark)).match(/\S*\d\S*/g) ?? []).toEqual([]);
    }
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
