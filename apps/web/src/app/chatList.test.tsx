import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { agentAbilities, agentNow, chatDetail, chatTitle, chatsWith, failedRoutines, groupChats, groupsWith, plainSchedule } from "./chatList";
import type { OverviewRow } from "./sessionOverview";
import { ChatList } from "../components/ChatList";
import { ProjectSidebar } from "../components/ProjectSidebar";
import { AgentsPage } from "../lean/AgentsPage";
import { directRoom } from "../lean/AgentsHome";
import { nextTyped } from "../dashboard/WelcomeTitle";
import { nextAct } from "../dashboard/ComposerEcho";
import type { LeanPersona, LeanRoom } from "../lean/types";

const NOW = new Date(2026, 11, 23, 14, 0).getTime();
const hours = (count: number) => NOW - count * 3_600_000;
const row = (id: string, more: Partial<OverviewRow> = {}): OverviewRow => ({
  thread_id: id, title: id, last_active_at: hours(1) / 1000, message_count: 2, kind: "echo", agents: [{ id: "echo", name: "Echo" }],
  project_id: "", project: null, status: "idle", ...more,
});
const jarvis = { kind: "agent" as const, agents: [{ id: "scout", name: "Jarvis" }] };
const agent = (id: string, name: string, more: Partial<LeanPersona> = {}): LeanPersona => ({
  id, name, title: "", description: `${name}'s job`, soul: "", avatar: "", initials: name[0], model: { provider: "", model_id: "" }, toolsets: [], builtin: false, ...more,
});
const team = [agent("scout", "Jarvis", { toolsets: ["web", "memory", "odd_code_name"] }), agent("echo", "Echo"), agent("forge", "Glados")];
const room = (id: string, more: Partial<LeanRoom> = {}): LeanRoom => ({
  id, name: id, kind: "group", agent_ids: ["echo", "scout"], thread_id: `t_${id}`, last_message_at: 0, last_preview: "", updated_at: 0, ...more,
});

describe("the one list of chats", () => {
  it("puts what waits for you first, however old, then the days", () => {
    const groups = groupChats([
      { at: hours(1), status: "running" }, { at: hours(13), status: "idle" }, { at: hours(15), status: "idle" },
      { at: hours(24 * 6), status: "failed" }, { at: hours(24 * 9), status: "idle" }, { at: hours(24 * 30), status: "needs_approval" },
    ], NOW);
    expect(groups.map(group => [group.label, group.rows.length])).toEqual([["Needs you", 1], ["Today", 2], ["Past 7 days", 2], ["Earlier", 1]]);
    expect(groupChats([], NOW)).toEqual([]);
  });

  it("names a chat by its topic, and an agent's old long chat as the main one", () => {
    expect(chatTitle(row("a", { title: "Weekend in Lisbon", ...jarvis }))).toBe("Weekend in Lisbon");
    expect(chatTitle(row("a", { title: "Jarvis", ...jarvis }))).toBe("Main chat with Jarvis");
    expect(chatTitle(row("a", { title: "New Session", ...jarvis }))).toBe("New chat with Jarvis");
    expect(chatTitle(row("a", { title: "New Session" }))).toBe("New chat");
    expect(chatTitle(row("a", { title: "Session notes" }))).toBe("Session notes");
  });

  it("says who answers and the project, and counts a group", () => {
    const shop = { id: "p", name: "Shop", trusted: true };
    expect(chatDetail(row("a", { project: shop }), "Echo")).toBe("Echo · Shop");
    expect(chatDetail(row("a", { project: { ...shop, trusted: false } }), "Echo")).toBe("Echo · Shop (read-only)");
    expect(chatDetail(row("a", { kind: "group", agents: team, project: shop }), "Shop team")).toBe("3 agents · Shop");
  });

  const list = (rows: OverviewRow[], more = {}) => renderToStaticMarkup(<ChatList now={NOW} activeId="b" scope="all" projectId="" onScope={() => {}}
    onSelect={() => {}} onRename={() => {}} onDelete={() => {}} {...more}
    rows={rows.map(item => ({ id: item.thread_id, name: chatTitle(item), at: item.last_active_at * 1000, status: item.status, detail: chatDetail(item, "Echo"), agents: item.agents }))} />);

  it("shows every chat once, marks the open one and says its state in words", () => {
    const html = list([row("a", { title: "Fix the price", status: "running" }), row("b", { title: "Birthday" }), row("c", { title: "Photos", status: "needs_approval" })]);
    for (const title of ["Fix the price", "Birthday", "Photos"]) expect(html.split(`<strong>${title}</strong>`).length).toBe(2);
    expect(html.match(/aria-current="true"/g)?.length).toBe(1);
    expect(html).toContain('aria-label="Fix the price, Echo, Working"');
    expect(html).toContain('aria-label="Photos, Echo, Needs approval"');
    expect(html.indexOf("Photos")).toBeLessThan(html.indexOf("Fix the price"));
  });

  it("keeps a chat that is working and needs you under Needs you", () => {
    const html = list([row("c", { title: "Photos", status: "needs_answer" })], { workingIds: new Set(["c"]) });
    expect(html).toContain('data-group="needs"');
    expect(html).toContain("Needs your answer");
  });

  it("says so when there is nothing", () => {
    expect(list([])).toContain("No chats yet");
    expect(list([], { scope: "echo" })).toContain("Choose Everyone");
    expect(list([], { hydrating: true })).toContain("Restoring chats…");
  });
});

