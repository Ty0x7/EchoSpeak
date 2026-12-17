import { useCallback, useEffect, useRef, useState } from "react";
import { noteOwnRevision, watchSettings } from "./settingsLive";

export type SettingsMap = Record<string, any>;
export type SaveState = "idle" | "saving" | "saved" | "error";

/** Reads /settings and saves patches immediately (toggles) or on commit (text). */
export function useSettings(apiBase: string) {
  const [settings, setSettings] = useState<SettingsMap | null>(null);
  const [error, setError] = useState("");
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [saveError, setSaveError] = useState("");
  const savedTimer = useRef(0);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());

  const load = useCallback(async () => {
    try {
      const resp = await fetch(`${apiBase}/settings`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      setSettings(data.settings || {});
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [apiBase]);

  useEffect(() => {
    void load();
    // Optional voice setup jobs update paths after the settings request finishes.
    // Wait for pending edits before refreshing so their newer values win.
    const voiceChanged = () => { void saveQueue.current.then(load); };
    window.addEventListener("echospeak.voice-settings-changed", voiceChanged);
    // A change made in the terminal or another window shows here without reopening Settings. Edits still waiting to
    // be saved go first, so a newer value here is never replaced by an older one.
    const stopWatching = watchSettings(apiBase, () => { void saveQueue.current.then(load); });
    return () => { stopWatching(); window.removeEventListener("echospeak.voice-settings-changed", voiceChanged); };
  }, [load, apiBase]);

  const save = useCallback(
    (patch: SettingsMap) => {
      window.clearTimeout(savedTimer.current);
      setSaveState("saving");
      // Serialize commits so saving a key and model in quick succession cannot
      // overwrite either setting with an older response.
      const operation = saveQueue.current.then(async () => {
      setSettings((current) => mergeDeep(current || {}, patch));
      setSaveState("saving");
      setSaveError("");
      try {
        const resp = await fetch(`${apiBase}/settings`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        if (!resp.ok) {
          const detail = await resp.text();
          throw new Error(detail || `HTTP ${resp.status}`);
        }
        const data = await resp.json();
        setSettings(data.settings || {});
        noteOwnRevision(apiBase, data.revision);
        // The chat's model picker listens so a new default shows up there too.
        const detail = JSON.parse(JSON.stringify(patch, (key, value) => /api_key|secret|token|password/i.test(key) && typeof value === "string" ? (value ? "***" : "") : value));
        window.dispatchEvent(new CustomEvent("echospeak:settings-saved", { detail }));
        setSaveState("saved");
        window.clearTimeout(savedTimer.current);
        savedTimer.current = window.setTimeout(() => setSaveState("idle"), 1800);
      } catch (err) {
        await load();
        setSaveState("error");
        setSaveError(err instanceof Error ? err.message : String(err));
      }
      });
      saveQueue.current = operation.catch(() => {});
      return operation;
    },
    [apiBase, load]
  );

  return { settings, error, reload: load, save, saveState, saveError };
}

export function mergeDeep(base: SettingsMap, patch: SettingsMap): SettingsMap {
  const out: SettingsMap = { ...base };
  for (const [key, value] of Object.entries(patch)) {
    if (value && typeof value === "object" && !Array.isArray(value) && base[key] && typeof base[key] === "object" && !Array.isArray(base[key])) {
      out[key] = mergeDeep(base[key], value);
    } else {
      out[key] = value;
    }
  }
  return out;
}
