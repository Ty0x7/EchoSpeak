import { useCallback, useEffect, useRef, useState } from "react";
import { noteOwnRevision, watchSettings } from "./settingsLive";

/** One saved setting that every look shares (settings.json), read once and kept current when another look changes it.
 *
 * ``mirror`` is an optional localStorage key kept equal for older readers (the Companion window); it is never the
 * source of truth. ``initial`` is what shows until the backend answers.
 */
export function useSavedSetting<T>(apiBase: string, key: string, initial: T, parse: (raw: unknown) => T | undefined,
                                   mirror?: (value: T) => void): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  const mirrorRef = useRef(mirror);
  mirrorRef.current = mirror;
  const apply = useCallback((settings: Record<string, any>) => {
    const next = parse(settings[key]);
    if (next === undefined) return;
    setValue(next);
    mirrorRef.current?.(next);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let alive = true;
    fetch(`${apiBase}/settings`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive && d?.settings) apply(d.settings); })
      .catch(() => { /* the shown value stays until the backend answers */ });
    const stop = watchSettings(apiBase, (s) => { if (alive) apply(s); });
    return () => { alive = false; stop(); };
  }, [apiBase, apply]);

  const save = useCallback((next: T) => {
    setValue(next);
    mirrorRef.current?.(next);
    void fetch(`${apiBase}/settings`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [key]: next }),
    }).then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) noteOwnRevision(apiBase, d.revision); }).catch(() => {});
  }, [apiBase, key]);

  return [value, save];
}

export const parseBool = (raw: unknown): boolean | undefined => (typeof raw === "boolean" ? raw : undefined);
export const EFFORT_VALUES = ["minimal", "low", "medium", "high", "extra_high", "max", "ultra"] as const;
export const parseEffort = (raw: unknown): (typeof EFFORT_VALUES)[number] | undefined =>
  (EFFORT_VALUES as readonly string[]).includes(String(raw)) ? (raw as (typeof EFFORT_VALUES)[number]) : undefined;
