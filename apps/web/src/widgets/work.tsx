import React, { useCallback, useEffect, useRef, useState } from "react";
import { creationRequest } from "../creations/api";
import { shortCommand } from "../lean/steps";
import "./workPanel.css";
import "./activity.css";

export type Work = { unclear?: string; id: string; agent_id: string; objective: string; status: string; revision: number; verification: string; result: string; tokens: number;
  budget: { tokens: number }; parent_id: string; evidence: unknown[]; session_id: string; updated_at?: number; plan?: { task: string; owner: string; status: string }[] };
type Proposal = { id: string; kind: string; proposed_by: string; revision: number; payload: Record<string, unknown> };
type Responsibility = { id: string; agent_id: string; objective: string; status: string; trigger: string; next_wake: string | null };
export type Delivery = { id: string; channel: string; agent_id: string; status: string; error?: string };
export type Unseen = { id: string; command: string; work_id?: string };
export type WorkState = { works: Work[]; proposals: Proposal[]; responsibilities: Responsibility[]; deliveries: Delivery[];
  unseen?: Unseen[]; checked?: { id: string; command: string; reason: string }[] };
type Person = { id: string; name: string };

const STATUS: Record<string, string> = {
  ready: "Ready to go on", running: "Working", paused: "Paused", interrupted: "Stopped by a restart", blocked: "Stuck",
  waiting_input: "Waits for your answer", waiting_approval: "Waits for your approval", waiting_dependency: "Waits for another task",
  unknown: "Not sure how it ended", completed: "Done", failed: "Did not finish", cancelled: "Cancelled",
};
export const workStatus = (status: string) => STATUS[status] || status.replace(/_/g, " ");
export const workEnded = (work: Work) => ["completed", "failed", "cancelled"].includes(work.status);
export const workTitle = (work: Work) => work.objective.replace(/^This is an automated run[^\n]*\n\n/, "").slice(0, 100);
/** "code" and "chat" are how the assistant itself is saved, not names. ``assistant`` is who answers in that chat. */
export const whoWorks = (id: string, people: Person[], assistant = "Echo") =>
  people.find(person => person.id === id)?.name || (["code", "chat", "echo"].includes(id) ? assistant : id.startsWith("worker:") ? "A helper" : id);

/** What the agents have on record: one chat's when ``sessionId`` is set, otherwise everything. Read again while it is on screen. */
export function useWork(apiBase: string, sessionId: string, active: boolean) {
  const [data, setData] = useState<WorkState | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const here = useRef(sessionId);
  here.current = sessionId;
  const load = useCallback(async () => {
    const value: WorkState = await creationRequest(apiBase, `/lean/work${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`);
    if (here.current === sessionId) setData(value);
  }, [apiBase, sessionId]);
  useEffect(() => { setData(null); setError(""); }, [sessionId]);
  useEffect(() => {
    if (!active) return;
    let live = true;
    const read = () => { if (!document.hidden) void load().catch(err => { if (live) setError(err instanceof Error ? err.message : String(err)); }); };
    read();
    const timer = window.setInterval(read, 5000);
    return () => { live = false; window.clearInterval(timer); };
  }, [load, active]);
  const act = async (path: string, body: unknown = {}) => {
    setBusy(true); setError("");
    try { await creationRequest(apiBase, path, "POST", body); window.dispatchEvent(new Event("echospeak:agents-changed")); await load(); return true; }
    catch (err) { setError(err instanceof Error ? err.message : String(err)); return false; }
    finally { setBusy(false); }
  };
  return { data, error, busy, act };
}
type Act = ReturnType<typeof useWork>["act"];

