import { useCallback, useEffect, useRef, useState } from "react";
import { noteOwnRevision, saveProblem, watchSettings } from "./settingsLive";

/** First run after the upgrade, for a setting that used to live in this window's localStorage: what to save once, if
 * anything. Read aloud is on only when it was on in both places (the terminal's old key moved into the saved value,
 * so a saved "on" is kept only if this window had it on too); effort and thinking carry this window's choice over
 * when nothing is saved yet. Never turns something on that was off in either place. */
export function adoptLegacy(key: string, saved: unknown, hasSaved: boolean, legacy: string | null): unknown | undefined {
  if (legacy === null) return key === "voice_read_aloud" && saved === true ? false : undefined;
  if (key === "voice_read_aloud") return saved === true && legacy !== "true" ? false : undefined;
  if (hasSaved) return undefined;
  if (key === "chat_thinking_enabled") return legacy === "false" && saved !== false ? false : undefined;
  if (key === "chat_reasoning_effort") { const v = parseEffort(legacy); return v && v !== saved ? v : undefined; }
  return undefined;
}

/** One saved setting that every look shares (settings.json), read once and kept current when another look changes it.
 *
 * ``legacy`` is the localStorage key this setting used to live in: read once for ``adoptLegacy``, then mirrored so
 * the Companion window keeps working; it is never the source of truth. A save the backend refuses is undone and
 * reported through ``onError``.
 */
export function useSavedSetting<T>(apiBase: string, key: string, initial: T, parse: (raw: unknown) => T | undefined,
                                   mirror?: (value: T) => void, legacyKey?: string, onError?: (message: string) => void): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  const valueRef = useRef(value);
  valueRef.current = value;
  const mirrorRef = useRef(mirror);
  mirrorRef.current = mirror;
  const errorRef = useRef(onError);
  errorRef.current = onError;
  const apply = useCallback((settings: Record<string, any>) => {
    const next = parse(settings[key]);
    if (next === undefined) return;
    setValue(next);
    mirrorRef.current?.(next);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  const put = useCallback((next: T, previous: T) => {
    fetch(`${apiBase}/settings`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [key]: next }),
    }).then(async (r) => {
      if (!r.ok) throw await saveProblem(r);
      noteOwnRevision(apiBase, (await r.json()).revision);
    }).catch((err) => {
      setValue(previous);
      mirrorRef.current?.(previous);
      const message = err?.message || String(err);
      errorRef.current?.(err?.saved ? message : `Couldn't save that setting: ${message}`);
    });
  }, [apiBase, key]);

  useEffect(() => {
    let alive = true;
    fetch(`${apiBase}/settings`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!alive || !d?.settings) return;
        const legacy = legacyKey ? window.localStorage.getItem(legacyKey) : null;   // before the mirror overwrites it
        apply(d.settings);
        const marker = `echospeak.adopted.${key}`;
        if (!legacyKey || window.localStorage.getItem(marker)) return;
        window.localStorage.setItem(marker, "1");
        const saved = parse(d.settings[key]);
        const hasSaved = Object.prototype.hasOwnProperty.call(d.overrides || {}, key);
        const mine = adoptLegacy(key, saved, hasSaved, legacy);
        if (mine !== undefined) { setValue(mine as T); mirrorRef.current?.(mine as T); put(mine as T, saved as T); }
      })
      .catch(() => { /* the shown value stays until the backend answers */ });
    const stop = watchSettings(apiBase, (s) => { if (alive) apply(s); });
    return () => { alive = false; stop(); };
  }, [apiBase, apply]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = useCallback((next: T) => {
    const previous = valueRef.current;
    setValue(next);
    mirrorRef.current?.(next);
    put(next, previous);
  }, [put]);

  return [value, save];
}

export const parseBool = (raw: unknown): boolean | undefined => (typeof raw === "boolean" ? raw : undefined);
export const EFFORT_VALUES = ["minimal", "low", "medium", "high", "extra_high", "max", "ultra"] as const;
export const parseEffort = (raw: unknown): (typeof EFFORT_VALUES)[number] | undefined =>
  (EFFORT_VALUES as readonly string[]).includes(String(raw)) ? (raw as (typeof EFFORT_VALUES)[number]) : undefined;
