/** The Board tab: posts agents leave for each other in this project or group, and the owner's answers (agent/lean/board.py). */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { creationRequest } from "../creations/api";
import { AgentAvatar } from "../lean/LeanMessage";
import { openExternal } from "./env";
import "./activity.css";
import "./board.css";

type Answer = { author: string; author_id: string; yours?: boolean; text: string; outside: boolean; at: number };
export type BoardPost = { id: string; number: number; kind: "finding" | "question" | "handover"; title: string; text: string; links: string[]; to: string; author: string; author_id: string;
  yours?: boolean; outside: boolean; status: "open" | "closed"; created_at: number; opened: number; waits: boolean; answers: Answer[] };
/** ``place`` is the project's or group's name; "" where there can't be a board. ``shared``: every chat of the project sees it. */
export type BoardState = { on: boolean; place: string; shared: boolean; posts: BoardPost[] };
type Person = { id: string; name: string };

const KIND = { finding: "Finding", question: "Question", handover: "Handover" };
const day = (at: number, now = Date.now()) => {
  const date = new Date(at * 1000), days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
};
const by = (row: { author: string; yours?: boolean }) => row.yours ? "You" : row.author;
const to = (post: BoardPost) => post.to === "owner" ? "for you" : post.to ? `for ${post.to}` : "for everyone";
const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** The board of the open chat, and what the owner does with it. Reads again while it is on screen, and when the chat changes. */
export function useBoard(apiBase: string, sessionId: string, watch: boolean) {
  const [state, setState] = useState<{ session: string; board: BoardState } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const here = useRef(sessionId);
  here.current = sessionId;
  const load = useCallback(async () => {
    const board: BoardState = await creationRequest(apiBase, `/lean/board?session_id=${encodeURIComponent(sessionId)}`);
    if (here.current === sessionId) setState({ session: sessionId, board });
  }, [apiBase, sessionId]);
  useEffect(() => { setError(""); }, [sessionId]);
  useEffect(() => {
    if (!watch || !sessionId) return;
    // Quiet when it can't be read: an older backend has no board, and then there is no tab.
    const read = () => { if (!document.hidden) void load().catch(() => {}); };
    read();
    const timer = window.setInterval(read, 5000);
    return () => window.clearInterval(timer);
  }, [load, watch, sessionId]);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true); setError("");
    try { await work(); await load(); window.dispatchEvent(new Event("echospeak:agents-changed")); return true; }
    catch (err) { if (here.current === sessionId) setError(err instanceof Error ? err.message : String(err)); return false; }
    finally { setBusy(false); }
  };
  return {
    board: state?.session === sessionId ? state.board : null, error, busy,
    act: (body: Record<string, string>) => run(() => creationRequest(apiBase, "/lean/board", "POST", { session_id: sessionId, ...body })),
    turn: (on: boolean) => run(() => creationRequest(apiBase, "/settings", "PUT", { lean_agent_board: on })),
  };
}
export type BoardControl = ReturnType<typeof useBoard>;

function Face({ row, size }: { row: { author: string; author_id: string; yours?: boolean }; size: number }) {
  return row.yours ? <span className="bd-you" style={{ width: size, height: size }} aria-hidden>You</span> : <AgentAvatar id={row.author_id} name={row.author} size={size} />;
}

function Tag({ post }: { post: BoardPost }) {
  if (post.waits) return <span className="bd-tag is-waiting">{post.kind === "question" ? "Question for you" : "For you"}</span>;
  if (post.kind === "handover" && post.status === "open") return <span className={`bd-tag${post.opened ? " is-seen" : ""}`}>{post.opened ? "Opened" : "Not opened yet"}</span>;
  return <span className="bd-tag">{KIND[post.kind]}</span>;
}

