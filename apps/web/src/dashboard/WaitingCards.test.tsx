import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { cardSegment, openCards, WaitingCard, type SavedCard } from "./WaitingCards";

const card = (more: Partial<SavedCard> = {}): SavedCard => ({
  id: "c1", work_id: "w1", agent_id: "echo", kind: "tool", tool: "file_delete", summary: "Delete old.csv", reason: "it removes a file",
  args: { path: "old.csv" }, recovered: true, open: true, expired: false, ...more,
});
const draw = (saved: SavedCard) => renderToStaticMarkup(
  <WaitingCard card={saved} agent={{ id: "echo", name: "Echo" }} onDecide={async () => {}} onDismiss={async () => {}} />);

describe("an approval or question that outlived its turn", () => {
  it("leaves out the ones a running turn shows itself, and the ones an answer no longer helps", () => {
    const items = [card(), card({ id: "live", recovered: undefined }), card({ id: "over", open: false })];
    expect(openCards(items).map(item => item.id)).toEqual(["c1"]);
  });

  it("can only be allowed once or declined, with exactly what will run", () => {
    const html = draw(card());
    expect(html).toContain("Echo stopped here and still waits for you.");
    expect(html).toContain("Allow once");
    expect(html).toContain("Decline");
    expect(html).toContain("old.csv");
    expect(html).not.toContain("For this chat");
    expect(html).not.toContain("Always allow");
  });

  it("asks a question with its choices, and can be left", () => {
    const question = card({ kind: "question", tool: "ask_user", question: "Which colour?", options: ["Blue", "White"], allow_other: true });
    expect(cardSegment(question)).toMatchObject({ question: "Which colour?", options: ["Blue", "White"], allowOther: true });
    const html = draw(question);
    expect(html).toContain("Echo is asking");
    expect(html).toContain(">Blue<");
    expect(html).toContain("Leave it");
  });

  it("offers no Allow after a day, because it would be refused", () => {
    const html = draw(card({ expired: true }));
    expect(html).toContain("Dismiss");
    expect(html).not.toContain("Allow once");
  });
});
