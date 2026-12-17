import { describe, expect, it } from "vitest";
import fixtures from "./tasks.fixtures.json";
import { acceptTasks, endLine, header, moreText, oneRow, rowText, taskWindow, type TaskSnapshot } from "./tasks";

describe("Tasks wording is the terminal's wording", () => {
  for (const c of fixtures.cases) {
    it(c.name, () => {
      const snap = c.snapshot as unknown as TaskSnapshot;
      const { rows, more } = taskWindow(snap);
      expect({
        header: header(snap),
        one_row: oneRow(snap),
        end_line: endLine(snap),
        rows: rows.map(rowText),
        status: rows.map((r) => r.status),
        more: more ? moreText(more) : "",
      }).toEqual(c.expect);
    });
  }
});

describe("revisions", () => {
  const a = { list_id: "x", revision: 3, state: "active", items: [] } as unknown as TaskSnapshot;
  it("keeps the newest revision of a list, and a new list replaces", () => {
    expect(acceptTasks(a, { ...a, revision: 2 })).toBe(a);
    const b = { ...a, list_id: "y", revision: 1 } as TaskSnapshot;
    expect(acceptTasks(a, b)).toBe(b);
    expect(acceptTasks(a, null)).toBe(a);
    expect(acceptTasks(a, { items: "no" })).toBe(a);
  });
});

import { emptyLive, isLeanEvent, leanReducer } from "./liveReducer";
import type { LeanEvent } from "./types";

const snapEvent = (rest: Record<string, any>): LeanEvent => ({
  type: "task_list", request_id: "r1", list_id: "tl", revision: 1, state: "active", change: "created", done: 0, total: 2,
  items: [{ n: 1, text: "Read it", status: "in_progress" }, { n: 2, text: "Fix it", status: "pending" }], ...rest,
}) as LeanEvent;

describe("the task_list event in the live state", () => {
  const start = leanReducer(emptyLive("r1"), { type: "agent_start", request_id: "r1", message_id: "m1", agent: { id: "echo", name: "Echo" } } as LeanEvent);

  it("is a lean event even without a message id", () => {
    expect(isLeanEvent(snapEvent({}))).toBe(true);
  });

  it("keeps the newest revision and ignores an older one", () => {
    const one = leanReducer(start, snapEvent({ revision: 2, done: 1 }));
    expect(one.tasks?.revision).toBe(2);
    const stale = leanReducer(one, snapEvent({ revision: 1 }));
    expect(stale).toBe(one);
  });

  it("puts one line under the last message when the list ends, once", () => {
    const live = leanReducer(start, snapEvent({}));
    const stopped = leanReducer(live, snapEvent({ revision: 3, state: "stopped", reason: "step limit", done: 1 }));
    const notes = (state: typeof stopped) => state.messages.m1.segments.filter((s) => s.kind === "note").map((s: any) => s.text);
    expect(notes(stopped)).toEqual(["Tasks 1 of 2 · stopped: step limit · say continue"]);
    const again = leanReducer(stopped, snapEvent({ revision: 4, state: "stopped", reason: "step limit", done: 1 }));
    expect(notes(again)).toEqual(["Tasks 1 of 2 · stopped: step limit · say continue"]);
  });

  it("does nothing for a malformed event", () => {
    expect(leanReducer(start, { type: "task_list", items: "x" } as LeanEvent)).toBe(start);
  });
});

describe("one end line per list and ending, as in the terminal", () => {
  it("a list that stops, resumes and stops again gets one stop line", () => {
    const start = leanReducer(emptyLive("r1"), { type: "agent_start", request_id: "r1", message_id: "m1", agent: { id: "echo", name: "Echo" } } as LeanEvent);
    const ev = (revision: number, state: string) => snapEvent({ revision, state, reason: "step limit", done: 1 });
    let live = leanReducer(start, ev(1, "active"));
    live = leanReducer(live, ev(2, "stopped"));
    live = leanReducer(live, ev(3, "active"));
    live = leanReducer(live, ev(4, "stopped"));
    const notes = live.messages.m1.segments.filter((s) => s.kind === "note");
    expect(notes).toHaveLength(1);
  });
});
