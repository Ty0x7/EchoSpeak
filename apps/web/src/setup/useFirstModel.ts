import { useCallback, useEffect, useRef, useState } from "react";
import { creationRequest } from "../creations/api";
import type { SettingsMap } from "../settings/useSettings";
import { currentModel, running, suggestion, type Job, type Look } from "./firstStart";

export type ModelState = "none" | "checking" | "ready" | "failed";

/** Finds, downloads and checks Echo's first model. It lives beside the steps, so a download goes on while the person
    looks at the next one, and setup that was closed half-way shows the same download again. */
export function useFirstModel(apiBase: string, open: boolean, reloadSettings: () => Promise<void>) {
  const [look, setLook] = useState<Look | null>(null);
  const [lookError, setLookError] = useState("");
  const [state, setState] = useState<ModelState>("none");
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const retry = useRef<() => void>(() => undefined);
  const turn = useRef(0);
  const startedHere = useRef("");

  const refresh = useCallback(async () => {
    try { const next = await creationRequest(apiBase, "/onboarding/look") as Look; setLook(next); setLookError(""); return next; }
    catch (e) { setLookError(e instanceof Error ? e.message : String(e)); return null; }
  }, [apiBase]);
  const setJob = (job: Job) => setLook(current => current && { ...current, job });

  /** Save the choice (when there is one), then ask the model for a real answer. */
  const check = useCallback(async (label: string, patch: SettingsMap | null, test: Record<string, unknown>) => {
    const mine = ++turn.current;
    const current = () => mine === turn.current;
    retry.current = () => void check(label, patch, test);
    setName(label); setState("checking"); setMessage("");
    try {
      if (patch) {
        await creationRequest(apiBase, "/settings", "PUT", patch);
        window.dispatchEvent(new CustomEvent("echospeak:settings-saved", { detail: { use_local_models: patch.use_local_models } }));
        await reloadSettings();
      }
      const answer = await creationRequest(apiBase, "/settings/test", "POST", { check: "generation", ...test });
      if (!current()) return;
      setState(answer.ok ? "ready" : "failed");
      setMessage(answer.ok ? "" : String(answer.message || "The model gave no answer."));
    } catch (e) {
      if (current()) { setState("failed"); setMessage(e instanceof Error ? e.message : String(e)); }
    }
  }, [apiBase, reloadSettings]);

  const useLocal = useCallback((row: { provider: string; model: string; base_url: string; server?: string }, save = true) => check(row.model,
    save ? { use_local_models: true, local: { provider: row.provider, model_name: row.model, base_url: row.base_url } } : null,
    { target: row.provider === "ollama" ? "ollama" : "local", model: row.model, base_url: row.server || row.base_url }), [check]);
  const useCloud = useCallback((provider: string, model: string) => check(model,
    { use_local_models: false, default_cloud_provider: provider, [provider]: { model } }, { target: provider, model }), [check]);

  const download = useCallback(async () => {
    const wanted = look?.job && ["failed", "stopped"].includes(look.job.status) ? look.job : look?.download;
    if (!wanted) return;
    setMessage("");
    try {
      const job = await creationRequest(apiBase, "/onboarding/local-models/jobs", "POST", { provider: wanted.provider, model: wanted.model }) as Job;
      startedHere.current = job.id;
      setJob(job);
    } catch (e) { setMessage(e instanceof Error ? e.message : String(e)); }
  }, [apiBase, look]);
  const stop = useCallback(async () => {
    if (look?.job) await creationRequest(apiBase, `/onboarding/local-models/jobs/${look.job.id}/cancel`, "POST").then(setJob).catch(() => undefined);
  }, [apiBase, look?.job]);

  const job = look?.job || null;
  useEffect(() => {
    if (!open || !running(job)) return;
    startedHere.current = job!.id;
    const timer = window.setInterval(() => {
      void creationRequest(apiBase, `/onboarding/local-models/jobs/${job!.id}`).then(setJob).catch(() => void refresh());
    }, 1500);
    return () => window.clearInterval(timer);
  }, [apiBase, open, job?.id, job?.status]);
  // A download seen running here is used as soon as it is done. One that finished while setup was closed waits for a click.
  useEffect(() => {
    if (!job || job.status !== "completed" || startedHere.current !== job.id) return;
    startedHere.current = "";
    void useLocal(jobModel(job));
    void refresh();
  }, [job?.id, job?.status]);

  // Waiting for a program to be installed or opened: look again by itself.
  const waiting = Boolean(open && look && state === "none" && ["open-program", "get-program"].includes(suggestion(look)));
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [waiting, refresh]);

  /** Setup opened again. ``working``: this person already uses the model, so nothing has to be checked. */
  const resume = useCallback((s: SettingsMap, working: boolean, seen: Look | null) => {
    const model = currentModel(s);
    if (!model || running(seen?.job || null)) return false;
    if (working || s.use_local_models === false) { setName(model); setState("ready"); return true; }
    const local = s.local || {};
    void useLocal({ provider: String(local.provider || "lmstudio"), model, base_url: String(local.base_url || "") }, false);
    return true;
  }, [useLocal]);
  const forget = useCallback(() => { turn.current += 1; setState("none"); setMessage(""); }, []);

  return { look, lookError, state, name, message, refresh, useLocal, useCloud, download, stop, resume, forget, again: () => retry.current() };
}
export type FirstModel = ReturnType<typeof useFirstModel>;
/** Where a finished download answers. */
export const jobModel = (job: Job) => ({ provider: job.provider, model: job.model, base_url: job.base_url });