function Rows({ posts, onOpen }: { posts: BoardPost[]; onOpen(id: string): void }) {
  return <ul className="av-card bd-list">{posts.map(post => <li key={post.id}><button type="button" className="bd-row" data-post={post.id} onClick={() => onOpen(post.id)}>
    <Face row={post} size={32} />
    <span className="bd-words"><strong>{post.title}</strong>
      <small>{[by(post) + (post.to && !post.waits ? ` to ${post.to === "owner" ? "you" : post.to}` : ""), day(post.created_at), post.answers.length ? count(post.answers.length, "answer") : ""].filter(Boolean).join(" · ")}</small></span>
    <Tag post={post} />
  </button></li>)}</ul>;
}

function Post({ post, busy, act, onBack }: { post: BoardPost; busy: boolean; act: BoardControl["act"]; onBack(): void }) {
  const [text, setText] = useState("");
  const [sure, setSure] = useState(false);
  const open = post.status === "open";
  return <>
    <button type="button" className="bd-back" onClick={onBack}><span aria-hidden>‹</span> All posts</button>
    <article className="av-card bd-post">
      <header><Tag post={post} /><small>{open ? "Open" : "Closed"}</small></header>
      <h3 tabIndex={-1}>{post.title}</h3>
      <p className="bd-by"><Face row={post} size={22} />{by(post)} · {day(post.created_at)} · {to(post)}</p>
      {post.text ? <p className="bd-text">{post.text}</p> : null}
      {post.links.length ? <div className="bd-links"><small>About</small>{post.links.map(link => /^https?:\/\//i.test(link)
        ? <button type="button" key={link} className="es-btn es-btn-sm" title={link} onClick={() => openExternal(link)}>{link.replace(/^https?:\/\/(www\.)?/i, "")}</button>
        : <span key={link} title={link}>{link}</span>)}</div> : null}
      {post.outside ? <p className="bd-note">Comes partly from the web. Agents treat it with the same care as the page itself.</p> : null}
    </article>
    {post.answers.length ? <><div className="av-title"><h3>Answers</h3><small>{post.answers.length}</small></div>
      <ul className="av-card bd-list">{post.answers.map((answer, i) => <li key={i} className="bd-answer"><Face row={answer} size={32} />
        <span className="bd-words"><span className="bd-text">{answer.text}</span><small>{[by(answer), day(answer.at), answer.outside ? "partly from the web" : ""].filter(Boolean).join(" · ")}</small></span></li>)}</ul></> : null}
    {open ? <form className="bd-form" onSubmit={event => { event.preventDefault(); void act({ action: "answer", id: post.id, text }).then(ok => { if (ok) setText(""); }); }}>
      <textarea aria-label="Your answer" placeholder="Write an answer…" maxLength={1000} value={text} onChange={event => setText(event.target.value)} />
      {text.trim() ? <div className="nw-actions"><button type="submit" className="es-btn es-btn-sm es-btn-primary" disabled={busy}>Answer</button>
        <small>Agents see it when they next start here. It wakes nobody.</small></div> : null}
    </form> : null}
    <div className="nw-actions bd-end">
      {open ? <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void act({ action: "close", id: post.id })}>Close this post</button> : null}
      {sure ? <><button type="button" className="es-btn es-btn-sm bd-danger" disabled={busy} onClick={() => void act({ action: "delete", id: post.id })}>Delete for good</button>
        <button type="button" className="es-btn es-btn-sm" onClick={() => setSure(false)}>Keep it</button></> : <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => setSure(true)}>Delete</button>}
      <small>{open ? "Closed posts go after 30 days" : "Goes 30 days after it was closed"}</small>
    </div>
  </>;
}

