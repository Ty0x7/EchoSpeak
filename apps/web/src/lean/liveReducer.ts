import { acceptTasks, endLine } from "./tasks";
import type { LeanEvent, LeanLiveState, LeanMessageData, LeanSegment, WorkersState } from "./types";

/** Event types produced by the lean runtime. Anything else is legacy. */
export const LEAN_EVENT_TYPES = new Set([
  "session_wait",
  "run_start",
  "routing",
  "agent_start",
  "step_start",
  "reasoning_delta",
  "agent_token",
  "text_replace",
  "answer_note",
  "answer_continue",
  "tool_start",
  "tool_end",
  "tool_progress",
  "approval_request",
  "approval_resolved",
  "agent_done",
  "delegation",
  "token_usage",
  "memory_saved",
  "context_compacted",
  "context_trimmed",
  "run_outcome",
  "job_continue",
  "task_board",
  "task_list",
  "claim_unverified",
  "security_note",
  "approval_held",
  "auto_approved",
  "fail_streak",
  "steer_applied",
  "tool_state",
]);

const COMPACTED_NOTE = "Earlier steps summarized to fit the context window";

/** "Context 98% → 68%: trimmed to fit", from the event's numbers when it has no text of its own. */
function trimmedLine(evt: LeanEvent): string {
  const window = Number(evt.window || 0);
  const pct = (tokens: unknown) => (window > 0 ? Math.round((100 * Number(tokens || 0)) / window) : 0);
  return `Context ${pct(evt.before)}% → ${pct(evt.after)}%: trimmed to fit`;
}

/** Only numeric facts (results, pages, products) are kept from a step's meta. */
function numericMeta(raw: unknown): Record<string, number> | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof value === "number" && Number.isFinite(value)) out[key] = value;
  }
  return Object.keys(out).length ? out : undefined;
}

export function isLeanEvent(evt: LeanEvent): boolean {
  if (evt.type === "final") return evt.runtime === "lean";
  if (["session_wait", "run_start", "routing", "delegation", "run_outcome", "job_continue", "task_board", "task_list"].includes(evt.type)) return true;
  return Boolean(evt.message_id) && LEAN_EVENT_TYPES.has(evt.type);
}

export const emptyLive = (requestId = ""): LeanLiveState => ({
  requestId,
  startedAt: Date.now(),
  executionId: "",
  routing: false,
  order: [],
  messages: {},
});

const nowMs = (evt: LeanEvent) => (evt.at ? Math.round(evt.at * 1000) : Date.now());

function closeThinking(segments: LeanSegment[], at: number): LeanSegment[] {
  return segments.map((seg) =>
    seg.kind === "thinking" && !seg.endedAt ? { ...seg, endedAt: at } : seg
  );
}

function appendText(segments: LeanSegment[], kind: "thinking" | "text", step: number, text: string, at: number): LeanSegment[] {
  const last = segments[segments.length - 1];
  if (last && last.kind === kind && last.step === step) {
    const next = [...segments];
    next[next.length - 1] = { ...last, text: last.text + text } as LeanSegment;
    return next;
  }
  const base = kind === "text" ? closeThinking(segments, at) : segments;
  const seg: LeanSegment =
    kind === "thinking" ? { kind, step, text, startedAt: at } : { kind, step, text };
  return [...base, seg];
}

function patchMessage(state: LeanLiveState, id: string, fn: (msg: LeanMessageData) => LeanMessageData): LeanLiveState {
  const msg = state.messages[id];
  if (!msg) return state;
  return { ...state, messages: { ...state.messages, [id]: fn(msg) } };
}