describe("the left bar", () => {
  const base = {
    collapsed: false, projects: [], activeProjectId: "", activeSessionId: "s1", activeView: "chat",
    sessions: [{ id: "s1", name: "Lisbon trip", at: NOW, detail: "Jarvis", agents: [{ id: "scout", name: "Jarvis" }] }],
    onToggleCollapsed() {}, onNewSession() {}, onAddFolder() {}, onSelectSession() {}, onRenameSession() {}, onDeleteSession() {},
    onDeleteProject() {}, onView() {}, onSettings() {}, onPage() {}, onSearchChats: async () => [], pageWarnings: { routines: "1 failed" },
    agents: { count: 1, onNew() {}, list: <span>Jarvis contact</span> },
  };
  const unified = { scope: "all" as const, onScope() {}, projectId: "" };

  it("has New chat on top, Agents as a page, and one list", () => {
    const html = renderToStaticMarkup(<ProjectSidebar {...base} unified={unified} />);
    expect(html).toContain("New chat");
    expect(html).toContain('data-nav-id="agents"');
    expect(html).not.toContain("Jarvis contact");
    expect(html.split("<strong>Lisbon trip</strong>").length).toBe(2);
    expect(html).toContain('<small class="is-warn">1 failed</small>');
    expect(html.match(/aria-label="Collapse sidebar"/g)?.length).toBe(1);
  });

  it("marks the open page, not also the chat behind it", () => {
    const html = renderToStaticMarkup(<ProjectSidebar {...base} unified={unified} page="agents" />);
    expect(html.match(/aria-current="(true|page)"/g)).toEqual(['aria-current="page"']);
  });

  it("reaches every page from the icon rail", () => {
    const html = renderToStaticMarkup(<ProjectSidebar {...base} collapsed unified={unified} />);
    for (const label of ["Agents", "Group chats", "Projects", "Artifacts", "Creations"]) expect(html).toContain(`aria-label="${label}"`);
    expect(html).toContain('aria-label="Routines, 1 failed"');
  });

  it("leaves the older layout alone: agents are a place there, not a page", () => {
    const html = renderToStaticMarkup(<ProjectSidebar {...base} environment="agents" onEnvironment={() => {}} />);
    expect(html).toContain("Jarvis contact");
    expect(html).not.toContain('data-nav-id="agents"');
  });
});

