import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RichMarkdown } from "./RichMarkdown";
import { attributeProblem, buildSrcdoc, cssProblems, estimateHtmlHeight, parseVisualBlock, viewBoxRatio } from "./visualPolicy";

// The whole sanitizer needs the browser's parser: it runs against visual-cases.json in a real browser
// (apps/desktop/scripts/check-visual-frame-browser.cjs). These pin the pure steps around it, and the backend's
// test_visuals.py pins the same rules in Python.
const THEME = { fg: "#e6e6e6", muted: "#999", accent: "#3987e5", grid: "#444", font: "system-ui, sans-serif", series: ["#111111", "#222222"] };

describe("CSS a visual may not use", () => {
  it("names every way out of the frame", () => {
    expect(cssProblems("@import 'x.css'; rect{fill:red}")).toEqual(["import"]);
    expect(cssProblems("@font-face{src:local(x)}")).toEqual(["font-face"]);
    expect(cssProblems("rect{fill:url(http://x/y)}")).toEqual(["url"]);
    expect(cssProblems("rect{fill:url( 'https://x')}")).toEqual(["url"]);
    expect(cssProblems("div{background:image-set('a.png' 1x)}")).toEqual(["url"]);
    expect(cssProblems("div{width:expression(alert(1))}")).toEqual(["expression"]);
    expect(cssProblems("div{-moz-binding:x}")).toEqual(["binding"]);
    expect(cssProblems("div{behavior:x}")).toEqual(["behavior"]);
    expect(cssProblems("div{background:u\\72l(x)}")).toEqual(["escape"]);
  });

  it("allows local references only where they are never loaded as an image", () => {
    expect(cssProblems("rect{fill:url(#grad)}")).toEqual([]);
    expect(cssProblems("rect{fill:url('#grad')}")).toEqual([]);
    expect(cssProblems("rect{stroke:url(#g);clip-path:url(#c);mask:url(#m);marker-end:url(#a)}")).toEqual([]);
    expect(cssProblems("div{background:url(#x)}")).toEqual(["url"]);
    expect(cssProblems("rect{cursor:url(#x),auto}")).toEqual(["url"]);
  });

  // s12 security review: a comment can open inside a string ("/*") and hide a url() from a checker that strips
  // comments first (until this review, comments were stripped and a hidden url passed). No comment is allowed.
  it("refuses every comment, since one can open inside a string", () => {
    expect(cssProblems("rect{fill:var(--c1)} /* url(http://x) */")).toEqual(["comment", "url"]);
    expect(cssProblems("/* x */ @imp/**/ort 'y'")).toEqual(["comment"]);
    expect(cssProblems('p{x:"/*";background:url(http://h/x);y:"*/"}')).toEqual(["comment", "url"]);
  });

  it("refuses CSS that draws text the figures check can't read", () => {
    expect(cssProblems("p::after{content:' $4,875,000'}")).toEqual(["generated text"]);
    expect(cssProblems("ol{counter-reset:list-item 4875}")).toEqual(["generated text"]);
    expect(cssProblems("ul{list-style:'$9 '}")).toEqual(["generated text"]);
    expect(cssProblems("div{align-content:center;justify-content:end;list-style:none}")).toEqual([]);
  });
});

describe("attributes a visual may not keep", () => {
  it("removes handlers, outside links and URL-bearing attributes", () => {
    expect(attributeProblem("rect", "onclick", "x()")).toBe("attribute:onclick");
    expect(attributeProblem("rect", "ONLOAD", "x()")).toBe("attribute:onload");
    expect(attributeProblem("use", "href", "https://x/y.svg#a")).toBe("attribute:href");
    expect(attributeProblem("use", "xlink:href", "#shape")).toBe("");
    expect(attributeProblem("text", "href", "#shape")).toBe("attribute:href");
    expect(attributeProblem("div", "src", "x.png")).toBe("attribute:src");
    expect(attributeProblem("svg", "xml:base", "http://x/")).toBe("attribute:xml:base");
    expect(attributeProblem("svg", "xmlns:evil", "http://x")).toBe("attribute:xmlns:evil");
    expect(attributeProblem("svg", "xmlns:xlink", "http://www.w3.org/1999/xlink")).toBe("");
  });

  it("finds schemes hidden by case, spaces or control characters", () => {
    expect(attributeProblem("rect", "fill", " JaVa\tScRiPt:alert(1)")).toBe("attribute:fill");
    expect(attributeProblem("rect", "fill", "data:image/png;base64,AAAA")).toBe("attribute:fill");
    expect(attributeProblem("rect", "fill", "url( http://x/y )")).toBe("attribute:fill");
    expect(attributeProblem("rect", "fill", "url(#grad)")).toBe("");
    expect(attributeProblem("rect", "style", "fill:url(http://x)")).toBe("css:url");
    expect(attributeProblem("rect", "style", "fill:var(--c2);stroke:var(--fg)")).toBe("");
  });
});