export function leanReducer(state: LeanLiveState, evt: LeanEvent): LeanLiveState {
  const at = nowMs(evt);
  const id = String(evt.message_id || "");
  switch (evt.type) {
    case "session_wait":
      return { ...state, waiting: true };
    case "run_start":
      return { ...state, waiting: false, executionId: String(evt.execution_id || ""), autonomous: Boolean(evt.autonomous) };
    case "routing":
      return { ...state, routing: true };
    case "run_outcome": {
      // The job's ending belongs under the last message of the run.
      const last = state.order[state.order.length - 1];
      if (!last) return state;
      const outcome = {
        status: evt.status === "stopped" ? ("stopped" as const) : ("done" as const),
        summary: evt.summary ? String(evt.summary) : undefined,
        reason: evt.reason ? String(evt.reason) : undefined,
      };
      return patchMessage(state, last, (m) => ({ ...m, outcome }));
    }
    case "job_continue": {
      const last = state.order[state.order.length - 1];
      if (!last) return state;
      const note = `Not done yet: ${String(evt.reason || "work remains")}. ${String(evt.agent || "An agent")} continues.`;
      return patchMessage(state, last, (m) => ({ ...m, segments: [...m.segments, { kind: "note", step: 0, text: note, at }] }));
    }
    case "task_list": {
      // The agent's checklist: whole snapshots, the newest revision wins (tasks.ts). Its end is one line under the
      // run's last message, once per list and ending.
      const kept = acceptTasks(state.tasks, evt);
      if (!kept || kept === state.tasks) return state;
      const fresh = !state.tasks || state.tasks.list_id !== kept.list_id;
      let next: LeanLiveState = { ...state, tasks: kept, tasksSince: fresh ? at : state.tasksSince };
      const line = endLine(kept);
      const last = state.order[state.order.length - 1];
      const endKey = `${kept.list_id}:${kept.state}`;
      if (line && last && !(state.tasksEnded ?? []).includes(endKey)) {
        next = { ...next, tasksEnded: [...(state.tasksEnded ?? []), endKey] };
        next = patchMessage(next, last, (m) => ({ ...m, segments: [...m.segments, { kind: "note", step: 0, text: line, at }] }));
      }
      return next;
    }
    case "task_board": {
      // The lead's plan, as owned tasks, under the message that made it.
      const last = state.order[state.order.length - 1];
      const tasks = Array.isArray(evt.tasks) ? evt.tasks : [];
      if (!last || !tasks.length) return state;
      const note = "Plan: " + tasks.map((t: any) => `${String(t.owner || "?")} → ${String(t.task || "")}`).join(" · ");
      return patchMessage(state, last, (m) => ({ ...m, segments: [...m.segments, { kind: "note", step: 0, text: note, at }] }));
    }
    case "agent_start": {
      const agent = evt.agent || { id: evt.agent_id, name: evt.agent_id };
      const msg: LeanMessageData = {
        messageId: id,
        agent: { id: String(agent.id || ""), name: String(agent.name || ""), title: agent.title, initials: agent.initials, provider: agent.provider },
        // Smart model choice says which model it used and why (backend: agent/learning/routing.py).
        segments: evt.model_route ? [{ kind: "note" as const, step: 0, text: String(evt.model_route) }] : [],
        status: "streaming",
        text: "",
        startedAt: at,
        delegatedBy: evt.delegated_by?.name ? String(evt.delegated_by.name) : undefined,
        role: evt.role ? String(evt.role) : undefined,
      };
      return { ...state, routing: false, order: [...state.order.filter((x) => x !== id), id], messages: { ...state.messages, [id]: msg } };
    }
    case "reasoning_delta":
      return patchMessage(state, id, (m) => ({ ...m, segments: appendText(m.segments, "thinking", Number(evt.step || 0), String(evt.text || ""), at) }));
    case "agent_token":
      return patchMessage(state, id, (m) => ({ ...m, segments: appendText(m.segments, "text", Number(evt.step || 0), String(evt.data || ""), at) }));
    case "text_replace":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: m.segments.map((s) => (s.kind === "text" && s.step === Number(evt.step) ? { ...s, text: String(evt.text || "") } : s)),
      }));
    case "security_note":
      // The quarantined reader found instructions aimed at an AI in outside content.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text: String(evt.note || "Outside content contained instructions; they were left out."), at }],
      }));
    case "answer_note":
      // The answer was checked once it was written (unverified links, figures not in the sources): a note
      // under it, never a rewrite.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text: String(evt.note || ""), at }],
      }));
    case "claim_unverified":
      // The agent kept claiming something no tool did: say so under its message.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text: String(evt.note || "Not verified."), at }],
      }));
    case "tool_start":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [
          ...closeThinking(m.segments, at),
          {
            kind: "tool",
            step: Number(evt.step || 0),
            id: String(evt.id || ""),
            name: String(evt.name || "tool"),
            label: String(evt.label || evt.name || "tool"),
            status: "running",
            output: "",
            startedAt: at,
          },
        ],
      }));
    case "tool_state":
      // Structured live state under a tool's row (research workers); kept after the tool ends.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: m.segments.map((s) =>
          s.kind === "tool" && s.id === evt.id && evt.state && typeof evt.state === "object" ? { ...s, state: evt.state as WorkersState } : s
        ),
      }));
    case "tool_progress":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: m.segments.map((s) =>
          s.kind === "tool" && s.id === evt.id && s.status === "running" ? { ...s, detail: String(evt.text || "") } : s
        ),
      }));
    case "tool_end":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: m.segments.map((s) =>
          s.kind === "tool" && s.id === evt.id
            ? {
                ...s,
                status: evt.ok ? "done" : "failed",
                output: String(evt.output || ""),
                durationMs: Number(evt.duration_ms || 0),
                widgets: Array.isArray(evt.widgets) && evt.widgets.length ? evt.widgets : undefined,
                detail: undefined,
                doneLabel: evt.done_label ? String(evt.done_label) : undefined,
                summary: evt.summary ? String(evt.summary) : undefined,
                where: evt.where ? String(evt.where) : undefined,
                meta: numericMeta(evt.meta),
              }
            : s
        ),
      }));
    case "approval_request": {
      const approvalId = String(evt.id || "");
      if (!approvalId || state.messages[id]?.segments.some(s => s.kind === "approval" && s.id === approvalId)) return state;
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [
          ...closeThinking(m.segments, at),
          {
            kind: "approval",
            step: Number(evt.step || 0),
            id: approvalId,
            toolCallId: String(evt.tool_call_id || ""),
            tool: String(evt.tool || ""),
            summary: String(evt.summary || ""),
            args: evt.args && typeof evt.args === "object" ? (evt.args as Record<string, unknown>) : undefined,
            reason: String(evt.reason || ""),
            decision: "",
            ...(evt.grantable === false ? { grantable: false } : {}),
            ...(evt.persistable ? { persistable: true, scopeLabel: String(evt.scope_label || "") } : {}),
            ...questionFields(evt),
          },
        ],
      }));
    }
    case "approval_held":
      // Autonomous mode held this for the owner instead of waiting; the run carried on.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [
          ...closeThinking(m.segments, at),
          {
            kind: "approval",
            step: Number(evt.step || 0),
            id: `held_${String(evt.tool_call_id || at)}`,
            toolCallId: String(evt.tool_call_id || ""),
            tool: String(evt.tool || ""),
            summary: String(evt.summary || ""),
            reason: String(evt.reason || ""),
            decision: "held",
          },
        ],
      }));
    case "steer_applied":
      // The user's words, joined to this run at a safe checkpoint.
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...closeThinking(m.segments, at), { kind: "note", step: Number(evt.step || 0), text: `You added: ${String(evt.text || "")}`, at }],
      }));
    case "auto_approved":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text: String(evt.note || "Allowed automatically"), at }],
      }));
    case "context_compacted":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: [...m.segments, { kind: "note", step: 0, text: COMPACTED_NOTE, at }],
      }));
    case "context_trimmed": {
      // Card H3: say when the prompt was trimmed or summarized, with the meter before and after. A summary's
      // context_compacted note just before gets the numbers instead of a second line. Trims keep one line per turn:
      // a later trim updates the turn's trim line ("Context kept under 16K: trimmed 9 times this turn (now 68%)").
      const text = String(evt.text || "") || trimmedLine(evt);
      return patchMessage(state, id, (m) => {
        const last = m.segments[m.segments.length - 1];
        if (evt.kind === "summary" && last && last.kind === "note" && last.text === COMPACTED_NOTE) {
          return { ...m, segments: [...m.segments.slice(0, -1), { ...last, text, at }] };
        }
        if (evt.kind !== "summary") {
          const index = m.segments.findIndex((s) => s.kind === "note" && s.line === "trim");
          if (index >= 0) {
            return { ...m, segments: m.segments.map((s, i) => (i === index ? { ...s, text } : s)) };
          }
          return { ...m, segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text, at, line: "trim" }] };
        }
        return { ...m, segments: [...m.segments, { kind: "note", step: Number(evt.step || 0), text, at }] };
      });
    }
    case "approval_resolved":
      return patchMessage(state, id, (m) => ({
        ...m,
        segments: m.segments.map((s) =>
          s.kind === "approval" && s.id === evt.id ? { ...s, decision: evt.decision, ...(evt.answer ? { answer: String(evt.answer) } : {}) } : s
        ),
      }));
    case "agent_done":
      // A continuation after a handoff that had nothing to add: drop it.
      if (evt.empty && state.messages[id]) {
        const { [id]: _dropped, ...rest } = state.messages;
        return { ...state, order: state.order.filter((x) => x !== id), messages: rest };
      }
      // A run the owner stopped is not a failure (the outcome says "Stopped"); only real errors fail.
      const stoppedByOwner = ["cancelled", "canceled"].includes(String(evt.error || "").trim().toLowerCase());
      return patchMessage(state, id, (m) => ({
        ...m,
        status: evt.success === false && evt.error && !stoppedByOwner ? "failed" : "done",
        text: String(evt.text || ""),
        stopReason: evt.stop_reason ? String(evt.stop_reason) : undefined,
        endedAt: at,
        segments: closeThinking(m.segments, at).map((s) =>
          s.kind === "tool" && s.status === "running" ? { ...s, status: "failed" } : s
        ),
      }));
    default:
      return state;
  }
}

