import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountHook } from "./hookHarness";

vi.mock("react", async () => (await import("./hookHarness")).react);
vi.mock("../app/runtime", () => ({
  cloudProviders: ["openai"], listableProviders: ["ollama", "lmstudio"], isLmStudioOnlyLocked: () => false,
  fetchWithTimeout: (url: string, init?: RequestInit) => fetch(url, init),
}));

import { useProviderSettings } from "./useProviderSettings";

type Bound = { provider: string; model: string };
let bound: Record<string, Bound>;
let active: { current: string };
let log: string[];
let switchStatus: number;
let providerDown: boolean;

const mount = async () => {
  const hook = mountHook(() => useProviderSettings({
    apiBase: "http://echo", activeThreadIdRef: active,
    cancelSessionTurn: (session) => { log.push(`cancel ${session}`); },
  }));
  void hook.current.refreshProviderInfo();
  await vi.advanceTimersByTimeAsync(2000);
  expect(log).toEqual([]);
  return hook;
};

beforeEach(() => {
  vi.useFakeTimers();
  bound = { A: { provider: "ollama", model: "model-a" }, B: { provider: "ollama", model: "model-b" } };
  active = { current: "A" };
  log = [];
  switchStatus = 200;
  providerDown = false;
  vi.stubGlobal("window", Object.assign(new EventTarget(), {
    setTimeout: (...args: Parameters<typeof setTimeout>) => setTimeout(...args),
    clearTimeout: (id: number) => clearTimeout(id),
  }));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    if (url.includes("/provider/models")) {
      const provider = new URL(url).searchParams.get("provider");
      return reply(provider === "lmstudio"
        ? { provider, models: ["first-listed", "saved-model"], saved_model: "saved-model", reachable: true }
        : { provider, models: ["model-a", "model-b", "agent-model"], saved_model: "model-a", reachable: true });
    }
    if (url.includes("/provider/switch")) {
      const body = JSON.parse(String(init?.body));
      log.push(`switch ${body.session_id} to ${body.provider}/${body.model}`);
      if (switchStatus === 200) bound[body.session_id] = { provider: body.provider, model: body.model };
      return reply({}, switchStatus);
    }
    const session = String(new URL(url).searchParams.get("session_id"));
    const answer = bound[session];
    if (providerDown) return reply({}, 500);
    await new Promise((resolve) => setTimeout(resolve, 600));
    return reply({ ...answer, base_url: "http://local", binding_revision: 1, session_id: session });
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("only the owner's pick switches a chat's model", () => {
  // The chat's saved state answers before /provider does.
  it("opening a chat that uses another model leaves it alone", async () => {
    const hook = await mount();
    active.current = "B";
    void hook.current.refreshProviderInfo();
    hook.current.seedProviderDraft("ollama", "model-b");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual([]);
    expect(hook.current.providerDraft.model).toBe("model-b");
  });

  // An agent chat whose last run used the agent's own model, not the one the chat is bound to.
  it("a chat whose last run used a different model is not rebound to it", async () => {
    const hook = await mount();
    active.current = "B";
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(700);
    hook.current.seedProviderDraft("ollama", "agent-model");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual([]);
  });

  it("a picked model is applied once, to the open chat", async () => {
    const hook = await mount();
    hook.current.pickModel("ollama", "model-b");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual(["cancel A", "switch A to ollama/model-b"]);
    expect(hook.current.providerInfo?.model).toBe("model-b");
  });

  it("a refresh that lands just after the pick does not undo it", async () => {
    const hook = await mount();
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(500);
    hook.current.pickModel("ollama", "model-b");
    hook.current.seedProviderDraft("ollama", "model-a");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual(["cancel A", "switch A to ollama/model-b"]);
  });

  it("picking only a provider still applies that provider's saved model", async () => {
    const hook = await mount();
    hook.current.pickModel("lmstudio", "");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual(["cancel A", "switch A to lmstudio/saved-model"]);
  });

  it("picking the model already in use changes nothing", async () => {
    const hook = await mount();
    hook.current.pickModel("ollama", "model-a");
    await vi.advanceTimersByTimeAsync(3000);
    hook.current.seedProviderDraft("ollama", "agent-model");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual([]);
  });

  it("a pick never lands on a chat opened right after it", async () => {
    const hook = await mount();
    hook.current.pickModel("ollama", "agent-model");
    await vi.advanceTimersByTimeAsync(100);
    active.current = "B";
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual([]);
    expect(hook.current.providerDraft.model).toBe("model-b");
  });

  it("a pick made while the chat is still opening waits for that chat's own answer", async () => {
    const hook = await mount();
    active.current = "B";
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(100);
    hook.current.pickModel("ollama", "agent-model");
    await vi.advanceTimersByTimeAsync(400);
    expect(log).toEqual([]);
    await vi.advanceTimersByTimeAsync(3000);
    expect(log).toEqual(["cancel B", "switch B to ollama/agent-model"]);
  });

  it("the previous chat's late answer is not shown for the open chat", async () => {
    const hook = await mount();
    active.current = "B";
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(100);
    active.current = "A";
    await vi.advanceTimersByTimeAsync(3000);
    expect(hook.current.providerInfo?.model).toBe("model-a");
    expect(hook.current.providerDraft.model).toBe("model-a");
  });

  it("a refused switch is not repeated by itself, and can be picked again", async () => {
    const hook = await mount();
    switchStatus = 409;
    hook.current.pickModel("ollama", "model-b");
    await vi.advanceTimersByTimeAsync(5000);
    expect(log).toEqual(["cancel A", "switch A to ollama/model-b"]);
    expect(hook.current.providerDraft.model).toBe("model-a");
    expect(hook.current.providerError).toBeTruthy();
    switchStatus = 200;
    hook.current.pickModel("ollama", "model-b");
    await vi.advanceTimersByTimeAsync(3000);
    expect(log.length).toBe(4);
    expect(hook.current.providerInfo?.model).toBe("model-b");
    expect(hook.current.providerError).toBeNull();
  });

  // The chat's own model details never arrive, so the pick can't be applied yet.
  const pickWhileDown = async () => {
    const hook = await mount();
    active.current = "B";
    providerDown = true;
    void hook.current.refreshProviderInfo();
    hook.current.seedProviderDraft("ollama", "model-b");
    await vi.advanceTimersByTimeAsync(100);
    hook.current.pickModel("ollama", "agent-model");
    await vi.advanceTimersByTimeAsync(1000);
    expect(hook.current.providerDraft.model).toBe("agent-model");
    return hook;
  };
  const recover = async (hook: Awaited<ReturnType<typeof mount>>) => {
    providerDown = false;
    void hook.current.refreshProviderInfo();
    await vi.advanceTimersByTimeAsync(3000);
  };

  it("a pick that can't be applied expires, and says so", async () => {
    const hook = await pickWhileDown();
    await vi.advanceTimersByTimeAsync(20000);
    expect(hook.current.providerDraft.model).toBe("model-b");
    expect(hook.current.providerError).toMatch(/^Model not changed/);
    await recover(hook);
    expect(log).toEqual([]);
    expect(hook.current.providerInfo?.model).toBe("model-b");
  });

  it("a pick still waiting when a message is sent never stops that message's reply", async () => {
    const hook = await pickWhileDown();
    hook.current.messageSent("B");
    await vi.advanceTimersByTimeAsync(0);
    expect(hook.current.providerDraft.model).toBe("model-b");
    expect(hook.current.providerError).toMatch(/^Model not changed/);
    await recover(hook);
    expect(log).toEqual([]);
    hook.current.messageSent("B"); // the next message clears the notice
    await vi.advanceTimersByTimeAsync(0);
    expect(hook.current.providerError).toBeNull();
  });

  it("a short outage does not lose the pick", async () => {
    const hook = await pickWhileDown();
    await recover(hook);
    expect(log).toEqual(["cancel B", "switch B to ollama/agent-model"]);
    await vi.advanceTimersByTimeAsync(20000);
    expect(hook.current.providerError).toBeNull();
    expect(hook.current.providerDraft.model).toBe("agent-model");
  });
});
