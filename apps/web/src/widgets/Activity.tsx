import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { request } from "../projects/model";
import { AgentAvatar } from "../lean/LeanMessage";
import { describeLive } from "../lean/LiveStatus";
import { commandOutput, joinKind, joinedLabel, plainLabel, shortCommand, stepWords } from "../lean/steps";
import type { LeanLiveState, LeanMessageData } from "../lean/types";
import { TraceView, spoken, traceSummary, useTrace } from "./TraceView";
import { UnseenRow, DeliveryRow, useWork, whoWorks, workEnded, workStatus, workTitle, WorkButtons, WorkRecord, type Work } from "./work";
import "./activity.css";

/** One tool run shown in the Activity tab. */
export type ActivityItem = {
  id: string; agent: string; name: string; label: string; doneLabel?: string; summary?: string; where?: string; detail?: string;
  status: "running" | "done" | "failed"; output: string; startedAt: number; durationMs?: number;
  /** Which request of the owner it belongs to, counted from the start of the chat. */
  turn: number;
};

/** The newest finished reply in a chat: the one "Where the time went" explains. */
export function lastReplyId(messages: (LeanMessageData | undefined)[]): string {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i];
    if (message && message.status !== "streaming" && /^msg_[a-f0-9]{12}$/.test(message.messageId)) return message.messageId;
  }
  return "";
}

