import { describe, expect, it } from "vitest";
import { emptyLive, leanReducer } from "./liveReducer";
import type { LeanEvent } from "./types";

// Card H3: the owner watched the context meter drop 98% → 68% with no word why (TURN-2245.md section 6). The
// backend now emits context_trimmed with the meter before and after; the chat shows it as one note.
const run = (events: LeanEvent[]) => events.reduce(leanReducer, emptyLive("r1"));
const ev = (rest: Record<string, any>): LeanEvent => ({ request_id: "r1", message_id: "m1", agent_id: "echo", at: 100, ...rest }) as LeanEvent;
const start = ev({ type: "agent_start", agent: { id: "echo", name: "Echo" } });
const notes = (state: ReturnType<typeof run>) =>
  state.messages.m1.segments.filter((s) => s.kind === "note").map((s) => (s as { text: string }).text);

describe("context trimmed", () => {
  it("shows a trim as one note with the meter before and after", () => {
    const state = run([start, ev({ type: "context_trimmed", kind: "trim", before: 12452, after: 11305, window: 16384,
      results: 3, text: "Context 76% → 69%: 3 older tool results shortened to fit" })]);
    // Before: the event was not in the allow-list, so nothing showed.
    expect(notes(state)).toEqual(["Context 76% → 69%: 3 older tool results shortened to fit"]);
    expect((state.messages.m1.segments[0] as { at?: number }).at).toBe(100000);
  });

  it("gives a summary's note the numbers instead of adding a second line", () => {
    const state = run([start, ev({ type: "context_compacted", steps: 4 }), ev({ type: "context_trimmed", kind: "summary",
      before: 16056, after: 11141, window: 16384, text: "Context 98% → 68%: earlier steps summarized to fit" })]);
    expect(notes(state)).toEqual(["Context 98% → 68%: earlier steps summarized to fit"]);
  });

  it("writes the numbers itself when the event has no text", () => {
    const state = run([start, ev({ type: "context_trimmed", kind: "trim", before: 12452, after: 11305, window: 16384 })]);
    expect(notes(state)).toEqual(["Context 76% → 69%: trimmed to fit"]);
  });

  it("keeps one trim line per turn: a later trim updates it", () => {
    // The 16K probe turn showed 16 lines in 17 calls; a later trim in the turn replaces the line already shown.
    const state = run([start,
      ev({ type: "context_trimmed", kind: "trim", before: 12452, after: 11305, window: 16384,
        text: "Context 76% → 69%: 3 older tool results shortened to fit" }),
      ev({ type: "context_trimmed", kind: "trim", before: 13899, after: 11676, window: 16384, trims: 9, replaces: true,
        text: "Context kept under 16K: trimmed 9 times this turn (now 71%)" }),
      ev({ type: "context_compacted", steps: 4 }),
      ev({ type: "context_trimmed", kind: "summary", before: 16056, after: 11141, window: 16384,
        text: "Context 98% → 68%: earlier steps summarized to fit" })]);
    expect(notes(state)).toEqual(["Context kept under 16K: trimmed 9 times this turn (now 71%)",
      "Context 98% → 68%: earlier steps summarized to fit"]);
  });

  it("keeps each agent turn's trim line in its own message", () => {
    const trim = { type: "context_trimmed", kind: "trim", before: 12452, after: 11305, window: 16384,
      text: "Context 76% → 69%: 3 older tool results shortened to fit" };
    const state = run([start, ev(trim),
      ev({ message_id: "m2", type: "agent_start", agent: { id: "echo", name: "Echo" } }), ev({ message_id: "m2", ...trim })]);
    expect(notes(state)).toEqual([trim.text]);
    expect(state.messages.m2.segments.filter((s) => s.kind === "note").length).toBe(1);
  });
});
