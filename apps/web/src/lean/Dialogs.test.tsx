import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { RoomDialog, RoomHeader } from "./Dialogs";
import type { LeanPersona, LeanRoom } from "./types";

vi.mock("react-dom", async (load) => ({ ...(await load<typeof import("react-dom")>()), createPortal: (node: React.ReactNode) => node }));

const agent = (id: string, name: string, provider = ""): LeanPersona =>
  ({ id, name, title: "", description: "", soul: "", avatar: "", initials: name[0], model: { provider, model_id: "" }, toolsets: [], builtin: false });
const room = { id: "r", name: "Crew", kind: "group", agent_ids: ["a", "b"], thread_id: "t", mode: "discussion", max_messages: 15 } as unknown as LeanRoom;
const show = (agents: LeanPersona[], defaultProvider: string) => {
  const text = (node: React.ReactElement) => renderToStaticMarkup(node).replace(/<option[^>]*>[^<]*<\/option>/g, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
  return {
    header: text(<RoomHeader room={room} agents={agents} defaultProvider={defaultProvider} onEdit={() => {}} />),
    dialog: text(<RoomDialog room={room} agents={agents} defaultProvider={defaultProvider} onClose={() => {}} onSave={async () => {}} />),
    limit: renderToStaticMarkup(<RoomDialog room={room} agents={agents} defaultProvider={defaultProvider} onClose={() => {}} onSave={async () => {}} />).includes("<select"),
  };
};

vi.stubGlobal("document", { body: {} });

describe("the turn limit of a group that works together", () => {
  it("is not offered while every member is local", () => {
    const seen = show([agent("a", "Echo"), agent("b", "Glados", "lmstudio")], "lmstudio");
    expect(seen.limit).toBe(false);
    expect(seen.dialog).toContain("No turn limit for local models");
    expect(seen.header).not.toContain("turns");
  });
  it("names the members it is for, by their own model or the app's default", () => {
    const one = show([agent("a", "Echo"), agent("b", "Glados", "anthropic")], "lmstudio");
    expect(one.limit).toBe(true);
    expect(one.dialog).toContain("Glados uses a paid model:");
    expect(one.header).toContain("at most 15 paid turns");
    expect(show([agent("a", "Echo"), agent("b", "Glados", "lmstudio")], "openai").dialog).toContain("Echo uses a paid model:");
  });
  it("starts at 15", () => {
    const fresh = renderToStaticMarkup(<RoomDialog room={{ ...room, max_messages: undefined }} agents={[agent("a", "Echo", "anthropic"), agent("b", "Glados")]} onClose={() => {}} onSave={async () => {}} />);
    expect(fresh).toMatch(/<option[^>]*selected[^>]*>at most 15 turns/);
  });
  it("ignores agents who are not in the group", () => {
    expect(show([agent("a", "Echo"), agent("b", "Glados"), agent("c", "Ada", "xai")], "lmstudio").limit).toBe(false);
  });
});
