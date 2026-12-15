import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ProjectSidebar } from "./ProjectSidebar";

// The collapsed sidebar is a 56 px rail of icons. Its three bands (the expand button, the scrolling list, the footer)
// must put their icons on one centre line. Measured in a browser before this test existed, they sat on three:
// the footer 6 px left of the rail's centre, the list 1.5 px right, and a session icon 3 px further right again.
// This runner has no layout engine, so the test pins the declared geometry that produces one centre line.
// The stylesheets are read from disk as text: the test runner stubs CSS imports, and this project's tsconfig has
// no Node types, so the module is named at run time.
const nodeFs = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(path: URL, encoding: "utf8"): string };
const css = (file: string) => readFileSync(new URL(file, import.meta.url), "utf8");
const chatPolishCss = css("../dashboard/chatPolish.css"), leanCss = css("../lean/lean.css"), sidebarCss = css("./sidebar.css");
const px = (value: string | undefined) => Number.parseFloat(value || "0");

const base = {
  collapsed: true, projects: [], activeProjectId: "", activeSessionId: "s1", activeView: "chat",
  sessions: [{ id: "s1", name: "Lisbon trip", at: 0 }, { id: "s2", name: "Weekly review", at: 0 }],
  onToggleCollapsed() {}, onNewSession() {}, onAddFolder() {}, onSelectSession() {}, onRenameSession() {}, onDeleteSession() {},
  onDeleteProject() {}, onView() {}, onSettings() {}, onPage() {}, onEnvironment() {}, onSearchChats: async () => [],
  agents: { count: 1, onNew() {}, list: <span>Jarvis contact</span> },
};
const rail = (environment: "chat" | "agents" | "code" = "chat") =>
  renderToStaticMarkup(<ProjectSidebar {...base} environment={environment} codeTree={<span>Code tree</span>}
    footerExtra={<div className="wb-sidebar-actions"><button aria-label="Pull requests" title="Pull requests">p</button></div>} />);

/** [top, right, bottom, left] of a CSS padding shorthand. */
function sides(padding: string): number[] {
  const v = padding.trim().split(/\s+/).map(px);
  return [v[0], v[1] ?? v[0], v[2] ?? v[0], v[3] ?? v[1] ?? v[0]];
}
const asideInsets = (html: string) => {
  const style = html.match(/<aside[^>]*style="([^"]*)"/)![1];
  const [, right, , left] = sides(style.match(/(?:^|;)padding:([^;]+)/)![1]);
  return { left, right };
};
const declared = (source: string, selector: string, property: string) => {
  const body = source.match(new RegExp(`${selector.replace(/[.\\[\]]/g, "\\$&")}\\s*\\{([^}]*)\\}`))?.[1] || "";
  return body.match(new RegExp(`(?:^|[;\\s])${property}\\s*:\\s*([^;]+)`))?.[1]?.trim();
};

describe("collapsed sidebar rail", () => {
  it("is the icon rail, in every environment", () => {
    for (const env of ["chat", "agents", "code"] as const) {
      const html = rail(env);
      expect(html.includes("is-collapsed")).toBe(true);
      expect(html.includes('aria-label="Expand sidebar"')).toBe(true);
      expect(html.includes('aria-label="Settings"')).toBe(true);
    }
  });

  it("gives its three bands the same inset on the left and on the right", () => {
    const html = rail();
    const aside = asideInsets(html);
    const inline = html.match(/<style>([\s\S]*?)<\/style>/)![1];
    const bands = {
      "expand button": sides(declared(chatPolishCss, ".echo-root .sidebar-navigation", "padding")!)[1],
      "scrolling list": px(declared(inline, ".echo-sidebar-scroll", "padding-right")),
      "footer": px(declared(inline, ".echo-sidebar-edge-pad", "padding-right")),
    };
    for (const [band, right] of Object.entries(bands)) expect(`${band}: ${aside.right + right}`).toBe(`${band}: ${aside.left}`);
  });

  it("lets no scrollbar take room in the rail, where it would push the icons sideways", () => {
    const inline = rail().match(/<style>([\s\S]*?)<\/style>/)![1];
    expect(declared(inline, ".echo-sidebar-scroll", "scrollbar-width")).toBe("none");
    expect(px(declared(inline, ".echo-sidebar-scroll::-webkit-scrollbar", "width"))).toBe(0);
  });

  it("centres the footer's fixed-width buttons instead of leaving them at the left edge", () => {
    expect(declared(sidebarCss, ".es-sidebar-refined.is-collapsed .echo-sidebar-edge-pad", "justify-items")).toBe("center");
  });

  it("declares each side's padding on a rail button, so a re-render cannot fall back to the browser's own", () => {
    // React clears a longhand (padding-left) that turns undefined on an update, even when the shorthand (padding)
    // is still set; the browser's default button padding (6 px left) then shows and the icon slides right.
    const buttons = [...rail().matchAll(/<button class="echo-side-button[^"]*"[^>]*style="([^"]*)"/g)].map((m) => m[1]);
    expect(buttons.length).toBeGreaterThanOrEqual(3);  // two sessions and Settings
    for (const style of buttons) {
      expect(style).toMatch(/(?:^|;)padding-left:0(?:;|$)/);
      expect(style).toMatch(/(?:^|;)padding-right:0(?:;|$)/);
      expect(style).not.toMatch(/(?:^|;)padding:/);
    }
  });

  it("keeps the agents' faces on the same centre line", () => {
    // The roster's own 2 px right inset (room for the full sidebar's scrollbar) must be taken back in the rail.
    expect(declared(leanCss, ".es-roster.is-collapsed", "padding-right")).toBe("0");
    expect(declared(leanCss, ".es-roster.is-collapsed", "justify-items")).toBe("center");
  });
});
