import { useEffect, useRef, useState } from "react";
import { pendingInteractions } from "./steps";
import { MARKS, NEEDS_OK, currentItem, header, moreText, oneRow, rowText, taskWindow, type TaskSnapshot } from "./tasks";
import type { LeanLiveState } from "./types";

const KEY = "echospeak.tasks.collapsed";
const DONE_MS = 4000;

const clock = (ms: number) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

const remembered = (): boolean | null => {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw === null ? null : raw === "1";
  } catch { return null; }
};

/**
 * The agent's Tasks checklist: a strip in the layout between the chat and the composer, not an overlay
 * (tasks-design-1215 SPEC 3.10). Expanded it shows up to five rows (the terminal's window); collapsed, one row.
 * Done: "Tasks 8 of 8 done" for a few seconds, then it leaves. Stopped with steps open: the one row stays until it is
 * closed, and a reopened chat gets it from GET /lean/task-list. All words come from tasks.ts.
 */
export function TaskStrip({ live, streaming, threadId, apiBase }: {
  live: LeanLiveState | null; streaming: boolean; threadId: string; apiBase: string;
}) {
  const [snap, setSnap] = useState<TaskSnapshot | undefined>();
  const [dismissed, setDismissed] = useState("");
  const [collapsedChoice, setCollapsedChoice] = useState<boolean | null>(remembered);
  const [, tick] = useState(0);
  const since = useRef(Date.now());
  const thread = useRef(threadId);

  // A different chat starts with no list.
  useEffect(() => {
    if (thread.current !== threadId) { thread.current = threadId; setSnap(undefined); setDismissed(""); }
  }, [threadId]);

  const liveSnap = streaming ? live?.tasks : undefined;
  useEffect(() => {
    if (!liveSnap) return;
    if (!snap || snap.list_id !== liveSnap.list_id) since.current = live?.tasksSince ?? Date.now();
    setSnap(liveSnap);
  }, [liveSnap]); // eslint-disable-line react-hooks/exhaustive-deps

  // A chat opened with no run in progress: its stopped list, from the backend.
  useEffect(() => {
    if (streaming || !threadId || !apiBase) return;
    let cancelled = false;
    fetch(`${apiBase}/lean/task-list?thread_id=${encodeURIComponent(threadId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (!cancelled && data && Array.isArray(data.items) && data.state === "stopped") setSnap(data as TaskSnapshot); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [threadId, apiBase, streaming]);

  // Done leaves after a moment.
  useEffect(() => {
    if (snap?.state !== "finished") return;
    const timer = window.setTimeout(() => setDismissed(`${snap.list_id}:${snap.state}`), DONE_MS);
    return () => window.clearTimeout(timer);
  }, [snap?.list_id, snap?.state]);

  useEffect(() => {
    if (snap?.state !== "active") return;
    const timer = window.setInterval(() => tick((v) => v + 1), 1000);
    return () => window.clearInterval(timer);
  }, [snap?.state]);

  if (!snap || snap.state === "none" || snap.state === "closed") return null;
  if (dismissed === `${snap.list_id}:${snap.state}`) return null;
  if (snap.state === "active" && !streaming) return null;

  const narrow = typeof window !== "undefined" && window.innerWidth < 480;
  const defaultCollapsed = typeof window !== "undefined" && window.innerHeight < 700;
  const collapsed = narrow || snap.state !== "active" || (collapsedChoice ?? defaultCollapsed);
  const toggle = () => {
    const next = !collapsed;
    setCollapsedChoice(next);
    try { window.localStorage.setItem(KEY, next ? "1" : "0"); } catch { /* the choice is not kept */ }
  };
  const item = currentItem(snap);
  const waiting = pendingInteractions(live).length > 0;
  const now = Date.now();
  const spent = clock(now - since.current);
  const stepClock = item ? (waiting ? NEEDS_OK : clock(now - (item.started_at ? item.started_at * 1000 : since.current))) : "";

  if (collapsed) {
    return (
      <div className="lm-tasks" data-state={snap.state} data-collapsed="true">
        <button type="button" className="lm-tasks-head" onClick={toggle} aria-expanded={false} disabled={snap.state !== "active" || narrow}>
          <span aria-hidden>▸</span>
          <span className="lm-tasks-title" role="status" aria-live="polite">{oneRow(snap)}</span>
          {snap.state === "active" ? <span className="lm-tasks-time">{stepClock || spent}</span> : null}
        </button>
        {snap.state === "stopped" ? (
          <button type="button" className="lm-tasks-close" aria-label="Close the Tasks list" onClick={() => setDismissed(`${snap.list_id}:${snap.state}`)}>×</button>
        ) : null}
      </div>
    );
  }
  const { rows, more } = taskWindow(snap);
  return (
    <div className="lm-tasks" data-state={snap.state} data-collapsed="false">
      <button type="button" className="lm-tasks-head" onClick={toggle} aria-expanded>
        <span aria-hidden>▾</span>
        <span className="lm-tasks-title" role="status" aria-live="polite">{header(snap)}</span>
        <span className="lm-tasks-time">{spent}</span>
      </button>
      <ul className="lm-tasks-rows">
        {rows.map((row) => (
          <li key={row.n} data-status={row.status} data-current={row === item ? "true" : "false"}>
            <span className="lm-tasks-mark" aria-hidden>{MARKS[row.status]}</span>
            <span className="lm-tasks-text">{rowText(row)}</span>
            {row === item ? <span className="lm-tasks-time">{stepClock}</span> : null}
          </li>
        ))}
        {more ? <li className="lm-tasks-more">{moreText(more)}</li> : null}
      </ul>
    </div>
  );
}
