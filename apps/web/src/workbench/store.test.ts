import { describe, expect, it, vi } from "vitest";
import { contextKey, homeOf, previewUrl, useWorkbench } from "./store";

function reset() {
  useWorkbench.setState({ context: { project_id: "project-a", external_session_id: "" }, tabs: [], active: "activity", home: "activity", tabOf: {}, presented: false, rightOpen: false, bottomOpen: false, detailsOpen: false, terminalIds: {}, closedIn: [], unseen: false, meter: { session_id: "chat-1", used: 0, window: 0, model: "" } });
}

describe("workspace identity and surfaces", () => {
  it("clears resource tabs when the project or owned agent worktree changes", () => {
    reset();
    useWorkbench.getState().open("file", { path: "src/app.ts", title: "app.ts" });
    useWorkbench.getState().setContext({ project_id: "project-a", external_session_id: "owned-session" });
    expect(useWorkbench.getState().tabs).toEqual([]);
    expect(useWorkbench.getState().active).toBe("activity");
  });
  it("does not duplicate tabs and keeps adjacent tabs after closing", () => {
    reset();
    const state = useWorkbench.getState();
    state.open("files"); state.open("files"); state.open("diff"); state.close("diff");
    expect(useWorkbench.getState().tabs.map(tab => tab.id)).toEqual(["files"]);
    expect(useWorkbench.getState().active).toBe("files");
  });
  it("keeps terminal responses bound to the context where creation began", () => {
    reset();
    const original = useWorkbench.getState().context;
    useWorkbench.getState().setContext({ project_id: "project-b", external_session_id: "" });
    useWorkbench.getState().addTerminal("terminal-a", original);
    expect(useWorkbench.getState().terminalIds[contextKey(original)]).toEqual(["terminal-a"]);
    expect(useWorkbench.getState().terminalIds[contextKey(useWorkbench.getState().context)]).toBe(undefined);
  });
  it("goes straight to Activity, without a list to choose from first", () => {
    reset();
    useWorkbench.getState().toggleRight();
    expect(useWorkbench.getState().rightOpen).toBe(true);
    expect(useWorkbench.getState().active).toBe("activity");
  });
});

describe("three fixed tabs and the owner's tools", () => {
  const state = () => useWorkbench.getState();
  const chat = (session_id: string) => state().setMeter({ session_id, used: 0, window: 0, model: "" });
  it("adds a tab for a tool only", () => {
    reset();
    for (const kind of ["research", "results", "artifact", "screen", "activity"] as const) state().open(kind);
    expect(state().tabs).toEqual([]);
    state().open("terminal");
    expect(state().tabs.map(tab => tab.id)).toEqual(["terminal"]);
    expect([homeOf("artifact"), homeOf("screen"), homeOf("research"), homeOf("terminal")]).toEqual(["results", "results", "research", ""]);
  });
  it("goes back to the fixed tab the owner came from when a tool closes", () => {
    reset();
    state().select("research"); state().open("browser"); state().close("browser");
    expect(state().active).toBe("research");
  });
  it("remembers the fixed tab of each chat, and a result comes back as its list", () => {
    reset();
    state().select("research");
    chat("chat-2");
    expect(state().active).toBe("activity");
    state().open("artifact");
    chat("chat-1");
    expect(state().active).toBe("research");
    chat("chat-2");
    expect(state().active).toBe("results");
  });
  it("still knows the tab after the app was closed, and ignores broken data", async () => {
    const saved: Record<string, string> = {};
    vi.stubGlobal("localStorage", { getItem: (key: string) => saved[key] ?? null, setItem: (key: string, value: string) => { saved[key] = value; } });
    reset();
    state().select("research");
    const key = Object.keys(saved)[0];
    vi.resetModules();
    const again = (await import("./store")).useWorkbench;
    again.getState().setMeter({ session_id: "chat-1", used: 0, window: 0, model: "" });
    expect(again.getState().active).toBe("research");
    saved[key] = '{"chat-1":"device"}';
    vi.resetModules();
    const third = (await import("./store")).useWorkbench;
    third.getState().setMeter({ session_id: "chat-1", used: 0, window: 0, model: "" });
    expect(third.getState().active).toBe("activity");
    vi.unstubAllGlobals();
  });
  it("keeps the owner's tool in front when the chat changes", () => {
    reset();
    state().open("files"); chat("chat-2");
    expect(state().active).toBe("files");
  });
  it("the Activity button opens on Activity and closes again", () => {
    reset();
    state().select("research"); state().closeRight(); state().toggleActivity();
    expect([state().rightOpen, state().active]).toEqual([true, "activity"]);
    state().toggleActivity();
    expect(state().rightOpen).toBe(false);
  });
  it("the Activity button opens the result that is waiting behind it", () => {
    reset();
    state().open("files"); state().closeRight(); state().present("artifact"); state().toggleActivity();
    expect([state().rightOpen, state().active, state().unseen]).toEqual([true, "artifact", false]);
  });
});

