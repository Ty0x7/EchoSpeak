import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { groupChats } from "../app/chatList";
import { withBoard, type OverviewRow } from "../app/sessionOverview";
import { ToolMenu, WorkbenchTabs } from "../workbench/Workbench";
import { BoardView, type BoardControl, type BoardPost, type BoardState } from "./Board";

const post = (id: string, more: Partial<BoardPost> = {}): BoardPost => ({ id, number: 1, kind: "finding", title: `Title ${id}`, text: "", links: [], to: "", author: "Jarvis", author_id: "scout",
  outside: false, status: "open", created_at: Date.now() / 1000, opened: 0, waits: false, answers: [], ...more });
const view = (board: BoardState | null, start = "") => renderToStaticMarkup(<BoardView start={start} people={[{ id: "echo", name: "Echo" }]}
  control={{ board, error: "", busy: false, act: async () => true, turn: async () => true } as BoardControl} />);
const on = (posts: BoardPost[]) => ({ on: true, place: "Shop", shared: true, posts });

describe("the Board tab", () => {
  it("asks before it is on, and says what a note can't do", () => {
    const html = view({ on: false, place: "Shop", shared: true, posts: [] });
    expect(html).toContain("Turn on");
    expect(html).toContain("never counts as your permission");
    expect(html).not.toContain("Write");
  });
  it("puts what waits for the owner first, and handovers apart", () => {
    const html = view(on([post("b1"), post("b2", { kind: "handover", to: "Jarvis", author: "Glados", opened: 1 }), post("b3", { kind: "question", to: "owner", waits: true }), post("b4", { status: "closed" })]));
    const at = (text: string) => { expect(html).toContain(text); return html.indexOf(text); };
    expect(at("Title b3")).toBeLessThan(at("Title b1"));
    expect(at("Title b1")).toBeLessThan(at("Handed over"));
    expect(at("Handed over")).toBeLessThan(at("Title b2"));
    expect(at("Title b2")).toBeLessThan(at("Closed"));
    expect(html).toContain("1 question, 1 finding");
    expect(html).toContain("Question for you");
    expect(html).toContain("Glados to Jarvis");
  });
  it("shows a post as plain text, says what came from the web, and opens web links only", () => {
    const html = view(on([post("b1", { text: "<img src=x> **bold**", outside: true, links: ["https://www.example.com/a", "javascript:alert(1)"], answers: [{ author: "the owner", author_id: "@owner", yours: true, text: "Yes", outside: false, at: 1 }] })]), "b1");
    expect(html).toContain("&lt;img src=x&gt; **bold**");
    expect(html).toContain("Comes partly from the web");
    expect(html).toMatch(/<button[^>]*>example\.com\/a<\/button>/);
    expect(html).toMatch(/<span[^>]*>javascript:alert\(1\)<\/span>/);
    expect(html).toContain("You · ");
  });
  it("is a tab where there is a board, and an offer under the + where it is off", () => {
    const tabs = (board: React.ComponentProps<typeof WorkbenchTabs>["board"]) => renderToStaticMarkup(<WorkbenchTabs homes={["activity", "board"]} board={board} />);
    expect(tabs({ open: 3, waits: false })).toContain(">3</small>");
    expect(tabs({ open: 3, waits: true })).toContain("A post waits for you");
    expect(renderToStaticMarkup(<ToolMenu board />)).toContain("Notes agents leave for each other. Off");
    expect(renderToStaticMarkup(<ToolMenu />)).not.toContain("Notes agents leave");
  });
});

describe("Needs you", () => {
  const row = (status: string, board_question = "") => ({ ...withBoard({ status, board_question } as OverviewRow), at: 0 });
  it("holds a chat whose post waits for the owner, but not one that is still working", () => {
    expect(groupChats([row("idle", "Red pots?")])[0].label).toBe("Needs you");
    expect(row("needs_approval", "Red pots?").status).toBe("needs_approval");
    expect(row("running", "Red pots?").status).toBe("running");
    expect(row("idle").status).toBe("idle");
  });
});