describe("the Agents page", () => {
  const nothing = () => {};
  const page = (chats: OverviewRow[], agentId = "", rooms: LeanRoom[] = []) => renderToStaticMarkup(<AgentsPage apiBase="" agents={team} rooms={rooms} chats={chats} agentId={agentId}
    routines={[{ id: "r", name: "Garden check", enabled: true, agent_id: "scout", trigger_type: "manual", last_result_status: "failed" }]}
    onAgent={nothing} onNewChat={nothing} onOpenChat={nothing} onOpenGroup={nothing} onEdit={nothing} onNewAgent={nothing} onRoutines={nothing} />);

  it("counts an agent's own chats: not groups, empty ones or someone else's", () => {
    const rows = [row("a"), row("old", { ...jarvis, last_active_at: 1 }), row("b", jarvis), row("empty", { ...jarvis, message_count: 0 }),
      row("g", { kind: "group", agents: [{ id: "scout", name: "Jarvis" }, { id: "echo", name: "Echo" }] })];
    expect(chatsWith(rows, "scout").map(item => item.thread_id)).toEqual(["b", "old"]);
    expect(chatsWith(rows, "echo").map(item => item.thread_id)).toEqual(["a"]);
  });

  it("says what an agent is doing: waiting beats working beats the last thing", () => {
    expect(agentNow([row("a"), row("b", { status: "running" }), row("c", { status: "needs_approval" })]).state).toBe("needs");
    expect(agentNow([row("a"), row("b", { status: "running" })])).toMatchObject({ state: "working", chat: { thread_id: "b" } });
    expect(agentNow([row("a", { status: "failed" })]).state).toBe("failed");
    expect(agentNow([row("a"), row("b", { status: "failed" })]).state).toBe("idle");
    expect(agentNow([]).lead).toBe("No chats yet");
  });

  it("shows one card per agent, Echo first, with a way to open it and to start a chat", () => {
    const html = page([row("b", { ...jarvis, title: "Weekend in Lisbon" })], "", [room("Shop team"), room("direct", { kind: "direct", agent_ids: ["scout"] })]);
    expect(html.indexOf(">Echo</h2>")).toBeLessThan(html.indexOf(">Jarvis</h2>"));
    for (const name of ["Echo", "Jarvis", "Glados"]) { expect(html).toContain(`aria-label="Open ${name}"`); expect(html).toContain(`aria-label="New chat with ${name}"`); }
    expect(html).toContain("<b>Weekend in Lisbon</b>");
    expect(html).toContain("Working together");
    expect(html).not.toContain("<strong>direct</strong>");
  });

  it("shows one agent with its chats and routines, and the team again when that agent is gone", () => {
    const html = page([row("b", { ...jarvis, title: "Weekend in Lisbon" }), row("a", { title: "Echo's own" })], "scout");
    expect(html).toContain("Chats with Jarvis");
    expect(html).toContain("Weekend in Lisbon");
    expect(html).not.toContain("Echo&#x27;s own");
    expect(html).toContain("Garden check");
    expect(html).toContain("Last run failed");
    expect(html).toContain("Uses the app&#x27;s model · Can use the web and memory");
    expect(page([], "deleted")).toContain("Add someone new");
  });

  it("says when a routine runs in words", () => {
    expect(["0 9 * * 6", "30 18 * * *", "5 8 * * 1-5", "0 7 1 * *", "0 9 * * 7"].map(plainSchedule))
      .toEqual(["Saturdays at 9:00", "Every day at 18:30", "Weekdays at 8:05", "First of the month at 7:00", "Sundays at 9:00"]);
    for (const other of ["*/5 * * * *", "0 9 * 3 *", "0 9 * * 1,3", "0 9 2 * 1", "", undefined]) expect(plainSchedule(other)).toBe("");
  });

  it("finds groups by member and counts failed routines that are on", () => {
    expect(groupsWith([room("a"), room("b", { agent_ids: ["forge", "echo"] })], "scout").map(item => item.id)).toEqual(["a"]);
    const routine = { id: "r", name: "r", agent_id: "echo", last_result_status: "failed" };
    expect(failedRoutines([{ ...routine, enabled: true }, { ...routine, enabled: false }, { ...routine, enabled: true, last_result_status: "complete" }])).toBe(1);
    expect(agentAbilities({ toolsets: ["odd"] })).toBe("");
  });

  it("keeps the agent's own messages in the first chat that was used", () => {
    const direct = (id: string, created_at: number, last_message_at: number) => room(id, { kind: "direct", agent_ids: ["scout"], created_at, last_message_at });
    expect(directRoom([direct("new", 9, 9), direct("old", 1, 5), direct("empty", 0.5, 0)], "scout")?.id).toBe("old");
  });
});

describe("a new chat", () => {
  it("types the question, and only retypes the name when someone else answers", () => {
    let shown = "";
    const steps = (text: string) => { let count = 0; while (shown !== text) { shown = nextTyped(shown, text); if (++count > 200) throw new Error("never done"); } return count; };
    expect(steps("What should Echo do?")).toBe(20);
    expect(steps("What should Jarvis do?")).toBe("Echo do?".length + "Jarvis do?".length);
  });

  it("gives Echo something different to do each time", () => {
    for (let dice = 0; dice <= 1; dice += 0.05) for (const last of ["look", "bounce", "stroll", "hop"] as const) expect(nextAct(last, dice)).not.toBe(last);
  });
});