/** The buttons a task still allows. */
export function WorkButtons({ work, people, busy, act, onDone }: { work: Work; people: Person[]; busy: boolean; act: Act; onDone?(): void }) {
  const [note, setNote] = useState("");
  const [owner, setOwner] = useState("");
  const send = (action: string) => void act(`/lean/work/${encodeURIComponent(work.id)}`, { action, revision: work.revision, session_id: work.session_id, reconciliation: note, agent_id: owner }).then(() => onDone?.());
  if (workEnded(work)) return null;
  const unsure = work.status === "unknown";
  const asks = work.status === "waiting_input";
  const goesOn = ["ready", "paused", "interrupted", "blocked", "waiting_input", "waiting_dependency", "unknown"].includes(work.status);
  return <>
    {unsure ? <label className="nw-note">Did this work? {work.unclear || "Look at the file or message first."}<textarea placeholder="Write what you found. For example: it was sent." value={note} onChange={event => setNote(event.target.value)} /></label> : null}
    <div className="nw-actions">
      {goesOn ? <button type="button" className={`es-btn es-btn-sm${asks ? "" : " es-btn-primary"}`} disabled={busy || (unsure && !note.trim())} onClick={() => send("resume")}>{unsure ? "Save and continue" : asks ? "Continue without an answer" : "Continue"}</button> : null}
      {work.status === "running" ? <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => send("paused")}>Pause</button> : null}
      <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => send("cancelled")}>Cancel the task</button>
      {["ready", "paused", "interrupted", "blocked"].includes(work.status) && people.length > 1 ? <details className="nw-hand"><summary>Hand over</summary><div>
        <select aria-label="Who takes over" value={owner} onChange={event => setOwner(event.target.value)}><option value="">Choose an agent…</option>
          {people.filter(person => person.id !== work.agent_id).map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select>
        <button type="button" className="es-btn es-btn-sm" disabled={busy || !owner} onClick={() => send("transfer")}>Hand over</button></div></details> : null}
    </div>
  </>;
}

/** Everything that is saved about a task, for who wants to look closer. */
export function WorkRecord({ work, people }: { work: Work; people: Person[] }) {
  return <div className="nw-record">
    <dl><dt>Task</dt><dd>{work.id}</dd>{work.parent_id ? <><dt>Helps with</dt><dd>{work.parent_id}</dd></> : null}
      <dt>Checked</dt><dd>{work.verification}</dd><dt>Tokens</dt><dd>{work.tokens.toLocaleString()}{work.budget.tokens ? ` of ${work.budget.tokens.toLocaleString()}` : ""}</dd></dl>
    {work.plan?.length ? <ol>{work.plan.map((step, index) => <li key={index}>{step.task}<small>{whoWorks(step.owner, people)} · {workStatus(step.status).toLowerCase()}</small></li>)}</ol> : null}
    {work.result ? <p className="nw-result">{work.result}</p> : null}
    {work.evidence?.length ? <details><summary>Evidence</summary><pre>{JSON.stringify(work.evidence, null, 2)}</pre></details> : null}
  </div>;
}

export function DeliveryRow({ item, people, busy, act }: { item: Delivery; people: Person[]; busy: boolean; act: Act }) {
  const [note, setNote] = useState("");
  const path = `/lean/deliveries/${encodeURIComponent(item.id)}`;
  const state = item.status === "failed" ? "could not be sent" : item.status === "unknown" ? "may not have arrived" : item.status.replace(/_/g, " ");
  return <div className="nw-row"><p><strong>A message from {whoWorks(item.agent_id, people)} to {item.channel}</strong><small>{state}{item.error ? `: ${item.error}` : ""}</small></p>
    {item.status === "failed" ? <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act(`${path}/retry`)}>Try again</button> : null}
    {item.status === "unknown" ? <div className="nw-unsure"><label className="nw-note">Look there first. What did you find?<textarea value={note} onChange={event => setNote(event.target.value)} /></label>
      <div className="nw-actions"><button type="button" className="es-btn es-btn-sm" disabled={busy || !note.trim()} onClick={() => void act(`${path}/reconcile`, { action: "confirmed", reconciliation: note })}>It arrived</button>
        <button type="button" className="es-btn es-btn-sm" disabled={busy || !note.trim()} onClick={() => void act(`${path}/reconcile`, { action: "failed", reconciliation: note })}>It is not there, allow a new try</button></div></div> : null}
  </div>;
}

export function UnseenRow({ item, assistant, busy, act }: { item: Unseen; assistant: string; busy: boolean; act: Act }) {
  return <li className="av-run"><span className="av-text"><strong>A command ended unseen</strong><small className="is-long" title={item.command}>{shortCommand(item.command)} ended while EchoSpeak restarted. {assistant} is reminded until it is checked.</small></span>
    <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act(`/lean/actions/${encodeURIComponent(item.id)}/dismiss-recheck`)}>I checked it</button></li>;
}