describe("the block's headers and body", () => {
  it("reads title, text and source, then markup from the first line that starts with <", () => {
    const block = parseVisualBlock("title: Spending\ntext: Rent is the largest share.\nsource: your message\n<svg viewBox=\"0 0 10 5\"></svg>");
    expect(block).toMatchObject({ title: "Spending", text: "Rent is the largest share.", source: "your message", kind: "svg" });
    expect(block.body).toBe('<svg viewBox="0 0 10 5"></svg>');
  });

  it("treats a fragment as HTML, skips an XML prolog, and caps the headers", () => {
    expect(parseVisualBlock("title: Card\n<div>Total 5</div>").kind).toBe("html");
    expect(parseVisualBlock("title: X\n<?xml version=\"1.0\"?>\n<svg></svg>").kind).toBe("svg");
    expect(parseVisualBlock(`title: ${"t".repeat(200)}\n<svg></svg>`).title).toHaveLength(80);
    expect(parseVisualBlock(`text: ${"w".repeat(900)}\n<svg></svg>`).text).toHaveLength(600);
  });
});

describe("the frame's document", () => {
  it("starts with a policy that fetches nothing, and has no script", () => {
    const doc = buildSrcdoc("<svg></svg>", "svg", THEME);
    expect(doc.indexOf(`content="default-src 'none'; style-src 'unsafe-inline'; img-src data:"`)).toBeLessThan(doc.indexOf("<style>"));
    expect(doc).not.toMatch(/<script/i);
    expect(doc).toContain("--c1:#111111;--c2:#222222;--c3:#3987e5;");
    expect(doc).toContain("color-scheme:normal;");
    expect(buildSrcdoc("", "svg", { ...THEME, scheme: "dark" })).toContain("color-scheme:dark;");
    expect(buildSrcdoc("", "svg", { ...THEME, scheme: "dark}body{x:y" })).toContain("color-scheme:normal;");
  });

  it("refuses a theme value that could break out of the variable", () => {
    const doc = buildSrcdoc("", "html", { ...THEME, fg: "red}</style><script>alert(1)</script>", accent: "url(http://x)" });
    expect(doc).toContain("--fg:#e6e6e6;");
    expect(doc).not.toContain("alert");
    expect(doc).toContain("--accent:#3987e5;");
  });

  it("sizes an HTML card to its rows, within limits", () => {
    expect(estimateHtmlHeight("<p>Card 5</p>", "Card 5")).toBe(64);
    expect(estimateHtmlHeight("<table>" + "<tr><td>a</td></tr>".repeat(6) + "</table>", "a a a a a a")).toBe(168);
    expect(estimateHtmlHeight("<div>" + "<p>x</p>".repeat(50) + "</div>", "x")).toBe(480);
  });

  it("takes an SVG's proportions from its viewBox", () => {
    expect(viewBoxRatio('<svg viewBox="0 0 640 320"></svg>')).toBe(2);
    expect(viewBoxRatio("<svg viewBox='0,0,300,300'></svg>")).toBe(1);
    expect(viewBoxRatio("<svg width=\"10\"></svg>")).toBeNull();
    expect(viewBoxRatio('<svg viewBox="0 0 0 10"></svg>')).toBeNull();
  });
});

describe("visual blocks in a reply", () => {
  const visual = (n: number) => "```visual\ntitle: Chart " + n + "\ntext: Fallback " + n + "\n<svg viewBox=\"0 0 10 5\"><rect width=\"9\" height=\"4\"/></svg>\n```";

  it("never puts the model's markup in the app's page", () => {
    // Without a browser parser here the sanitizer rejects, so this is the fallback path; in a browser the markup
    // goes only into the sealed frame's srcdoc (check-visual-frame-browser.cjs).
    const html = renderToStaticMarkup(React.createElement(RichMarkdown, { text: `Here:\n\n${visual(1)}` }));
    expect(html).not.toContain("<rect");
    expect(html).not.toContain("<svg viewBox=\"0 0 10 5\"");
    expect(html).toContain("Chart 1");
    expect(html).toContain("Fallback 1");
  });

  it("draws the first three of a reply and shows the rest as text", () => {
    const html = renderToStaticMarkup(React.createElement(RichMarkdown, { text: [1, 2, 3, 4].map(visual).join("\n\n") }));
    expect(html.match(/only the first three visuals of a reply are drawn/g)).toHaveLength(1);
    expect(html).toContain("Fallback 4");
  });

  it("waits while the block is still being written", () => {
    const open = "```visual\ntitle: Chart\n<svg viewBox=\"0 0 10 5\"><rect";
    const html = renderToStaticMarkup(React.createElement(RichMarkdown, { text: open, streaming: true }));
    expect(html).toContain("Preparing visual");
    expect(html).not.toContain("<rect");
  });
});