/** Tool runs from a chat's messages (history + the live reply), oldest first. The owner's own messages have no agent data and start a new turn. */
export function collectActivity(messages: (LeanMessageData | undefined)[]): ActivityItem[] {
  const items: ActivityItem[] = [];
  const seen = new Set<string>();
  let turn = 0;
  for (const message of messages) {
    if (!message) { turn += 1; continue; }
    for (const seg of message.segments) {
      if (seg.kind !== "tool") continue;
      const key = seg.id || `${message.messageId}-${seg.startedAt}-${seg.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      items.push({ id: key, agent: message.agent.name || "Echo", name: seg.name, label: seg.label, doneLabel: seg.doneLabel, summary: seg.summary, where: seg.where,
        detail: seg.detail, status: seg.status, output: seg.output, startedAt: seg.startedAt, durationMs: seg.durationMs, turn });
    }
  }
  return items.sort((a, b) => a.startedAt - b.startedAt);
}

export type StepRow = { key: string; items: ActivityItem[] };
/** Finished reads and edits that follow each other become one row. */
export function stepRows(items: ActivityItem[]): StepRow[] {
  const rows: StepRow[] = [];
  for (const item of items) {
    const last = rows[rows.length - 1]?.items;
    const kind = item.status === "done" ? joinKind(item.name) : "";
    if (kind && last && last[0].status === "done" && joinKind(last[0].name) === kind && last[0].agent === item.agent) last.push(item);
    else rows.push({ key: item.id, items: [item] });
  }
  return rows;
}

const steps = (n: number) => `${n} step${n === 1 ? "" : "s"}`;
/** What a line names, without its verb: "Read src/price.py" is price.py. */
const target = (item: ActivityItem) => stepWords(item).title.replace(/^\S+\s+/, "").split("/").pop() || "";
const TAIL = 12;

function Mark({ status }: { status: ActivityItem["status"] }) {
  return <span className="av-mark" data-status={status} role="img" aria-label={status === "running" ? "Working" : status === "done" ? "Done" : "Failed"}>
    {status === "running" ? <span className="lm-spin" /> : <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {status === "done" ? <path d="M5 12.5l4.5 4.5L19 7.5" /> : <><circle cx="12" cy="12" r="9" /><path d="M12 7.5v5.5M12 16.4v.1" /></>}</svg>}</span>;
}

function Output({ text }: { text: string }) {
  const [all, setAll] = useState(false);
  const lines = text.trimEnd().split("\n");
  const cut = lines.length > TAIL && !all;
  return <><pre className="av-out">{cut ? lines.slice(-TAIL).join("\n") : text.trimEnd()}</pre>
    {lines.length > TAIL ? <button type="button" className="av-link" onClick={() => setAll(value => !value)}>{all ? "Show only the end" : "Show everything it printed"}</button> : null}</>;
}

function Step({ row, showAgent }: { row: StepRow; showAgent: boolean }) {
  const [first] = row.items;
  const many = row.items.length > 1;
  const words = many ? { title: joinedLabel(first.name, row.items.length), detail: [...new Set(row.items.map(target))].join(", ") } : stepWords(first);
  const failed = first.status === "failed";
  // A step that failed shows why, without a click. Closing it by hand counts.
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? failed;
  const ms = row.items.reduce((sum, item) => sum + (item.durationMs || 0), 0);
  const more = many || Boolean(first.output);
  return <li className="av-step" data-status={first.status}>
    <button type="button" className="av-head" aria-expanded={more ? open : undefined} disabled={!more} onClick={() => setChoice(!open)}>
      <Mark status={first.status} />
      <span className="av-text"><strong>{words.title}</strong>{words.detail || showAgent ? <small>{[showAgent ? first.agent : "", words.detail].filter(Boolean).join(" · ")}</small> : null}</span>
      {ms >= 1000 ? <time>{spoken(ms)}</time> : null}
    </button>
    {open && more ? <div className="av-more">{many ? <ul>{row.items.map(item => <li key={item.id}>{stepWords(item).title}{item.summary ? <small> · {item.summary}</small> : null}</li>)}</ul> : <Output text={commandOutput(first.output).text || first.output} />}</div> : null}
  </li>;
}

const FIRST = 14;
function Steps({ items }: { items: ActivityItem[] }) {
  const [all, setAll] = useState(false);
  const rows = stepRows(items);
  const hidden = all ? 0 : Math.max(0, rows.length - FIRST);
  const showAgent = new Set(items.map(item => item.agent)).size > 1;
  return <div className="av-card">{hidden > 1 ? <button type="button" className="av-link is-top" onClick={() => setAll(true)}>Show {hidden} earlier steps</button> : null}
    <ol>{rows.slice(hidden > 1 ? hidden : 0).map(row => <Step key={row.key} row={row} showAgent={showAgent} />)}</ol></div>;
}

function Fold({ title, side, onOpen, children }: { title: string; side?: string; onOpen?(): void; children: React.ReactNode }) {
  return <details className="av-fold" onToggle={event => { if (event.currentTarget === event.target && event.currentTarget.open) onOpen?.(); }}><summary><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="m9 6 6 6-6 6" /></svg>
    <strong>{title}</strong>{side ? <small>{side}</small> : null}</summary><div className="av-folded">{children}</div></details>;
}

type ToolRun = { id: string; tool_name: string; canonical_arguments?: { command?: string } };
/** The commands of this chat exactly as they were run (keys and passwords are removed when they are saved). */
function Commands({ apiBase, sessionId }: { apiBase: string; sessionId: string }) {
  const [state, setState] = useState<{ items: { id: string; command: string }[]; error: string } | null>(null);
  useEffect(() => {
    let live = true;
    request<{ items: ToolRun[] }>(`${apiBase}/tool-runs?session_id=${encodeURIComponent(sessionId)}&limit=200`)
      .then(value => { if (live) setState({ error: "", items: (value.items || []).flatMap(run => run.canonical_arguments?.command ? [{ id: run.id, command: run.canonical_arguments.command }] : []) }); })
      .catch(() => { if (live) setState({ items: [], error: "The commands could not be loaded." }); });
    return () => { live = false; };
  }, [apiBase, sessionId]);
  if (state?.error) return <p role="alert">{state.error}</p>;
  return state?.items.length ? <details className="nw-task"><summary><span><strong>Commands, in full</strong><small>{state.items.length}</small></span></summary>
    {state.items.map(item => <pre className="av-out" key={item.id}>{item.command}</pre>)}</details> : null;
}

type Running = { id: string; command: string; server: boolean; started_at: number; address: string };
function useBackground(apiBase: string, sessionId: string, active: boolean) {
  const [items, setItems] = useState<Running[]>([]);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => { setItems([]); setError(""); }, [sessionId]);
  useEffect(() => {
    if (!active || !sessionId) return;
    let live = true;
    const read = () => { if (!document.hidden) void request<{ items: Running[] }>(`${apiBase}/lean/background?session_id=${encodeURIComponent(sessionId)}`).then(value => { if (live) setItems(value.items || []); }).catch(() => {}); };
    read();
    const timer = window.setInterval(read, 5000);
    return () => { live = false; window.clearInterval(timer); };
  }, [apiBase, sessionId, active, tick]);
  const stop = async (id: string) => {
    setError("");
    try { await request(`${apiBase}/lean/background/${encodeURIComponent(id)}/stop?session_id=${encodeURIComponent(sessionId)}`, {}); }
    catch (err) { setError(err instanceof Error ? err.message : "It could not be stopped."); }
    setTick(value => value + 1);
  };
  return { items, error, stop };
}

/** The question itself is answered in the chat, and only there. */
const showQuestion = () => {
  const card = document.querySelector<HTMLElement>(".lm-pending-interactions, .lm-approval:not(.is-done)");
  card?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  (card?.querySelector<HTMLElement>(".lm-approval :is(button, input, textarea)") || card?.querySelector<HTMLElement>("button, input, textarea"))?.focus({ preventScroll: true });
};

function Now({ live, title, step, task, busy, act, onStop }: { live: LeanLiveState; title: string; step?: ActivityItem; task?: Work; busy: boolean; act: ReturnType<typeof useWork>["act"]; onStop(): void }) {
  const [, tick] = useState(0);
  useEffect(() => { const timer = window.setInterval(() => tick(value => value + 1), 1000); return () => window.clearInterval(timer); }, []);
  const { agents, activity: said, needsOk } = describeLive(live);
  const activity = step ? said.replace(plainLabel(step), () => stepWords(step).title) : said;
  const names = agents.map(agent => agent.name || "Echo").filter(name => !activity.includes(name));
  return <section className="av-card av-now" data-waits={needsOk || undefined} aria-label="Now">
    {agents[0] ? <AgentAvatar id={agents[0].id} name={agents[0].name} initials={agents[0].initials} size={36} /> : null}
    <span className="av-text"><strong>{activity.replace(/`/g, "")}</strong><small>{[names.join(", ") || title, `${spoken(Date.now() - live.startedAt)} so far`].filter(Boolean).join(" · ")}</small></span>
    {needsOk ? <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={showQuestion}>Show me</button>
      : task?.status === "running" ? <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act(`/lean/work/${encodeURIComponent(task.id)}`, { action: "paused", revision: task.revision, session_id: task.session_id })}>Pause</button> : null}
    <button type="button" className="es-btn es-btn-sm" onClick={onStop}>Stop</button>
  </section>;
}

