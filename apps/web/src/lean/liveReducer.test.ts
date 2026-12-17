import { describe, expect, it } from "vitest";
import { emptyLive, isLeanEvent, leanReducer, messageFromTimeline } from "./liveReducer";
import type { LeanEvent } from "./types";

const run = (events: LeanEvent[]) => events.reduce(leanReducer, emptyLive("r1"));
const base = { request_id: "r1", message_id: "m1", agent_id: "echo" };

describe("lean live reducer", () => {
  it("shows a run the owner stopped as stopped, not failed; a real error still fails", () => {
    const stopped = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "agent_token", ...base, step: 1, data: "Partial answer" },
      { type: "agent_done", ...base, text: "Partial answer", success: false, error: "cancelled" },
    ] as LeanEvent[]);
    expect(stopped.messages.m1.status).toBe("done");
    const broken = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "agent_done", ...base, text: "", success: false, error: "The model request failed" },
    ] as LeanEvent[]);
    expect(broken.messages.m1.status).toBe("failed");
  });

  it("keeps a finished answer in place and adds the review note under it (no erase, no second draft)", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "chat", name: "gemma" } },
      { type: "reasoning_delta", ...base, step: 2, text: "plan" },
      { type: "agent_token", ...base, step: 2, data: "Ships 3 Nov ([a](https://made-up.example/r))." },
      { type: "text_replace", ...base, step: 2, text: "Ships 3 Nov (a)." },
      { type: "answer_note", ...base, step: 2, note: "Unverified links removed (made-up.example)." },
      { type: "agent_done", ...base, text: "Ships 3 Nov (a).", success: true },
    ] as LeanEvent[]);
    const msg = state.messages.m1;
    expect(msg.segments.map((s) => s.kind)).toEqual(["thinking", "text", "note"]);
    expect((msg.segments[1] as { text: string }).text).toBe("Ships 3 Nov (a).");
    expect(isLeanEvent({ type: "answer_note", ...base } as LeanEvent) && isLeanEvent({ type: "answer_continue", ...base } as LeanEvent)).toBe(true);
  });

  it("keeps where a terminal command ran on the step", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "tool_start", ...base, step: 1, id: "t1", name: "terminal", label: "Running `ls`" },
      { type: "tool_end", ...base, step: 1, id: "t1", name: "terminal", ok: true, output: "a", summary: "Done", where: "in sandbox" },
    ] as LeanEvent[]);
    expect((state.messages.m1.segments[0] as { where?: string }).where).toBe("in sandbox");
  });

  it("keeps thinking, tools, and text in the order they streamed", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "reasoning_delta", ...base, step: 1, text: "plan " },
      { type: "reasoning_delta", ...base, step: 1, text: "it" },
      { type: "tool_start", ...base, step: 1, id: "t1", name: "web_search", label: "Searching" },
      { type: "tool_end", ...base, step: 1, id: "t1", name: "web_search", ok: true, output: "hits" },
      { type: "agent_token", ...base, step: 2, data: "Hello " },
      { type: "agent_token", ...base, step: 2, data: "there" },
      { type: "agent_done", ...base, text: "Hello there", success: true },
    ]);
    const msg = state.messages.m1;
    expect(msg.segments.map((s) => s.kind)).toEqual(["thinking", "tool", "text"]);
    expect([msg.segments[0].kind, (msg.segments[0] as { text: string }).text]).toEqual(["thinking", "plan it"]);
    expect(Boolean((msg.segments[0] as { endedAt?: number }).endedAt)).toBe(true);
    expect([(msg.segments[1] as { status: string }).status, (msg.segments[1] as { output: string }).output]).toEqual(["done", "hits"]);
    expect((msg.segments[2] as { text: string }).text).toBe("Hello there");
    expect(msg.status).toBe("done");
  });

  it("shows steering, autonomous approvals and held actions inside the running message", () => {
    const state = run([
      { type: "run_start", request_id: "r1", execution_id: "e1", autonomous: true },
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "auto_approved", ...base, step: 1, note: "Allowed automatically (autonomous mode): Control the mouse and keyboard" },
      { type: "approval_held", ...base, step: 2, tool_call_id: "c9", tool: "file_delete", summary: "Delete notes.txt", reason: "this can delete or overwrite work" },
      { type: "steer_applied", ...base, step: 3, id: "s1", text: "only under $1000" },
    ]);
    expect(state.autonomous).toBe(true);
    const segs = state.messages.m1.segments;
    expect(segs.map((s) => s.kind)).toEqual(["note", "approval", "note"]);
    expect((segs[1] as { decision: string }).decision).toBe("held");
    expect((segs[2] as { text: string }).text).toBe("You added: only under $1000");
    // Reloaded from the saved timeline, a steer reads the same.
    const saved = messageFromTimeline({ messageId: "m1", agentId: "echo", agentName: "Echo", text: "Done", at: 1, timeline: [
      { kind: "steer", step: 3, text: "only under $1000" },
      { kind: "approval", step: 2, id: "held_1", tool: "file_delete", summary: "Delete notes.txt", reason: "x", decision: "held" },
    ] });
    expect(saved.segments.some((s) => s.kind === "note" && (s as { text: string }).text === "You added: only under $1000")).toBe(true);
    expect(saved.segments.some((s) => s.kind === "approval" && (s as { decision: string }).decision === "held")).toBe(true);
  });

  it("keeps research workers' live state on their tool row, and after a reload", () => {
    const workers = { kind: "workers", budget: 120000, used: 2400, stop_reason: "", workers: [
      { id: "wk1", index: 1, goal: "Pixel battery", status: "done", steps: 2, tools: 1, tokens: 1200, elapsed_s: 4, confidence: "high",
        answer: "30h", note: "", activity: "", sources: [{ url: "https://a.example", title: "A", opened: true }], open_questions: [] },
    ] };
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "tool_start", ...base, step: 1, id: "t1", name: "spawn_workers", label: "Research workers" },
      { type: "tool_state", ...base, step: 1, id: "t1", state: workers },
      { type: "tool_end", ...base, step: 1, id: "t1", name: "spawn_workers", ok: true, output: "findings" },
    ]);
    const tool = state.messages.m1.segments[0] as { state?: { workers: { status: string }[] } };
    expect(tool.state?.workers[0].status).toBe("done");
    const saved = messageFromTimeline({ messageId: "m1", agentId: "echo", agentName: "Echo", text: "x", at: 1, timeline: [
      { kind: "tool", step: 1, id: "t1", name: "spawn_workers", label: "Research workers", status: "done", output: "f", state: workers },
    ] });
    expect((saved.segments[0] as { state?: { kind: string } }).state?.kind).toBe("workers");
  });

  it("shows which model smart model choice picked, and why, under the reply", () => {
    const note = "Model: qwen3.6 (ollama) instead of gemma-4 (lmstudio). qwen3.6: 9 of 10 coding tasks done with proof here.";
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" }, model_route: note },
      { type: "agent_token", ...base, step: 1, data: "Fixed." },
    ]);
    const msg = state.messages.m1;
    expect(msg.segments.map((s) => s.kind)).toEqual(["note", "text"]);
    expect((msg.segments[0] as { text: string }).text).toBe(note);
  });

  it("separates replies from different agents in one turn", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "scout", name: "Scout" } },
      { type: "agent_token", ...base, step: 1, data: "A" },
      { type: "agent_start", request_id: "r1", message_id: "m2", agent_id: "forge", agent: { id: "forge", name: "Forge" } },
      { type: "agent_token", request_id: "r1", message_id: "m2", agent_id: "forge", step: 1, data: "B" },
    ]);
    expect(state.order).toEqual(["m1", "m2"]);
    expect(state.messages.m2.agent.name).toBe("Forge");
  });

  it("shows A -> B -> A as three messages in the order they happened", () => {
    const a1 = { request_id: "r1", message_id: "a1", agent_id: "echo" };
    const b = { request_id: "r1", message_id: "b1", agent_id: "scout" };
    const a2 = { request_id: "r1", message_id: "a2", agent_id: "echo" };
    const state = run([
      { type: "agent_start", ...a1, agent: { id: "echo", name: "Echo" } },
      { type: "agent_token", ...a1, step: 1, data: "Asking Scout." },
      { type: "tool_start", ...a1, step: 1, id: "d1", name: "delegate_to_agent", label: "Handing to Scout" },
      { type: "tool_end", ...a1, step: 1, id: "d1", name: "delegate_to_agent", ok: true, output: "Handed to Scout." },
      { type: "agent_done", ...a1, text: "Asking Scout.", success: true, handoff: true },
      { type: "delegation", request_id: "r1", from: "echo", to: "scout" },
      { type: "agent_start", ...b, agent: { id: "scout", name: "Scout" } },
      { type: "reasoning_delta", ...b, step: 1, text: "looking" },
      { type: "agent_token", ...b, step: 1, data: "Found it." },
      { type: "agent_done", ...b, text: "Found it.", success: true },
      { type: "agent_start", ...a2, agent: { id: "echo", name: "Echo" }, continues: true },
      { type: "reasoning_delta", ...a2, step: 2, text: "wrap up" },
      { type: "agent_token", ...a2, step: 2, data: "Done." },
      { type: "agent_done", ...a2, text: "Done.", success: true },
    ]);
    expect(state.order).toEqual(["a1", "b1", "a2"]);
    expect(state.order.map((id) => state.messages[id].agent.id)).toEqual(["echo", "scout", "echo"]);
    expect(state.order.map((id) => state.messages[id].text)).toEqual(["Asking Scout.", "Found it.", "Done."]);
    // Each message carries only its own thinking and tools.
    expect(state.messages.a1.segments.map((s) => s.kind)).toEqual(["text", "tool"]);
    expect(state.messages.b1.segments.map((s) => s.kind)).toEqual(["thinking", "text"]);
    expect(state.messages.a2.segments.map((s) => s.kind)).toEqual(["thinking", "text"]);
    expect(state.order.every((id) => state.messages[id].status === "done")).toBe(true);
  });

  it("drops a continuation that ended with nothing to add", () => {
    const a2 = { request_id: "r1", message_id: "a2", agent_id: "echo" };
    const state = run([
      { type: "agent_start", ...base, agent: { id: "scout", name: "Scout" } },
      { type: "agent_done", ...base, text: "Found it.", success: true },
      { type: "agent_start", ...a2, agent: { id: "echo", name: "Echo" }, continues: true },
      { type: "agent_done", ...a2, text: "", success: true, empty: true },
    ]);
    expect(state.order).toEqual(["m1"]);
    expect("a2" in state.messages).toBe(false);
  });

  it("tracks approvals through their decision", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "approval_request", ...base, id: "a1", tool: "file_delete", summary: "Deleting x", reason: "danger" },
      { type: "approval_resolved", ...base, id: "a1", decision: "allow" },
    ]);
    const seg = state.messages.m1.segments[0] as { kind: string; decision: string };
    expect([seg.kind, seg.decision]).toEqual(["approval", "allow"]);
  });

  it("keeps whether For this chat can apply to an approval", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "approval_request", ...base, id: "a1", tool: "computer_action", summary: "Click", reason: "web", grantable: false },
      { type: "approval_request", ...base, id: "a2", tool: "computer_action", summary: "Click", reason: "screen", grantable: true },
    ]);
    const [first, second] = state.messages.m1.segments as { grantable?: boolean }[];
    expect([first.grantable, second.grantable]).toEqual([false, undefined]);
  });

  it("only claims lean events", () => {
    expect(isLeanEvent({ type: "agent_token", data: "x" })).toBe(false);
    expect(isLeanEvent({ type: "agent_token", message_id: "m", data: "x" })).toBe(true);
    expect(isLeanEvent({ type: "final", runtime: "lean" })).toBe(true);
    expect(isLeanEvent({ type: "final" })).toBe(false);
  });

  it("rebuilds a persisted timeline after reload", () => {
    const msg = messageFromTimeline({
      messageId: "m1",
      agentId: "echo",
      agentName: "Echo",
      text: "Answer",
      at: 1000,
      timeline: [
        { kind: "thinking", step: 1, text: "hmm", at: 1, ended_at: 4 },
        { kind: "tool", step: 1, id: "t", name: "web_search", label: "Searching", status: "done", output: "o", at: 4 },
        { kind: "text", step: 2, text: "Answer", at: 6 },
      ],
    });
    expect(msg.segments.map((s) => s.kind)).toEqual(["thinking", "tool", "text"]);
    const thought = msg.segments[0] as { startedAt: number; endedAt?: number };
    expect((thought.endedAt || 0) - thought.startedAt).toBe(3000);
  });

  it("puts a group job's outcome and continuation notes under the run's last message", () => {
    const m2 = { request_id: "r1", message_id: "m2", agent_id: "forge" };
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "agent_done", ...base, text: "Asked Glados.", success: true },
      { type: "agent_start", ...m2, agent: { id: "forge", name: "Glados" } },
      { type: "agent_token", ...m2, step: 1, data: "Wrote it." },
      { type: "agent_done", ...m2, text: "Wrote it.", success: true },
      { type: "job_continue", request_id: "r1", reason: "no tests yet", agent: "Glados", round: 2 },
      { type: "run_outcome", request_id: "r1", status: "done", summary: "hello.py written and tested." },
    ]);
    expect(isLeanEvent({ type: "run_outcome" })).toBe(true);
    expect(state.messages.m1.outcome).toBe(undefined);
    expect(state.messages.m2.outcome).toEqual({ status: "done", summary: "hello.py written and tested.", reason: undefined });
    const note = state.messages.m2.segments.find((s) => s.kind === "note") as { text: string };
    expect(note.text).toBe("Not done yet: no tests yet. Glados continues.");

    const stopped = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "run_outcome", request_id: "r1", status: "stopped", reason: "it reached the limit of 4 rounds" },
    ]);
    expect(stopped.messages.m1.outcome).toEqual({ status: "stopped", summary: undefined, reason: "it reached the limit of 4 rounds" });
  });

  it("flags a claim no tool backed under the agent's message", () => {
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "agent_token", ...base, step: 1, data: "I've saved it." },
      { type: "text_replace", ...base, step: 1, text: "" },
      { type: "agent_token", ...base, step: 2, data: "Saved in my soul." },
      { type: "claim_unverified", ...base, step: 2, note: "Not verified: no tool call in this reply did this." },
    ]);
    const segs = state.messages.m1.segments;
    expect(segs.filter((s) => s.kind === "text").map((s) => (s as { text: string }).text)).toEqual(["", "Saved in my soul."]);
    expect((segs[segs.length - 1] as { text: string }).text).toBe("Not verified: no tool call in this reply did this.");
  });

  it("shows the lead's task board as a plan note under the message that made it", () => {
    expect(isLeanEvent({ type: "task_board" })).toBe(true);
    const state = run([
      { type: "agent_start", ...base, agent: { id: "echo", name: "Echo" } },
      { type: "task_board", request_id: "r1", tasks: [
        { id: "t1", owner: "Glados", task: "write counter.py", status: "open" },
        { id: "t2", owner: "Echo", task: "run the tests", status: "open" },
      ] },
      { type: "task_board", request_id: "r1", tasks: [] },
    ]);
    const notes = state.messages.m1.segments.filter((s) => s.kind === "note") as { text: string }[];
    expect(notes.map((n) => n.text)).toEqual(["Plan: Glados → write counter.py · Echo → run the tests"]);
  });
});