/** Rebuild a message from the timeline persisted with the assistant item. */
export function messageFromTimeline(args: {
  messageId: string;
  agentId: string;
  agentName: string;
  initials?: string;
  title?: string;
  provider?: string;
  text: string;
  timeline: any[];
  at: number;
  success?: boolean;
  delegatedBy?: string;
  role?: string;
  stopReason?: string;
}): LeanMessageData {
  const segments: LeanSegment[] = [];
  for (const row of args.timeline || []) {
    const step = Number(row?.step || 0);
    const startedAt = Math.round(Number(row?.at || 0) * 1000) || args.at;
    if (row?.kind === "thinking") {
      const endedAt = Math.round(Number(row.ended_at || 0) * 1000) || startedAt;
      segments.push({ kind: "thinking", step, text: String(row.text || ""), startedAt, endedAt });
    }
    else if (row?.kind === "text") segments.push({ kind: "text", step, text: String(row.text || "") });
    else if (row?.kind === "note") segments.push({ kind: "note", step, text: String(row.text || "") });
    else if (row?.kind === "steer") segments.push({ kind: "note", step, text: `You added: ${String(row.text || "")}` });
    else if (row?.kind === "tool")
      segments.push({
        kind: "tool",
        step,
        id: String(row.id || ""),
        name: String(row.name || "tool"),
        label: String(row.label || row.name || "tool"),
        status: row.status === "running" ? "failed" : row.status === "failed" ? "failed" : "done",
        output: String(row.output || ""),
        durationMs: Number(row.duration_ms || 0),
        startedAt,
        widgets: Array.isArray(row.widgets) && row.widgets.length ? row.widgets : undefined,
        doneLabel: row.done_label ? String(row.done_label) : undefined,
        summary: row.summary ? String(row.summary) : undefined,
        where: row.where ? String(row.where) : undefined,
        meta: numericMeta(row.meta),
        ...(row.state && typeof row.state === "object" && row.state.kind === "workers" ? { state: row.state as WorkersState } : {}),
      });
    else if (row?.kind === "approval")
      segments.push({
        kind: "approval",
        step,
        id: String(row.id || ""),
        tool: String(row.tool || ""),
        summary: String(row.summary || ""),
        reason: String(row.reason || ""),
        decision: row.decision || "deny",
        ...questionFields(row),
      });
  }
  // Thinking durations: end at the next segment's start when known.
  for (let i = 0; i < segments.length; i += 1) {
    const seg = segments[i];
    if (seg.kind !== "thinking") continue;
    const next = segments.slice(i + 1).find((s) => s.kind === "tool") as Extract<LeanSegment, { kind: "tool" }> | undefined;
    if (next && next.startedAt > seg.startedAt) seg.endedAt = next.startedAt;
  }
  if (!segments.some((s) => s.kind === "text") && args.text) segments.push({ kind: "text", step: 0, text: args.text });
  return {
    messageId: args.messageId,
    agent: { id: args.agentId, name: args.agentName || "Echo", initials: args.initials, title: args.title, provider: args.provider },
    segments,
    status: args.success === false ? "failed" : "done",
    text: args.text,
    startedAt: args.at,
    endedAt: args.at,
    delegatedBy: args.delegatedBy || undefined,
    role: args.role || undefined,
    stopReason: args.stopReason || undefined,
  };
}

/** ask_user questions travel as approvals with a question, choices and (once answered) the answer. */
function questionFields(src: Record<string, any>): { question?: string; options?: string[]; allowOther?: boolean; answer?: string } {
  if (src?.kind !== "question" && !src?.question) return {};
  return {
    question: String(src.question || src.summary || ""),
    options: Array.isArray(src.options) ? src.options.map((o: unknown) => String(o)) : [],
    allowOther: Boolean(src.allow_other),
    ...(src.answer ? { answer: String(src.answer) } : {}),
  };
}
