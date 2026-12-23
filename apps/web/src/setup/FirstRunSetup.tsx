import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useSettings } from "../settings/useSettings";
import { creationRequest } from "../creations/api";
import "../creations/creations.css";
import { controlDesktopWindow, emitDesktopEvent, isDesktopRuntime, onDesktopEvent, openDesktopSetupWindow } from "../desktop/bridge";
import { currentModel, running } from "./firstStart";
import { ModelStep } from "./ModelStep";
import { AllowStep, ExtrasStep } from "./OtherSteps";
import { SETUP_CHANGED } from "./StarterJobs";
import { useFirstModel } from "./useFirstModel";
import "./setup.css";

const steps = ["Model", "What Echo may do", "Extras"];
// Sent to every desktop window when setup ends, so the main window can open the first chat.
const SETUP_DONE = "echospeak-setup-done";

/**
 * First-run setup: a model, what Echo may do, and extras that can wait. In a browser it is a dialog over the app. On
 * desktop it has its own window (`windowed`, see SetupWindow): the main window opens that window instead of drawing a
 * dialog, and opens the first chat when the setup window says it's done.
 */
export function FirstRunSetup({ apiBase, autoShow = true, onReady, windowed = false }: { apiBase: string; autoShow?: boolean; onReady?: () => Promise<void> | void; windowed?: boolean }) {
  const [open, setOpen] = useState(windowed);
  const [step, setStep] = useState(0);
  const [first, setFirst] = useState(true);
  const [known, setKnown] = useState(false);  // whether the backend said who this is and where they were
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const settings = useSettings(apiBase);
  const model = useFirstModel(apiBase, open, settings.reload);
  const panel = useRef<HTMLDivElement>(null);
  const resumed = useRef(false);
  const checking = useRef(false);
  checking.current = model.state === "checking";
  type Start = { show: boolean; step: number; status: string; chats: boolean };
  const place = (start: Start) => {
    // "Set up later" and never chatted is still a first start: it goes on where it was.
    const isFirst = start.show || (start.status === "skipped" && !start.chats);
    if (!isFirst && !checking.current) { resumed.current = false; model.forget(); }  // Settings may have changed since
    setFirst(isFirst); setStep(isFirst ? start.step : 0); setKnown(true);
  };
  useEffect(() => {
    let disposed = false;
    let timer = 0;
    // The backend may still be starting. Without another try, a new person would get an empty app and no setup.
    const load = (tries = 5): Promise<void> => creationRequest(apiBase, "/onboarding").then(s => {
      if (disposed) return;
      place(s);
      if (windowed || !autoShow || !s.show) return;
      if (isDesktopRuntime()) void openDesktopSetupWindow().catch(() => setOpen(true));
      else setOpen(true);
    }).catch(() => { if (!disposed && tries > 1) timer = window.setTimeout(() => void load(tries - 1), 2000); });
    void load();
    const show = () => { setOpen(true); void creationRequest(apiBase, "/onboarding").then(place).catch(() => undefined); };
    window.addEventListener("echospeak:open-setup", show);
    // The setup window is hidden, not closed, between uses: refresh when it is shown again.
    const onVisible = () => { if (windowed && document.visibilityState === "visible") { setError(""); void load(); void model.refresh(); } };
    document.addEventListener("visibilitychange", onVisible);
    return () => { disposed = true; window.clearTimeout(timer); window.removeEventListener("echospeak:open-setup", show); document.removeEventListener("visibilitychange", onVisible); };
  }, [apiBase]);
  useEffect(() => { if (open) void model.refresh(); }, [open, model.refresh]);
  // Main window: the setup window finished, so open the first chat here.
  useEffect(() => {
    if (windowed || !autoShow || !isDesktopRuntime()) return;
    let stop: () => void = () => undefined;
    void onDesktopEvent<{ status?: string }>(SETUP_DONE, (payload) => {
      if (payload?.status === "completed") void Promise.resolve(onReady?.()).catch(() => undefined);
      window.dispatchEvent(new Event(SETUP_CHANGED));
    }).then((unlisten) => { stop = unlisten; });
    return () => stop();
  }, [windowed, autoShow]);
  useEffect(() => { if (open) panel.current?.focus(); }, [open]);

  const s = settings.settings;
  // Opened again: someone past the model step, or who already uses EchoSpeak, doesn't choose the model a second time.
  useEffect(() => {
    if (!open || !known || !s || !model.look || resumed.current || model.state !== "none") return;
    resumed.current = true;
    if (first && step === 0) return;
    if (!model.resume(s, !first, model.look) && !running(model.look.job)) setStep(0);
  }, [open, known, s, model.look, first, step]);

  const note = (next: number, status: string) => creationRequest(apiBase, "/onboarding", "PUT", { step: next, status });
  const act = async (work: () => Promise<void>) => {
    setSaving(true); setError("");
    try { await work(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setSaving(false); }
  };
  const go = (next: number) => act(async () => { await note(next, "in_progress"); setStep(next); panel.current?.querySelector("main")?.scrollTo(0, 0); });
  const close = async (status: string) => {
    window.dispatchEvent(new Event(SETUP_CHANGED));
    if (!windowed) { setOpen(false); return; }
    await emitDesktopEvent(SETUP_DONE, { status }).catch(() => undefined);
    await controlDesktopWindow("close").catch(() => undefined);
  };
  const later = () => act(async () => { if (first) await note(step, "skipped"); await close("skipped"); });
  const finish = () => act(async () => {
    await note(2, "completed");
    if (!windowed) await onReady?.();
    await close("completed");
    if (!windowed) window.setTimeout(() => document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Message"]')?.focus(), 80);
  });
  if (!open) return null;

  const ready = model.state === "ready" && Boolean(currentModel(s));
  const coming = model.state === "checking" || running(model.look?.job || null);
  const job = model.look?.job;
  const wait = model.state === "checking" ? "Waiting for the model…" : job?.progress ? `Downloading, ${Math.round(job.progress * 100)}%` : "Downloading…";
  const blocked = saving || settings.saveState === "saving";
  const start = ready ? <button type="button" className="es-btn es-btn-primary setup-next" disabled={blocked} onClick={() => void finish()}>{first ? "Start chatting" : "Done"}</button>
    : coming ? <button type="button" className="es-btn es-btn-primary setup-next" disabled>{wait}</button>
      : <button type="button" className="es-btn es-btn-primary setup-next" disabled={blocked} onClick={() => void go(0)}>Choose a model first</button>;
  const dialog = <div className={`setup-panel${windowed ? " is-window" : ""}`} role={windowed ? "main" : "dialog"} aria-modal={windowed ? undefined : true} aria-labelledby="setup-title" tabIndex={-1} ref={panel} onKeyDown={e => {
    if (e.key !== "Tab") return;
    const elements = panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href],[tabindex="0"]');
    if (!elements?.length) return;
    const firstOne = elements[0], last = elements[elements.length - 1];
    if (e.shiftKey && (document.activeElement === firstOne || document.activeElement === panel.current)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); firstOne.focus(); }
  }}>
    <header data-tauri-drag-region>
      <div className="setup-brand-mark" data-tauri-drag-region><span className="setup-mini-face" aria-hidden><i /><i /></span><h2 id="setup-title" data-tauri-drag-region>Set up EchoSpeak</h2></div>
      <nav className="setup-progress" aria-label="Setup steps" data-tauri-drag-region>
        {steps.map((label, index) => <button key={label} type="button" title={label} aria-label={`Step ${index + 1}: ${label}`} aria-current={step === index ? "step" : undefined} data-done={index < step ? "true" : undefined} disabled={blocked || (index > 0 && !ready && !coming)} onClick={() => void go(index)}><i /></button>)}
        <span className="setup-progress-label" data-tauri-drag-region>{step + 1} of {steps.length} · {steps[step]}</span>
      </nav>
      <button type="button" className="es-btn es-btn-sm es-btn-quiet setup-later" disabled={saving} onClick={() => void later()}>{first ? "Set up later" : "Close"}</button>
    </header>
    <main key={step} className="setup-step" data-step={step}>
      {!s ? <p>{settings.error ? "I couldn't load your settings. Restart EchoSpeak and try again." : "Loading…"}</p>
        : step === 0 ? <ModelStep s={s} save={settings.save} apiBase={apiBase} model={model} welcome={first} />
          : step === 1 ? <AllowStep s={s} save={settings.save} /> : <ExtrasStep apiBase={apiBase} />}
      {(error || settings.saveError) && <p role="alert">{error || settings.saveError}</p>}
    </main>
    <footer>
      {step > 0 ? <button type="button" className="es-btn es-btn-quiet" disabled={saving} onClick={() => void go(step - 1)}>Back</button> : <span />}
      <span className="setup-footer-gap" />
      {step === 1 ? <button type="button" className="es-btn es-btn-quiet" disabled={blocked} onClick={() => void go(2)}>See extras</button> : null}
      {step === 0 ? <button type="button" className="es-btn es-btn-primary setup-next" disabled={blocked || (!ready && !coming)} onClick={() => void go(1)}>Continue</button> : start}
    </footer>
  </div>;
  return windowed ? dialog : createPortal(<div className="setup-backdrop">{dialog}</div>, document.body);
}