export type ActivityContext = { live: LeanLiveState | null; title: string; people: { id: string; name: string }[]; assistant: string; onStop(): void; onChanged(): void; onOpenAddress(url: string): void };

export function ActivityView({ items, active, apiBase, sessionId, replyId, context }: { items: ActivityItem[]; active: boolean; apiBase: string; sessionId: string; replyId: string; context: ActivityContext }) {
  const { live, people, assistant } = context;
  const { data, error, busy, act } = useWork(apiBase, sessionId, active);
  const background = useBackground(apiBase, sessionId, active);
  const trace = useTrace(apiBase, sessionId, active ? replyId : "");
  const scroller = useRef<HTMLDivElement>(null);
  const atEnd = useRef(false);
  const [details, setDetails] = useState(false);
  // Reading further up stays where it is; only someone who is at the end follows new steps.
  useLayoutEffect(() => { const el = scroller.current; if (el && live && active && atEnd.current) el.scrollTop = el.scrollHeight; }, [items, live, active]);

  const newest = items.length ? items[items.length - 1].turn : 0;
  const latest = items.filter(item => item.turn === newest);
  const earlier = [...new Set(items.filter(item => item.turn !== newest).map(item => item.turn))].reverse();
  const works = (data?.works || []).slice().reverse();
  const waiting = live ? [] : works.filter(work => !workEnded(work) && work.status !== "running");
  const trouble = (data?.deliveries || []).filter(item => ["failed", "unknown"].includes(item.status));
  const unseen = (data?.unseen || []).filter(item => works.some(work => work.id === item.work_id));   // the server lists every chat's
  const nothing = !items.length && !live && !waiting.length && !background.items.length && !unseen.length && !trouble.length;
  return <div className="av native-work" ref={scroller} onScroll={event => { const el = event.currentTarget; atEnd.current = el.scrollTop > 0 && el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
    {error ? <p role="alert">{error}</p> : null}
    {live ? <Now live={live} title={context.title} step={latest.filter(item => item.status === "running").pop()} task={works.find(work => work.status === "running")} busy={busy} act={act} onStop={context.onStop} /> : null}
    {waiting.map(work => <section className="av-card av-task" key={work.id} aria-label={workStatus(work.status)}><span className="av-text"><strong>{workStatus(work.status)}</strong><small>{workTitle(work)}</small></span>
      {["waiting_approval", "waiting_input"].includes(work.status) ? <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={showQuestion}>Show me</button> : null}
      <WorkButtons work={work} people={people} busy={busy} act={act} onDone={context.onChanged} /></section>)}
    {nothing ? <p className="av-empty">Nothing yet. When an agent works in this chat, you see here what it does.</p> : null}
    {latest.length ? <><div className="av-title"><h3>What happened</h3><small>{steps(latest.length)}</small></div><Steps key={newest} items={latest} /></> : null}
    {background.items.length || unseen.length ? <><div className="av-title"><h3>{background.items.length ? "Still running in the background" : "In the background"}</h3></div><div className="av-card">
      {background.error ? <p role="alert">{background.error}</p> : null}
      <ul>{background.items.map(item => <li className="av-run" key={item.id}><span className="av-text"><strong>{item.address ? "A preview" : "A command"}</strong><small title={item.command}>Started {spoken(Date.now() - item.started_at * 1000)} ago · {shortCommand(item.command)}</small></span>
        {item.address ? <button type="button" className="es-btn es-btn-sm" onClick={() => context.onOpenAddress(item.address)}>Open</button> : null}
        <button type="button" className="es-btn es-btn-sm" onClick={() => void background.stop(item.id)} aria-label={`Stop ${item.command}`}>Stop</button></li>)}
      {unseen.map(item => <UnseenRow key={item.id} item={item} assistant={assistant} busy={busy} act={act} />)}</ul></div></> : null}
    {trouble.length ? <><div className="av-title"><h3>Messages that were not sent</h3></div><div className="av-card">{trouble.map(item => <DeliveryRow key={item.id} item={item} people={people} busy={busy} act={act} />)}</div></> : null}
    {!nothing ? <div className="av-folds">
      {earlier.length ? <Fold title="Earlier in this chat" side={steps(items.length - latest.length)}>{earlier.map(turn => <Steps key={turn} items={items.filter(item => item.turn === turn)} />)}</Fold> : null}
      <Fold title="Where the time went" side={trace.id === replyId ? traceSummary(trace.record) : ""}><TraceView state={trace} messageId={replyId} /></Fold>
      {works.length || items.length ? <Fold title="Technical details" onOpen={() => setDetails(true)}>{details ? <Commands key={sessionId} apiBase={apiBase} sessionId={sessionId} /> : null}{works.map(work => <details className="nw-task" key={work.id}><summary><span><strong>{workTitle(work)}</strong><small>{whoWorks(work.agent_id, people, assistant)} · {workStatus(work.status).toLowerCase()}</small></span></summary><WorkRecord work={work} people={people} /></details>)}</Fold> : null}
    </div> : null}
  </div>;
}
