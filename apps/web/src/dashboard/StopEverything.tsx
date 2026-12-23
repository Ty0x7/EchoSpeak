import React, { useCallback, useEffect, useState } from "react";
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

const listeners = new Set<(s: StopStatus) => void>();
let last: StopStatus = { paused: false, since: 0, running: 0 };

async function fetchStatus(apiBase: string): Promise<StopStatus> {
  const res = await fetchWithTimeout(`${apiBase}/lean/stop-status`, { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as Partial<StopStatus>;
  return { paused: Boolean(data.paused), since: Number(data.since || 0), running: Number(data.running || 0) };
}

function publish(status: StopStatus) {
  last = status;
  listeners.forEach((fn) => fn(status));
}

function useStopStatus(apiBase: string) {
  const [status, setStatus] = useState<StopStatus>(last);
  useEffect(() => {
    listeners.add(setStatus);
    let alive = true;
    const poll = () => fetchStatus(apiBase).then((s) => alive && publish(s)).catch(() => undefined);
    void poll();
    const timer = window.setInterval(poll, 15000);
    return () => { alive = false; listeners.delete(setStatus); window.clearInterval(timer); };
  }, [apiBase]);
  const post = useCallback(async (path: "stop-all" | "resume") => {
    const res = await fetchWithTimeout(`${apiBase}/lean/${path}`, { method: "POST" }, 20000);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    // It worked, so a status that can't be read must not look like a failure.
    publish(await fetchStatus(apiBase).catch(() => ({ ...last, paused: path === "stop-all" })));
  }, [apiBase]);
  return { status, post };
}

/** Why a stop failed, as the start of a sentence. */
function stopFailure(error: unknown): string {
  const { name, message } = error instanceof Error ? error : new Error(String(error));
  if (name === "AbortError") return "Echo didn't answer in time";
  return message.startsWith("HTTP ") ? `Echo answered with an error (${message})` : "The app couldn't reach Echo";
}

export function StopEverythingButton({ apiBase }: { apiBase: string }) {
  const { status, post } = useStopStatus(apiBase);
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(timer);
  }, [armed]);
  useEffect(() => (status.paused ? () => setFailure("") : undefined), [status.paused]); // resumed: old news
  const stop = async () => {
    setBusy(true);
    setFailure("");
    try {
      await post("stop-all");
    } catch (error) {
      setFailure(stopFailure(error));
      void fetchStatus(apiBase).then(publish).catch(() => undefined);
    } finally { setBusy(false); setArmed(false); }
  };
  // On <body>: the button is a small icon in the sidebar, with no room for a message that must be seen.
  const failed = failure ? createPortal(
    <div className="stop-failed" role="alert">
      <span className="paused-notice-text">
        {status.paused ? <><b>The stop may be incomplete.</b> {`${failure}, so something may still be running.`}</>
          : <><b>Not stopped.</b> {`${failure}, so your agents may still be running.`}</>}
      </span>
      <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={() => void stop()}>Try again</button>
      <button type="button" className="es-btn es-btn-sm" onClick={() => setFailure("")}>Dismiss</button>
    </div>, document.body) : null;
  if (status.paused) return failed;
  const click = () => { if (armed) void stop(); else setArmed(true); };
  return (<>
    <button type="button" className={`stop-all${armed ? " is-armed" : ""}`} disabled={busy} onClick={click}
      aria-label={armed ? "Confirm stop everything" : "Stop everything"} aria-pressed={armed}
      title={armed ? "Click again to stop everything" : "Stop everything: cancel running agents and pause routines, channels and A2A"}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden><rect x="1.5" y="1.5" width="9" height="9" rx="2" fill="currentColor" /></svg>
      <span className="stop-all-label">{busy ? "Stopping…" : armed ? "Click again to stop all agents" : "Stop everything"}</span>
    </button>
    {failed}
  </>);
}

export function PausedNotice({ apiBase }: { apiBase: string }) {
  const { status, post } = useStopStatus(apiBase);
  const [busy, setBusy] = useState(false);
  if (!status.paused) return null;
  return (
    <div className="paused-notice" role="status">
      <span className="paused-notice-dot" aria-hidden />
      <span className="paused-notice-text">
        <b>All agents are paused.</b> Routines, channels and outside agents won't run until you resume. Your own chats still work.
      </span>
      <button type="button" className="es-btn es-btn-primary" disabled={busy}
        onClick={() => { setBusy(true); void post("resume").catch(() => undefined).finally(() => setBusy(false)); }}>
        {busy ? "Resuming…" : "Resume"}
      </button>
    </div>
  );
}