function Write({ people, busy, act, onDone }: { people: Person[]; busy: boolean; act: BoardControl["act"]; onDone(): void }) {
  const [post, setPost] = useState({ kind: "finding", title: "", text: "", to: "" });
  const set = (change: Partial<typeof post>) => setPost(value => ({ ...value, ...change }));
  return <form className="av-card bd-write" onSubmit={event => { event.preventDefault(); void act({ action: "post", ...post }).then(ok => { if (ok) onDone(); }); }}>
    <input aria-label="Title" placeholder="What they need to know, in one line" maxLength={120} autoFocus value={post.title} onChange={event => set({ title: event.target.value })} />
    <textarea aria-label="Details" placeholder="Details, if needed" maxLength={1000} value={post.text} onChange={event => set({ text: event.target.value })} />
    <div className="bd-picks">
      <select aria-label="Kind of post" value={post.kind} onChange={event => set({ kind: event.target.value })}>{Object.entries(KIND).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
      <select aria-label="Who it is for" value={post.to} onChange={event => set({ to: event.target.value })}><option value="">For everyone</option>{people.map(person => <option key={person.id} value={person.name}>For {person.name}</option>)}</select>
    </div>
    <div className="nw-actions"><button type="submit" className="es-btn es-btn-sm es-btn-primary" disabled={busy || !post.title.trim()}>Post</button>
      <button type="button" className="es-btn es-btn-sm" onClick={onDone}>Cancel</button></div>
  </form>;
}

export function BoardView({ control, people, start = "" }: { control: BoardControl; people: Person[]; start?: string }) {
  const { board, error, busy, act, turn } = control;
  const [shown, setShown] = useState(start);
  const [writing, setWriting] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const came = useRef("");
  const post = board?.posts.find(row => row.id === shown);
  // Focus follows: into the post, and back to its row.
  useEffect(() => {
    if (post) { came.current = post.id; root.current?.querySelector<HTMLElement>(".bd-post h3")?.focus(); }
    else if (came.current) { root.current?.querySelector<HTMLElement>(`[data-post="${came.current}"]`)?.focus(); came.current = ""; }
  }, [post?.id]);
  if (!board) return <div className="av native-work"><p className="av-empty">Reading the board…</p></div>;
  if (!board.place) return <div className="av native-work"><p className="av-empty">A board belongs to a project or a group chat. This chat has neither.</p></div>;
  if (!board.on) return <div className="av native-work"><section className="av-card bd-off">
    <h3>Let agents leave notes for each other?</h3>
    <p>A finding, a question or a handover, so the next agent in {board.place} doesn't have to look for it again. You can read, answer and delete everything.</p>
    <p>A note never starts an agent and never counts as your permission.</p>
    {error ? <p role="alert">{error}</p> : null}
    <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy} onClick={() => void turn(true)}>Turn on</button>
    <small>For all projects and groups. New: not yet shown to save work.</small></section></div>;
  const open = board.posts.filter(row => row.status === "open"), closed = board.posts.filter(row => row.status === "closed");
  const asked = open.filter(row => row.kind !== "handover" || row.waits).sort((a, b) => Number(b.waits) - Number(a.waits)), handed = open.filter(row => !asked.includes(row));
  const kinds = (["question", "finding", "handover"] as const).map(kind => [asked.filter(row => row.kind === kind).length, kind] as const).filter(([n]) => n).map(([n, kind]) => count(n, kind)).join(", ");
  return <div className="av native-work" ref={root}>
    {error ? <p role="alert">{error}</p> : null}
    {post ? <Post key={post.id} post={post} busy={busy} act={act} onBack={() => setShown("")} /> : <>
      {writing ? <Write people={people} busy={busy} act={act} onDone={() => setWriting(false)} /> : <div className="bd-top">
        <p>What others need to know in {board.place}. You can read, answer and close everything.</p>
        <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={() => setWriting(true)}>Write</button></div>}
      {asked.length ? <><div className="av-title"><h3>Open</h3><small>{kinds}</small></div><Rows posts={asked} onOpen={setShown} /></> : null}
      {handed.length ? <><div className="av-title"><h3>Handed over</h3></div><Rows posts={handed} onOpen={setShown} /></> : null}
      {!open.length ? <p className="av-empty">Nothing here yet. Agents post when they learn something the others need.</p> : null}
      <div className="av-folds">
        {closed.length ? <details className="av-fold"><summary><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="m9 5 7 7-7 7" /></svg>
          <strong>Closed</strong><small>{closed.length}</small></summary><div className="av-folded"><Rows posts={closed} onOpen={setShown} /></div></details> : null}
        <button type="button" className="av-link" disabled={busy} onClick={() => void turn(false)}>Turn the board off</button>
      </div>
    </>}
  </div>;
}
