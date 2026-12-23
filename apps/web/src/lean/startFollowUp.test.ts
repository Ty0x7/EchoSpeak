import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import main from "../index.tsx?raw";
import { startFollowUp } from "./startFollowUp";

type Item = { message: string; client_request_id: string; claim_id?: string };
let queues: Record<string, Item[]>;
let open: string;
let running: Set<string>;
let sent: string[];
let claims: number;
let offline: number;
let deleted: boolean;
let broken: boolean;
let kept: string[];
let putBacks: string[];

const start = (session: string, force = false) => startFollowUp({
  apiBase: "http://echo", session, force,
  canStart: () => open === session && !running.has(session),
  send: (message) => { sent.push(`${session}: ${message}`); running.add(session); },
  keep: (item) => { kept.push(`${session}: ${item.message}`); },
});
const item = (message: string): Item => ({ message, client_request_id: `id-${message}` });
const queued = (session: string) => queues[session].map((row) => row.message);

beforeEach(() => {
  vi.useFakeTimers();
  queues = { A: [item("first"), item("second")], B: [] };
  open = "A"; running = new Set(); sent = []; claims = 0; offline = 0; deleted = false; broken = false; kept = []; putBacks = [];
  // The backend's queue: a claim removes the message at once, its answer takes 100 ms.
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url.includes("/claim")) {
      claims += 1;
      const row = queues[new URL(url).searchParams.get("thread_id")!].shift();
      const taken = row ? { ...row, claim_id: `claim-${claims}` } : null;
      await new Promise((resolve) => setTimeout(resolve, 100));
      return new Response(JSON.stringify({ claimed: Boolean(taken), item: taken }));
    }
    if (offline-- > 0) throw new TypeError("Failed to fetch");
    if (deleted) return new Response("{}", { status: 404 });
    if (broken) return new Response("{}", { status: 500 });
    const body = JSON.parse(String(init?.body));
    putBacks.push(body.claim_id);
    const row = { message: body.message, client_request_id: body.client_request_id };
    if (body.claim_id) queues[body.thread_id].unshift(row); else queues[body.thread_id].push(row);
    return new Response("{}");
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("a queued follow-up is always sent or still queued", () => {
  it("starts the oldest one in the open chat", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toEqual(["A: first"]);
    expect(queued("A")).toEqual(["second"]);
  });

  it("goes back to the front when another chat was opened during the claim", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toEqual([]);
    expect(queued("A")).toEqual(["first", "second"]);
  });

  it("claims nothing when another chat is already open", async () => {
    open = "B";
    void start("A");
    await vi.advanceTimersByTimeAsync(1000);
    expect(claims).toBe(0);
  });

  it("waits behind a message the owner sent during the claim", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(50);
    running.add("A");
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toEqual([]);
    expect(queued("A")).toEqual(["first", "second"]);
  });

  it("starts when the owner comes back while it is being put back", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    offline = 1;
    await vi.advanceTimersByTimeAsync(100);
    open = "A";
    void start("A");
    await vi.advanceTimersByTimeAsync(2000);
    expect(sent).toEqual(["A: first"]);
    expect(queued("A")).toEqual(["second"]);
  });

  it("keeps trying to put it back while the backend is unreachable", async () => {
    void start("A", true);
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    offline = 4;
    await vi.advanceTimersByTimeAsync(60000);
    expect(queued("A")).toEqual(["first", "second"]);
    expect(putBacks).toEqual(["claim-1"]); // names the claim, so the backend takes it back only once
    expect(kept).toEqual([]);
  });

  it("hands the text to the owner when it can't be put back, and the chat's queue goes on", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    broken = true;
    await vi.advanceTimersByTimeAsync(60000);
    expect(kept).toEqual(["A: first"]);
    broken = false;
    open = "A";
    void start("A");
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toEqual(["A: second"]);
  });

  it("Run next pressed twice keeps the order when another chat is opened", async () => {
    void start("A", true);
    void start("A", true);
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    await vi.advanceTimersByTimeAsync(1000);
    expect(queued("A")).toEqual(["first", "second"]);
  });

  it("stops trying when the chat was deleted", async () => {
    void start("A");
    await vi.advanceTimersByTimeAsync(50);
    open = "B";
    deleted = true;
    await vi.advanceTimersByTimeAsync(1000);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("two triggers at once start one message, not two", async () => {
    void start("A");
    void start("A");
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toEqual(["A: first"]);
    expect(queued("A")).toEqual(["second"]);
  });
});

describe("index.tsx", () => {
  it("claims follow-ups only through startFollowUp", () => {
    expect(main).not.toContain("/query/queue/claim");
    expect(main.match(/startFollowUp\(\{/g)?.length).toBe(1);
  });

  it("shows a message that could not be put back", () => {
    expect(main).toMatch(/keep: \(item\) => followUps\.keepUnsent\(session, item\)/);
    expect(main).toContain("unsent={followUps.unsent}");
  });

  it("clears the composer only for what was in it: typed text, or a voice transcript", () => {
    const sendText = main.slice(main.indexOf("const sendText = async"), main.indexOf("const recoveredRunsRef"));
    const clears = sendText.split("\n").filter((line) => line.includes('setInput("")')).map((line) => line.trim());
    expect(clears).toEqual(['if (!recovery && (!overrideText || voiceTranscript)) setInput("");']);
  });
});
