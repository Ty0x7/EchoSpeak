import React, { useEffect, useState } from "react";
import { creationRequest } from "../creations/api";
import type { SettingsMap } from "../settings/useSettings";
import { currentModel, starterJobs } from "./firstStart";
import { requestSetup } from "./openSetup";
import "./setup.css";

export const SETUP_CHANGED = "echospeak:setup-changed";

/** Under the message box until the first chat: three jobs to start with, or the way back to setup when Echo has no
    model yet. Someone who used EchoSpeak before never sees it. */
export function StarterJobs({ apiBase, onPick }: { apiBase: string; onPick(text: string): void }) {
  const [settings, setSettings] = useState<SettingsMap | null>(null);
  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        const start = await creationRequest(apiBase, "/onboarding");
        const next = start.chats || start.status === "existing" ? null : (await creationRequest(apiBase, "/settings")).settings;
        if (current) setSettings(next || null);
      } catch { if (current) setSettings(null); }
    };
    void load();
    const again = () => void load();
    window.addEventListener(SETUP_CHANGED, again);
    window.addEventListener("echospeak:settings-saved", again);
    return () => { current = false; window.removeEventListener(SETUP_CHANGED, again); window.removeEventListener("echospeak:settings-saved", again); };
  }, [apiBase]);
  return settings ? <StarterRow settings={settings} onPick={onPick} /> : null;
}

export function StarterRow({ settings, onPick }: { settings: SettingsMap; onPick(text: string): void }) {
  if (!currentModel(settings)) return <div className="fs-starters"><p>Echo has no model yet, so it can't answer.</p><button type="button" onClick={() => void requestSetup()}>Choose a model</button></div>;
  return <div className="fs-starters" role="group" aria-label="Things to try">
    {starterJobs(settings).map(job => <button key={job.title} type="button" onClick={() => onPick(job.text)}>{job.title}</button>)}
  </div>;
}
