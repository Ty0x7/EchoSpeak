import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { fetchWithTimeout } from "../app/runtime";
import "./stopeverything.css";

/**
 * Stop everything (backend: agent/lean/stop.py). One button that cancels every
 * running agent and pauses routines, channels and inbound A2A until Resume.
 * Two clicks, so it can't go off by accident. While paused, a notice above the
 * chat says so and offers Resume. When a stop fails, an alert says it did not stop.
 */

type StopStatus = { paused: boolean; since: number; running: number };

/** Shared by every button and notice, and kept here because collapsing the sidebar mounts a new button:
 *  a stop on its way, or one that failed, must not be forgotten then. */
type StopState = { status: StopStatus; stopping: boolean; failure: string };

const listeners = new Set<(s: StopState) => void>();
let state: StopState = { status: { paused: false, since: 0, running: 0 }, stopping: false, failure: "" };

async function fetchStatus(apiBase: string): Promise<StopStatus> {
  const res = await fetchWithTimeout(`${apiBase}/lean/stop-status`, { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as Partial<StopStatus>;
  return { paused: Boolean(data.paused), since: Number(data.since || 0), running: Number(data.running || 0) };
}

function publish(change: Partial<StopState>) {
  const resumed = state.status.paused && change.status?.paused === false;
  state = { ...state, ...change, ...(resumed ? { failure: "" } : {}) };
  listeners.forEach((fn) => fn(state));
}

function useStopState(apiBase: string) {
  const [current, setCurrent] = useState<StopState>(state);
  useEffect(() => {
    listeners.add(setCurrent);
    setCurrent(state);
    let alive = true;
    const poll = () => fetchStatus(apiBase).then((status) => alive && publish({ status })).catch(() => undefined);
    void poll();
    const timer = window.setInterval(poll, 15000);
    return () => { alive = false; listeners.delete(setCurrent); window.clearInterval(timer); };
  }, [apiBase]);
  return current;
}

async function post(apiBase: string, path: "stop-all" | "resume") {
  const res = await fetchWithTimeout(`${apiBase}/lean/${path}`, { method: "POST" }, 20000);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  // It worked, so a status that can't be read must not look like a failure.
  publish({ status: await fetchStatus(apiBase).catch(() => ({ ...state.status, paused: path === "stop-all" })) });
}

async function stopEverything(apiBase: string) {
  if (state.stopping) return;
  publish({ stopping: true });
  try {
    await post(apiBase, "stop-all");
    publish({ failure: "" });
  } catch (error) {
    publish({ failure: stopFailure(error) });
    void fetchStatus(apiBase).then((status) => publish({ status })).catch(() => undefined);
  } finally {
    publish({ stopping: false });
  }
}

/** Why a stop failed, as the start of a sentence. */
function stopFailure(error: unknown): string {
  const { name, message } = error instanceof Error ? error : new Error(String(error));
  if (name === "AbortError") return "Echo didn't answer in time";
  return message.startsWith("HTTP ") ? `Echo answered with an error (${message})` : "The app couldn't reach Echo";
}

export function StopEverythingButton({ apiBase }: { apiBase: string }) {
  const { status, stopping, failure } = useStopState(apiBase);
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(timer);
  }, [armed]);
  // On <body>: the button is a small icon in the sidebar, with no room for a message that must be seen.
  const failed = failure ? createPortal(
    <div className="stop-failed" role="alert">
      <span className="paused-notice-text">
        {status.paused ? <><b>The stop may be incomplete.</b> {`${failure}, so something may still be running.`}</>
          : <><b>Not stopped.</b> {`${failure}, so your agents may still be running.`}</>}
      </span>
      <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={stopping} onClick={() => void stopEverything(apiBase)}>{stopping ? "Stopping…" : "Try again"}</button>
      <button type="button" className="es-btn es-btn-sm" disabled={stopping} onClick={() => publish({ failure: "" })}>Dismiss</button>
    </div>, document.body) : null;
  if (status.paused) return failed;
  const click = () => { setArmed(!armed); if (armed) void stopEverything(apiBase); };
  return (<>
    <button type="button" className={`stop-all${armed || stopping ? " is-armed" : ""}`} disabled={stopping} onClick={click}
      aria-label={armed ? "Confirm stop everything" : "Stop everything"} aria-pressed={armed}
      title={armed ? "Click again to stop everything" : "Stop everything: cancel running agents and pause routines, channels and A2A"}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden><rect x="1.5" y="1.5" width="9" height="9" rx="2" fill="currentColor" /></svg>
      <span className="stop-all-label">{stopping ? "Stopping…" : armed ? "Click again to stop all agents" : "Stop everything"}</span>
    </button>
    {failed}
  </>);
}

export function PausedNotice({ apiBase }: { apiBase: string }) {
  const { status } = useStopState(apiBase);
  const [busy, setBusy] = useState(false);
  if (!status.paused) return null;
  return (
    <div className="paused-notice" role="status">
      <span className="paused-notice-dot" aria-hidden />
      <span className="paused-notice-text">
        <b>All agents are paused.</b> Routines, channels and outside agents won't run until you resume. Your own chats still work.
      </span>
      <button type="button" className="es-btn es-btn-primary" disabled={busy}
        onClick={() => { setBusy(true); void post(apiBase, "resume").catch(() => undefined).finally(() => setBusy(false)); }}>
        {busy ? "Resuming…" : "Resume"}
      </button>
    </div>
  );
}
