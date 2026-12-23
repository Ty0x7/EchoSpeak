import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountHook } from "./hookHarness";

vi.mock("react", async () => (await import("./hookHarness")).react);
vi.mock("react-dom", () => ({ createPortal: (node: unknown) => node }));

import { StopEverythingButton } from "./StopEverything";

type Mode = "ok" | "error" | "offline" | "silent";
let stop: Mode;
let statusReads: Mode;
let paused: boolean;
let posts: number;

const answer = (mode: Mode, body: unknown, signal?: AbortSignal | null) => {
  if (mode === "offline") return Promise.reject(new TypeError("Failed to fetch"));
  if (mode === "silent") return new Promise<Response>((_, reject) => signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
  return Promise.resolve(new Response(JSON.stringify(body), { status: mode === "ok" ? 200 : 500 }));
};

const elements = (node: any, out: any[] = []): any[] => {
  if (Array.isArray(node)) node.forEach((child) => elements(child, out));
  else if (node && typeof node === "object") { out.push(node); elements(node.props?.children, out); }
  return out;
};
const words = (node: any): string => Array.isArray(node) ? node.map(words).join("")
  : node && typeof node === "object" ? words(node.props?.children) : typeof node === "string" ? node : "";

const mount = async () => {
  const view = mountHook(() => (StopEverythingButton as any)({ apiBase: "http://echo" }));
  await vi.advanceTimersByTimeAsync(100);
  const button = () => elements(view.current).find((el) => el.type === "button" && /stop everything/i.test(el.props["aria-label"] || ""));
  return {
    button,
    alert: () => words(elements(view.current).find((el) => el.props?.role === "alert")),
    async press(label: string) {
      elements(view.current).find((el) => el.type === "button" && words(el) === label).props.onClick();
      await vi.advanceTimersByTimeAsync(100);
    },
    async stop() {
      button().props.onClick();
      await vi.advanceTimersByTimeAsync(100);
      button().props.onClick();
      await vi.advanceTimersByTimeAsync(100);
    },
  };
};

beforeEach(() => {
  vi.useFakeTimers();
  stop = "ok"; statusReads = "ok"; paused = false; posts = 0;
  vi.stubGlobal("document", { body: {} });
  vi.stubGlobal("window", { setTimeout, clearTimeout, setInterval, clearInterval });
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    if (url.endsWith("/stop-status")) return answer(statusReads, { paused, since: 0, running: 0 }, init?.signal);
    posts += 1;
    if (stop === "ok") paused = true;
    return answer(stop, { paused: true }, init?.signal);
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("Stop everything", () => {
  it("needs two clicks, and says nothing when it worked", async () => {
    const view = await mount();
    view.button().props.onClick();
    await vi.advanceTimersByTimeAsync(100);
    expect(posts).toBe(0);
    view.button().props.onClick();
    await vi.advanceTimersByTimeAsync(100);
    expect(posts).toBe(1);
    expect(view.alert()).toBe("");
    expect(view.button()).toBeUndefined(); // the paused notice takes over
  });

  it("says it did not stop when Echo answers with an error", async () => {
    stop = "error";
    const view = await mount();
    await view.stop();
    expect(view.alert()).toContain("Not stopped. Echo answered with an error (HTTP 500), so your agents may still be running.");
    expect(view.button()).toBeDefined();
  });

  it("says it did not stop when Echo can't be reached", async () => {
    const view = await mount();
    stop = "offline"; statusReads = "offline";
    await view.stop();
    expect(view.alert()).toContain("Not stopped. The app couldn't reach Echo");
  });

  it("says so when Echo never answers, instead of showing Stopping… for ever", async () => {
    stop = "silent";
    const view = await mount();
    await view.stop();
    await vi.advanceTimersByTimeAsync(30000);
    expect(view.alert()).toContain("Not stopped. Echo didn't answer in time");
    expect(view.button().props.disabled).toBe(false);
  });

  it("does not claim failure when only the status read after a stop fails", async () => {
    const view = await mount();
    statusReads = "offline";
    await view.stop();
    expect(view.alert()).toBe("");
    expect(view.button()).toBeUndefined();
  });

  it("says the stop may be incomplete when it paused the agents but ended in an error", async () => {
    stop = "error";
    const view = await mount();
    paused = true;
    await view.stop();
    expect(view.alert()).toContain("The stop may be incomplete.");
  });

  it("Try again stops everything and clears the message", async () => {
    stop = "error";
    const view = await mount();
    await view.stop();
    stop = "ok";
    await view.press("Try again");
    expect(posts).toBe(2);
    expect(view.alert()).toBe("");
  });
});