describe("the panel never opens itself after the owner closed it", () => {
  const state = () => useWorkbench.getState();
  const chat = (session_id: string) => state().setMeter({ session_id, used: 0, window: 0, model: "" });
  it("notes activity with a dot and stays closed", () => {
    reset();
    state().notice();
    expect([state().rightOpen, state().unseen]).toEqual([false, true]);
    state().toggleRight();
    expect([state().rightOpen, state().unseen]).toEqual([true, false]);
  });
  it("presents a new artifact when the panel was not closed by the owner", () => {
    reset();
    state().present("artifact");
    expect([state().rightOpen, state().active]).toEqual([true, "artifact"]);
  });
  it.each(["toggle", "close button"])("keeps an artifact behind the button after a close by %s, and shows it on reopening", how => {
    reset();
    state().open("files");
    if (how === "toggle") state().toggleRight(); else state().closeRight();
    state().present("artifact"); state().present("artifact");
    expect([state().rightOpen, state().unseen]).toEqual([false, true]);
    state().toggleRight();
    expect([state().rightOpen, state().active]).toEqual([true, "artifact"]);
    chat("chat-2"); chat("chat-1"); state().closeRight(); state().toggleRight(); state().present("artifact"); // reopening lifts the close
    expect(state().active).toBe("artifact");
  });
  it("remembers the close per conversation, and a click still opens", () => {
    reset();
    state().open("files"); state().closeRight();
    state().setMeter({ session_id: "chat-2", used: 0, window: 0, model: "" });
    state().present("artifact");
    expect(state().rightOpen).toBe(true);
    state().closeRight();
    state().setMeter({ session_id: "chat-1", used: 0, window: 0, model: "" });
    state().present("artifact");
    expect(state().rightOpen).toBe(false);
    state().open("artifact");
    expect(state().rightOpen).toBe(true);
  });
  it("does not take the owner off the tab they are reading for a new version", () => {
    reset();
    state().present("artifact"); state().select("activity"); state().present("artifact");
    expect([state().active, state().unseen]).toEqual(["activity", true]); // a dot on Results
    state().select("research");
    expect(state().unseen).toBe(true);
    state().select("results");
    expect(state().unseen).toBe(false);
  });
  it("does not take the owner off a tool for a first result", () => {
    reset();
    state().open("files"); state().present("artifact");
    expect([state().active, state().unseen]).toEqual(["files", true]);
  });
});

describe("opaque local preview boundary", () => {
  it("permits only loopback dev servers on a different port from the API", () => {
    expect(previewUrl("http://127.0.0.1:3000", "http://localhost:8000")).toBe("http://127.0.0.1:3000/");
    for (const value of ["http://127.0.0.1:8000/settings", "http://localhost:8000", "https://example.com", "javascript:alert(1)", "file:///C:/secret", "http://user:secret@localhost:3000"]) {
      expect(previewUrl(value, "http://127.0.0.1:8000")).toBeNull();
    }
  });
});
