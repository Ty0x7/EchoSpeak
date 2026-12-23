/** Hear about a setting changed anywhere (the terminal, another window): one watcher per backend.
 *
 * The backend counts saved changes (GET /settings/revision; the same number is in every PUT /settings answer and in
 * GET /settings/events). The watcher asks every few seconds and when the window gets focus; when the number
 * differs it reads /settings once and tells everyone who is listening.
 */
export type SettingsListener = (settings: Record<string, any>) => void;
type Hub = { listeners: Set<SettingsListener>; revision: number | null; timer: number; onFocus: () => void; busy: boolean };

const hubs = new Map<string, Hub>();
export const POLL_MS = 3000;

async function readRevision(apiBase: string): Promise<number | null> {
  try {
    const r = await fetch(`${apiBase}/settings/revision`, { cache: "no-store" });
    if (!r.ok) return null;
    const n = Number((await r.json()).revision);
    return Number.isFinite(n) ? n : null;
  } catch { return null; }
}

async function readSettings(apiBase: string): Promise<Record<string, any> | null> {
  try {
    const r = await fetch(`${apiBase}/settings`, { cache: "no-store" });
    if (!r.ok) return null;
    return (await r.json()).settings || {};
  } catch { return null; }
}

async function tick(apiBase: string, hub: Hub): Promise<void> {
  if (hub.busy) return;
  hub.busy = true;
  try {
    const revision = await readRevision(apiBase);
    if (revision === null) return;
    if (hub.revision === null) { hub.revision = revision; return; }
    if (revision === hub.revision) return;
    hub.revision = revision;
    const settings = await readSettings(apiBase);
    if (settings) hub.listeners.forEach((fn) => fn(settings));
  } finally { hub.busy = false; }
}

/** Call ``listener`` with the saved settings whenever another look changes them. Returns the stop function. */
export function watchSettings(apiBase: string, listener: SettingsListener): () => void {
  let hub = hubs.get(apiBase);
  if (!hub) {
    const made: Hub = { listeners: new Set(), revision: null, timer: 0, busy: false, onFocus: () => { void tick(apiBase, made); } };
    made.timer = window.setInterval(() => { void tick(apiBase, made); }, POLL_MS);
    window.addEventListener("focus", made.onFocus);
    hubs.set(apiBase, made);
    void tick(apiBase, made);
    hub = made;
  }
  hub.listeners.add(listener);
  const mine = hub;
  return () => {
    mine.listeners.delete(listener);
    if (!mine.listeners.size) {
      window.clearInterval(mine.timer);
      window.removeEventListener("focus", mine.onFocus);
      hubs.delete(apiBase);
    }
  };
}

/** Why PUT /settings was refused, in the backend's words. ``saved`` when the change is stored all the same, only not
 * in use yet. */
export async function saveProblem(response: Response): Promise<{ message: string; saved: boolean }> {
  const text = await response.text().catch(() => "");
  try {
    const body = JSON.parse(text);
    if (typeof body?.detail === "string") return { message: body.detail, saved: body.saved === true };
  } catch { /* not JSON: as it came */ }
  return { message: text || `HTTP ${response.status}`, saved: false };
}

/** What the owner must know about their settings file itself (damaged, or not loaded), or "". */
export function settingsNotice(data: { issues?: { key: string; message: string }[] } | null): string {
  return data?.issues?.find((issue) => issue.key === "settings_file")?.message || "";
}

/** After this window saved a change itself: skip its own revision so the watcher doesn't report it back, but only
 * when it is exactly the next one. Any other jump means someone else saved in between, and the next poll re-reads. */
export function noteOwnRevision(apiBase: string, revision: unknown): void {
  const hub = hubs.get(apiBase);
  const n = Number(revision);
  if (hub && hub.revision !== null && Number.isFinite(n) && n === hub.revision + 1) hub.revision = n;
}
