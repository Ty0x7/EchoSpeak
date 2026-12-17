import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { noteOwnRevision, POLL_MS, watchSettings } from "./settingsLive";

let revision = 1;
let saved: Record<string, any> = { lean_approval_mode: "smart" };
const listeners: Record<string, Set<() => void>> = {};

beforeEach(() => {
  vi.useFakeTimers();
  revision = 1;
  saved = { lean_approval_mode: "smart" };
  (globalThis as any).window = {
    setInterval: (fn: () => void, ms: number) => setInterval(fn, ms),
    clearInterval: (id: any) => clearInterval(id),
    addEventListener: (name: string, fn: () => void) => { (listeners[name] ||= new Set()).add(fn); },
    removeEventListener: (name: string, fn: () => void) => { listeners[name]?.delete(fn); },
  };
  (globalThis as any).fetch = vi.fn(async (url: string) => ({
    ok: true,
    json: async () => (url.endsWith("/settings/revision") ? { revision, changed: [] } : { settings: saved, revision }),
  }));
});
afterEach(() => { vi.useRealTimers(); delete (globalThis as any).window; });

const flush = async (ms = POLL_MS) => { await vi.advanceTimersByTimeAsync(ms); };

describe("hearing about a change made in the other look", () => {
  it("tells the listener when the terminal changed a setting, and not before", async () => {
    const seen: any[] = [];
    const stop = watchSettings("http://a", (s) => seen.push(s));
    await flush(10);                       // first look: remembers the revision
    await flush();
    expect(seen).toEqual([]);
    revision = 2; saved = { lean_approval_mode: "never" };
    await flush();
    expect(seen).toEqual([{ lean_approval_mode: "never" }]);
    await flush();
    expect(seen.length).toBe(1);           // same revision: nothing more
    stop();
  });

  it("does not report a change this window saved itself", async () => {
    const seen: any[] = [];
    const stop = watchSettings("http://b", (s) => seen.push(s));
    await flush(10);
    revision = 2;
    noteOwnRevision("http://b", 2);
    await flush();
    expect(seen).toEqual([]);
    stop();
  });

  it("stops polling when the last listener leaves", async () => {
    const stop = watchSettings("http://c", () => {});
    await flush(10);
    const calls = (globalThis as any).fetch.mock.calls.length;
    stop();
    await flush(POLL_MS * 3);
    expect((globalThis as any).fetch.mock.calls.length).toBe(calls);
  });

  it("does not skip another look's change that came just before this window's own save", async () => {
    const seen: any[] = [];
    const stop = watchSettings("http://d", (s) => seen.push(s));
    await flush(10);
    revision = 3; saved = { lean_approval_mode: "never" };   // the terminal saved (2), then this window saved (3)
    noteOwnRevision("http://d", 3);
    await flush();
    expect(seen.length).toBe(1);                              // re-read, so the terminal's change is not lost
    stop();
  });
});
