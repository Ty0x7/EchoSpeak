import { describe, expect, it } from "vitest";
import { adoptLegacy } from "./useSavedSetting";

describe("first run after the upgrade: the app's own saved choices", () => {
  it("read aloud stays off unless it was on in both places", () => {
    expect(adoptLegacy("voice_read_aloud", true, true, "false")).toBe(false);   // terminal on, app off: off
    expect(adoptLegacy("voice_read_aloud", true, true, null)).toBe(false);      // app never chose: off
    expect(adoptLegacy("voice_read_aloud", true, true, "true")).toBeUndefined(); // both on: nothing to change
    expect(adoptLegacy("voice_read_aloud", false, false, "true")).toBeUndefined(); // never turned on from the app
  });
  it("effort and thinking carry the app's choice over once, when nothing is saved yet", () => {
    expect(adoptLegacy("chat_reasoning_effort", "medium", false, "high")).toBe("high");
    expect(adoptLegacy("chat_thinking_enabled", true, false, "false")).toBe(false);
    expect(adoptLegacy("chat_reasoning_effort", "medium", true, "high")).toBeUndefined(); // already saved: kept
    expect(adoptLegacy("chat_reasoning_effort", "medium", false, "bogus")).toBeUndefined();
    expect(adoptLegacy("chat_reasoning_effort", "medium", false, null)).toBeUndefined();
  });
});
