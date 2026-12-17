import { describe, expect, it } from "vitest";
import { unlistedModelNotice, windowSave, windowView, type WindowInfo } from "./contextWindow";

const preset: WindowInfo = {
  provider: "localai", model: "Bonsai", configured: 65536, saved: 32768, served: 65536, state: "served", preset: "/x/bonsai.ini",
  choices: [{ tokens: 32768, label: "32K" }, { tokens: 65536, label: "64K" }, { tokens: 131072, label: "128K" }],
};

describe("context length for a model served from a preset", () => {
  it("shows the preset's own size, not the saved number, and its own choices", () => {
    const view = windowView(preset, "localai", 32768);
    expect(view.value).toBe(65536);
    expect(view.tokens).toEqual([32768, 65536, 131072]);
    expect(view.preset).toBe(true);
    expect(view.help).toContain("serving 64K");
    expect(view.help).not.toContain("Match what you set in LM Studio");
  });

  it("says when the server is not serving what the preset says", () => {
    expect(windowView({ ...preset, state: "different", served: 32768 }, "localai", 0).help).toContain("serving 32K, not the size set");
  });

  it("changing it asks the backend to rewrite the preset, as the terminal's /context does", () => {
    const view = windowView(preset, "localai", 32768);
    expect(windowSave(view, 131072)).toEqual({ kind: "preset", path: "/settings/context-window/preset", body: { tokens: 131072 } });
  });
});

describe("context length for other local apps", () => {
  it("saves local.context_length for LM Studio", () => {
    const view = windowView({ provider: "lmstudio", choices: [] }, "lmstudio", 16384);
    expect(view).toMatchObject({ preset: false, value: 16384 });
    expect(windowSave(view, 65536)).toEqual({ kind: "setting", patch: { local: { context_length: 65536 } } });
  });

  it("uses Ollama's own choices and says what is served", () => {
    const view = windowView({ provider: "ollama", state: "served", served: 32768, choices: [{ tokens: 16384, label: "16K" }, { tokens: 32768, label: "32K" }] }, "ollama", 32768);
    expect(view.tokens).toEqual([16384, 32768]);
    expect(view.help).toContain("serving 32K");
  });
});

describe("a saved model the app doesn't list", () => {
  it("is a notice, with nothing saved", () => {
    expect(unlistedModelNotice(["a", "b"], "gone", "LM Studio")).toContain("Nothing was changed");
    expect(unlistedModelNotice(["a", "b"], "a", "LM Studio")).toBe("");
    expect(unlistedModelNotice([], "gone", "LM Studio")).toBe("");
    expect(unlistedModelNotice(null, "gone", "LM Studio")).toBe("");
  });
});
