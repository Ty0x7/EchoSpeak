/**
 * The left bar's one list of chats, and what the Agents page says about each agent.
 *
 * Every chat has someone who answers: Echo, one agent, or a group. An agent can have many chats. The rows are the
 * backend's own (sessionOverview.ts); nothing here changes a chat, it only decides where and how a row is shown.
 */
import { STATUS_LABEL, type OverviewRow } from "./sessionOverview";
import type { LeanPersona, LeanRoom } from "../lean/types";

/** Waiting for the owner: these come first, whatever their age. */
export const needsYou = (status?: string): boolean => status === "needs_answer" || status === "needs_approval" || status === "needs_board";

const DAY = 86_400_000;
const startOfDay = (ms: number) => { const day = new Date(ms); day.setHours(0, 0, 0, 0); return day.getTime(); };

export type ChatGroup<T> = { key: "needs" | "today" | "week" | "earlier"; label: string; rows: T[] };

/** Needs you, then by day. Each group keeps the order it was given (most recent first); empty groups are left out. */
export function groupChats<T extends { at: number; status?: string }>(rows: T[], now = Date.now()): ChatGroup<T>[] {
  const today = startOfDay(now);
  const groups: ChatGroup<T>[] = [
    { key: "needs", label: "Needs you", rows: [] },
    { key: "today", label: "Today", rows: [] },
    { key: "week", label: "Past 7 days", rows: [] },
    { key: "earlier", label: "Earlier", rows: [] },
  ];
  for (const row of rows) {
    const place = needsYou(row.status) ? 0 : row.at >= today ? 1 : row.at >= startOfDay(today - 6.5 * DAY) ? 2 : 3;
    groups[place].rows.push(row);
  }
  return groups.filter(group => group.rows.length);
}

const PLACEHOLDER = /^(?:new|default)?\s*(?:session|thread)(?:\s+\d+)?$/i;

/**
 * What a chat is called in the list. An agent's long-running chat from before agents could have several is titled
 * with the agent's own name; it is shown as the main one, and its saved title is left alone.
 */
export function chatTitle(row: Pick<OverviewRow, "title" | "kind" | "agents">): string {
  const title = String(row.title || "").trim();
  const agent = row.kind === "agent" ? row.agents?.[0]?.name || "" : "";
  if (!title || PLACEHOLDER.test(title)) return agent ? `New chat with ${agent}` : "New chat";
  if (agent && title === agent) return `Main chat with ${agent}`;
  return title;
}

/** The second line: who answers and the project. A group's name is its title, so it says how many are in it. */
export function chatDetail(row: Pick<OverviewRow, "kind" | "agents" | "project">, who: string): string {
  const people = row.kind === "group" ? `${row.agents.length} ${row.agents.length === 1 ? "agent" : "agents"}` : who;
  const project = row.project?.name ? row.project.name + (row.project.trusted === false ? " (read-only)" : "") : "";
  return [people, project].filter(Boolean).join(" · ");
}

/** This agent's own chats with the owner, most recent first. Groups are shared, so they are not counted here. */
export function chatsWith(rows: OverviewRow[], agentId: string): OverviewRow[] {
  return rows
    .filter(row => !row.archived && row.message_count > 0 && row.kind !== "group" && (row.agents?.[0]?.id || "echo") === agentId)
    .sort((a, b) => b.last_active_at - a.last_active_at);
}

export type AgentNow = { state: "needs" | "working" | "failed" | "idle" | "new"; lead: string; chat?: OverviewRow };

/** What the agent is doing, from its chats: waiting for you, working, or the last thing it did. */
export function agentNow(chats: OverviewRow[]): AgentNow {
  const waiting = chats.find(chat => needsYou(chat.status));
  if (waiting) return { state: "needs", lead: `${STATUS_LABEL[waiting.status]} in`, chat: waiting };
  const working = chats.find(chat => chat.status === "running");
  if (working) return { state: "working", lead: "Working on", chat: working };
  if (!chats.length) return { state: "new", lead: "No chats yet" };
  if (chats[0].status === "failed") return { state: "failed", lead: "The last run failed in", chat: chats[0] };
  return { state: "idle", lead: "Last:", chat: chats[0] };
}

/** The groups an agent is in. */
export const groupsWith = (rooms: LeanRoom[], agentId?: string): LeanRoom[] =>
  rooms.filter(room => room.kind === "group" && (!agentId || room.agent_ids.includes(agentId)))
    .sort((a, b) => Math.max(b.last_message_at || 0, b.updated_at || 0) - Math.max(a.last_message_at || 0, a.updated_at || 0));

/** One line about an agent's job. */
export const agentJob = (agent: Pick<LeanPersona, "title" | "description">): string =>
  String(agent.description || agent.title || "").trim();

const ABILITY: Record<string, string> = {
  web: "the web", core: "your files", terminal: "the terminal", vision: "pictures", memory: "memory", skills: "skills",
  live: "live information", research: "research",
};
/** "Can use the web, your files and memory". Sets this list doesn't know are left out instead of shown as code names. */
export function agentAbilities(agent: Pick<LeanPersona, "toolsets">): string {
  const known = (agent.toolsets || []).map(id => ABILITY[id]).filter(Boolean);
  if (!known.length) return "";
  return `Can use ${known.length > 1 ? `${known.slice(0, -1).join(", ")} and ${known[known.length - 1]}` : known[0]}`;
}

export type RoutineRow = {
  id: string; name: string; enabled: boolean; agent_id: string; kind?: string;
  trigger_type?: string; schedule?: string; run_at?: string | null; next_run?: string | null;
  last_run?: string | null; last_result_status?: string; last_error?: string;
};
const WEEKDAYS = ["Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays"];
/** "0 9 * * 6" as "Saturdays at 9:00". Empty when it isn't one of the everyday kinds; the caller has its own words then. */
export function plainSchedule(cron?: string): string {
  const [minute, hour, day, month, weekday, more] = String(cron || "").trim().split(/\s+/);
  if (more !== undefined || !/^\d{1,2}$/.test(minute || "") || !/^\d{1,2}$/.test(hour || "") || month !== "*") return "";
  const at = `at ${Number(hour)}:${minute.padStart(2, "0")}`;
  if (day === "*" && weekday === "*") return `Every day ${at}`;
  if (day === "*" && weekday === "1-5") return `Weekdays ${at}`;
  if (day === "*" && /^[0-7]$/.test(weekday)) return `${WEEKDAYS[Number(weekday) % 7]} ${at}`;
  if (weekday === "*" && day === "1") return `First of the month ${at}`;
  return "";
}

/** Routines whose last run failed and that are still switched on. */
export const failedRoutines = (rows: RoutineRow[]): number =>
  rows.filter(row => row.enabled && (row.last_result_status === "failed" || row.last_result_status === "error")).length;
