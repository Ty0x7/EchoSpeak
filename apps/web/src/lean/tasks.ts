/**
 * The "Tasks" checklist view (design spec section 3.10): pure functions from a `task_list` snapshot to
 * text. The terminal words everything the same way (apps/terminal/echospeak_cli/tui/tasks.py); both are held to one
 * fixture, tasks.fixtures.json (tasksView.test.ts here, tests/test_tasks_view.py there). Change the words in all
 * three or none. No clock reads, no DOM.
 */
export type TaskItem = {
  n: number;
  text: string;
  status: "pending" | "in_progress" | "done" | "dropped";
  by?: string;
  started_at?: number;
  ended_at?: number;
  notes?: string[];
  unverified?: boolean;
  reason?: string;
};

export type TaskSnapshot = {
  list_id: string;
  revision: number;
  state: "active" | "finished" | "stopped" | "closed" | "none";
  change?: string;
  current?: number | null;
  done?: number;
  total?: number;
  title?: string;
  reason?: string;
  items: TaskItem[];
};

export const TITLE = "Tasks";
/** Rows in the window, "+N more" included (the same as the terminal). */
export const SLOTS = 5;
export const NEEDS_OK = "needs your OK";
export const SAY_CONTINUE = "say continue";
/** A done step nothing checked (the harness's check step closed with no passing check). */
export const NOT_VERIFIED = "not verified";

/** The snapshot to keep: the newer revision of the same list; a different list replaces; garbage is ignored. */
export function acceptTasks(old: TaskSnapshot | undefined, next: unknown): TaskSnapshot | undefined {
  const snap = next as TaskSnapshot | null | undefined;
  if (!snap || typeof snap !== "object" || !Array.isArray(snap.items)) return old;
  if (!old || old.list_id !== snap.list_id) return snap;
  return Number(snap.revision || 0) >= Number(old.revision || 0) ? snap : old;
}

// Terminal escape sequences and control characters never reach the screen (the terminal does the same: render.sanitize).
const ESCAPES = /\u001b\[[0-?]*[ -/]*[@-~]|\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)?|\u001b[@-Z\\-_]/g;
const CONTROLS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g;
const oneLine = (text: unknown, limit: number) => {
  const flat = String(text ?? "").replace(ESCAPES, "").replace(CONTROLS, "").replace(/\s+/g, " ").trim();
  return flat.length > limit ? flat.slice(0, limit - 1) + "…" : flat;
};

export function counts(snap: TaskSnapshot): [number, number] {
  if (Number.isFinite(snap.done) && Number.isFinite(snap.total)) return [Number(snap.done), Number(snap.total)];
  const live = snap.items.filter((i) => i.status !== "dropped");
  return [live.filter((i) => i.status === "done").length, live.length];
}

export const currentItem = (snap: TaskSnapshot) => snap.items.find((i) => i.status === "in_progress");
/** " · N dropped" when steps were dropped from a list that is over. */
export const droppedWords = (snap: TaskSnapshot) => {
  const n = snap.items.filter((i) => i.status === "dropped").length;
  return n ? ` · ${n} dropped` : "";
};
export const header = (snap: TaskSnapshot) => `${TITLE} ${counts(snap)[0]} of ${counts(snap)[1]}`;
export const stoppedWords = (snap: TaskSnapshot) => (snap.reason ? `stopped: ${oneLine(snap.reason, 80)}` : "stopped");

/** The collapsed row: the header and the step in progress (or why it stopped). */
export function oneRow(snap: TaskSnapshot): string {
  if (snap.state === "finished") return `${TITLE} ${counts(snap)[1]} of ${counts(snap)[1]} done${droppedWords(snap)}`;
  if (snap.state === "stopped") return `${header(snap)} · ${stoppedWords(snap)}`;
  const item = currentItem(snap);
  return item ? `${header(snap)} · ${oneLine(item.text, 80)}` : header(snap);
}

/** The one line kept in the chat when the list ends ("" while it is still going). */
export function endLine(snap: TaskSnapshot): string {
  if (snap.state === "finished") return `${TITLE} ${counts(snap)[1]} of ${counts(snap)[1]} done${droppedWords(snap)}`;
  if (snap.state === "stopped") return `${header(snap)} · ${stoppedWords(snap)} · ${SAY_CONTINUE}`;
  return "";
}

/** The last finished step, the one in progress, then what comes next, in `slots` rows ("+N more" is the last). */
export function taskWindow(snap: TaskSnapshot, slots = SLOTS): { rows: TaskItem[]; more: number } {
  const items = snap.items.filter((i) => i.status !== "dropped");
  const now = currentItem(snap);
  const before = items.filter((i) => i.status === "done" && (!now || i.n < now.n));
  let head = [...(before.length ? [before[before.length - 1]] : []), ...(now ? [now] : [])];
  if (head.length >= slots) head = head.slice(-Math.max(1, slots));
  const pending = items.filter((i) => i.status === "pending");
  const room = Math.max(0, slots - head.length);
  if (pending.length <= room) return { rows: [...head, ...pending], more: 0 };
  const shown = Math.max(0, room - 1);
  return { rows: [...head, ...pending.slice(0, shown)], more: pending.length - shown };
}

export const MARKS: Record<TaskItem["status"], string> = { done: "✓", in_progress: "◉", pending: "○", dropped: "–" };
export const rowText = (item: TaskItem) =>
  `${item.n} ${oneLine(item.text, 80)}${item.status === "done" && item.unverified ? ` · ${NOT_VERIFIED}` : ""}`;
export const moreText = (more: number) => `+${more} more`;