/** On the Agents page: every task, across all chats. Finished ones are folded. */
export function AllTasks({ apiBase, people, chatName, onOpenChat }: { apiBase: string; people: Person[]; chatName(id: string): string; onOpenChat(id: string): void }) {
  const { data, error, busy, act } = useWork(apiBase, "", true);
  const works = (data?.works || []).slice().reverse();
  const open = works.filter(work => !workEnded(work));
  const ended = works.filter(workEnded).slice(0, 50);
  const unseen = data?.unseen || [];
  const checked = data?.checked || [];
  if (!works.length && !unseen.length && !error) return null;
  const row = (work: Work) => <details className="nw-task" key={work.id}><summary><span><strong>{workTitle(work)}</strong>
      <small>{[whoWorks(work.agent_id, people), workStatus(work.status).toLowerCase(), chatName(work.session_id)].filter(Boolean).join(" · ")}</small></span></summary>
    <WorkButtons work={work} people={people} busy={busy} act={act} />
    {work.session_id && chatName(work.session_id) ? <button type="button" className="es-btn es-btn-sm" onClick={() => onOpenChat(work.session_id)}>Open the chat</button> : null}
    <WorkRecord work={work} people={people} /></details>;
  return <section className="ap-section native-work" aria-label="Tasks"><h2>Tasks</h2>{error ? <p role="alert">{error}</p> : null}
    <div className="ap-list">{open.length ? open.map(row) : <p className="nw-muted">Nothing open right now.</p>}
      {ended.length ? <details className="nw-ended"><summary>Finished tasks ({ended.length})</summary>{ended.map(row)}</details> : null}
      {unseen.length ? <ul className="nw-unseen">{unseen.map(item => <UnseenRow key={item.id} item={item} assistant="Echo" busy={busy} act={act} />)}</ul> : null}
      {checked.length ? <details className="nw-ended"><summary>Commands Echo checked itself ({checked.length})</summary>{checked.map(item => <p className="nw-muted" key={item.id}>{item.command}: {item.reason}</p>)}</details> : null}</div></section>;
}

/** On the Routines page: what agents suggest, what they keep doing, and messages that were not sent. */
export function RoutineExtras({ apiBase, people }: { apiBase: string; people: Person[] }) {
  const { data, error, busy, act } = useWork(apiBase, "", true);
  if (!data) return error ? <p role="alert">{error}</p> : null;
  const trouble = data.deliveries.filter(item => ["failed", "unknown"].includes(item.status));
  const sent = data.deliveries.filter(item => !trouble.includes(item)).slice(-20).reverse();
  const value = (entry: unknown) => Array.isArray(entry) ? entry.join(", ") : typeof entry === "object" && entry ? Object.entries(entry).map(([key, part]) => `${key}: ${part}`).join(" · ") : String(entry);
  return <div className="native-work nw-page">
    {error ? <p role="alert">{error}</p> : null}
    {trouble.length ? <section aria-label="Messages that were not sent"><h2>Messages that were not sent</h2>{trouble.map(item => <DeliveryRow key={item.id} item={item} people={people} busy={busy} act={act} />)}</section> : null}
    {data.proposals.length ? <section aria-label="Suggestions from agents"><h2>Suggestions from agents</h2>{data.proposals.map(item => <div className="nw-row is-tall" key={item.id}>
      <p><strong>{whoWorks(item.proposed_by, people)} suggests: {item.kind.replace(/_/g, " ")}</strong><small>Read what it may use before you accept. It starts as shown here.</small></p>
      <dl>{Object.entries(item.payload).map(([key, entry]) => <React.Fragment key={key}><dt>{key.replace(/_/g, " ")}</dt><dd>{value(entry)}</dd></React.Fragment>)}</dl>
      <div className="nw-actions"><button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy} onClick={() => void act(`/lean/agent-proposals/${item.id}`, { action: "accept", revision: item.revision })}>Accept</button>
        <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act(`/lean/agent-proposals/${item.id}`, { action: "decline", revision: item.revision })}>Decline</button></div></div>)}</section> : null}
    {data.responsibilities.length ? <section aria-label="Ongoing responsibilities"><h2>Ongoing responsibilities</h2>{data.responsibilities.map(item => <div className="nw-row" key={item.id}>
      <p><strong>{item.objective}</strong><small>{whoWorks(item.agent_id, people)} · {item.status === "active" ? "on" : item.status} · {item.next_wake ? `next ${new Date(item.next_wake).toLocaleString()}` : item.trigger === "event" ? "starts when something happens" : "no time set"}</small></p>
      <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act(`/lean/responsibilities/${item.id}`, { action: item.status === "active" ? "pause" : "resume" })}>{item.status === "active" ? "Pause" : "Continue"}</button></div>)}</section> : null}
    {sent.length ? <details><summary>Messages sent lately ({sent.length})</summary>{sent.map(item => <DeliveryRow key={item.id} item={item} people={people} busy={busy} act={act} />)}</details> : null}
  </div>;
}
