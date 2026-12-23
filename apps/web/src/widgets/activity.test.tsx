import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { commandKind, commandOutput, plainLabel, stepWords } from "../lean/steps";
import { alreadyTold, runToRecover } from "../dashboard/recoveredRun";
import { ActivityView, collectActivity, stepRows, type ActivityItem } from "./Activity";
import { spoken, traceSummary } from "./TraceView";
import { whoWorks, workStatus } from "./work";

const step = (name: string, label: string, more: Partial<ActivityItem> = {}): ActivityItem => ({ id: `${name}-${label}`, agent: "Echo", name, label, status: "done", output: "x", startedAt: 1, turn: 1, ...more });
const context = { live: null, title: "Fix the price", people: [], assistant: "Echo", onStop() {}, onChanged() {}, onOpenAddress() {} };
const html = (items: ActivityItem[]) => renderToStaticMarkup(<ActivityView items={items} active={false} apiBase="" sessionId="s" replyId="" context={context} />);

describe("steps in plain words", () => {
  it("never shows a call, also in chats saved before", () => {
    expect(plainLabel(step("find_tools", "find_tools(query=make a page)"))).toBe("Looked for the right tool");
    expect(plainLabel(step("find_tools", "find_tools(query=make a page)", { status: "running" }))).toBe("Looking for the right tool");
    expect(plainLabel(step("mcp__calendar__list_events", "mcp__calendar__list_events(day=monday)"))).toBe("Used list events from calendar");
    expect(plainLabel(step("viewport", "viewport"))).toBe("Used viewport");
  });
  it("says what a finished step did, and keeps a failed one as not done", () => {
    expect(stepWords(step("file_edit", "Editing price.py", { doneLabel: "Edited price.py", summary: "+1 −1 lines" }))).toEqual({ title: "Edited price.py", detail: "+1 −1 lines" });
    expect(stepWords(step("file_edit", "Editing price.py", { doneLabel: "Edited price.py", status: "failed" }))).toEqual({ title: "Editing price.py", detail: "Did not finish" });
  });
  it("says who stopped a command, and that a question was left open", () => {
    expect(stepWords(step("terminal", "Running `make`", { status: "failed", output: "[exit code -15 · 11.0s · this PC · /shop]\n[stderr]\nStopped by the user: the command and everything it started were ended." })).detail).toBe("Stopped by you · make · on this PC");
    expect(stepWords(step("ask_user", "Asking you: Which colour?", { status: "failed" })).detail).toBe("It stopped before you answered");
  });
  it("says why a command was not run, without ids", () => {
    const output = "Not run: Resource project:abc is held: a process another chat started is still running (work work_1, terminal, from another chat). Wait for it to finish.";
    expect(stepWords(step("terminal", "Running `make`", { status: "failed", summary: "Failed: Not run: Resource", output }))).toEqual({ title: "Did not run a command", detail: "A process another chat started is still running · make" });
  });
  it("counts checks", () => {
    const run = (summary: string, status: ActivityItem["status"] = "done") => stepWords(step("terminal", "Running `pytest -q`", { doneLabel: "Ran `pytest -q`", summary, status, where: "in sandbox" }));
    expect(run("Tests: 4 passed, 2 failed")).toEqual({ title: "Ran the checks: 2 of 6 failed", detail: "pytest -q · in sandbox" });
    expect(run("Tests: 1,204 passed").title).toBe("Ran the checks: all 1204 passed");
    expect(run("Done · built")).toEqual({ title: "Ran the checks", detail: "pytest -q · in sandbox" });
    // Saved for a command that ended with an error: the present-tense label and the first line of the output.
    const ended = (output: string) => stepWords(step("terminal", "Running `python3 check.py`", { status: "failed", summary: "Failed: [exit code 1 · 1.2s · this PC · /shop]", output }));
    expect(ended("[exit code 1 · 1.2s · this PC · /shop]\nE assert -3 == 0\n2 failed, 4 passed in 1.20s")).toEqual({ title: "Ran the checks: 2 of 6 failed", detail: "python3 check.py · on this PC" });
    expect(ended("[exit code 1 · 1.2s · this PC · /shop]\nport 34514 failed")).toEqual({ title: "Ran a command", detail: "Ended with an error (code 1) · python3 check.py · on this PC" });
  });
  it("names a command only when its words leave no doubt", () => {
    const kind = { checks: ["pytest -q", "cd shop && npm test", "npm run lint 2>&1 | tail -5", "python3 -m pytest tests"], install: ["npm install", "pip install -r requirements.txt", "uv sync"],
      "": ["python3 check.py", "npm run build", "pytest --version", "npm install && rm -rf dist", "echo pytest", "pytest; rm x", "npm install $(cat list)"] };
    for (const [expected, commands] of Object.entries(kind)) for (const command of commands) expect([command, commandKind(command)]).toEqual([command, expected]);
  });
  it("tells a preview from another command in the background, without the notes for the model", () => {
    const output = (printed: string) => `[started in the background (it keeps running) · process ab12 · this PC · /shop]\nOutput so far:\n${printed}\nCheck on it with process_output (process_id=ab12); stop it with process_stop. Don't start it again.`;
    const words = (printed: string) => stepWords(step("terminal", "Running `cd web && npm run dev`", { summary: "Still running in the background", output: output(printed) }));
    expect(words("Local: http://localhost:5173/")).toEqual({ title: "Started a preview", detail: "npm run dev · on this PC" });
    expect(words("(no output yet)").title).toBe("Started a command in the background");
    expect(commandOutput(output("Local: x")).text).toBe("Local: x");
  });
  it("does not say that a declined command ran", () => {
    expect(stepWords(step("terminal", "Running `rm -r old`", { status: "failed", summary: "Failed: declined", output: "The owner declined this action." }))).toEqual({ title: "A command did not finish", detail: "rm -r old" });
  });
});

describe("Activity", () => {
  it("joins reads and edits in a row, but never a delete or a failed step", () => {
    const rows = stepRows([step("file_edit", "a"), step("file_write", "b"), step("file_delete", "c"), step("file_edit", "d"), step("file_edit", "e", { status: "failed" })]);
    expect(rows.map(row => row.items.length)).toEqual([2, 1, 1, 1]);
  });
  it("keeps the steps of an earlier request apart from the newest", () => {
    const said = (id: string, at: number) => ({ messageId: id, agent: { id: "echo", name: "Echo" }, status: "done", segments: [{ kind: "tool", id, name: "file_read", label: `Read ${id}`, status: "done", output: "", startedAt: at }] }) as any;
    expect(collectActivity([undefined, said("a", 1), undefined, said("b", 2), said("c", 3)]).map(item => item.turn)).toEqual([1, 2, 2]);
    const page = html([step("file_read", "Read old.py", { turn: 1 }), step("terminal", "Ran `ls`", { turn: 2 })]);
    expect(page).toContain("1 step<");
    expect(page).toContain("Earlier in this chat");
  });
  it("opens a failed step with the end of what it printed, and says so when nothing happened yet", () => {
    const page = html([step("terminal", "Ran `pytest`", { status: "failed", output: Array.from({ length: 40 }, (_, n) => `line ${n}`).join("\n") })]);
    expect(page).toContain("line 39");
    expect(page.includes("line 3\n")).toBe(false);
    expect(page).toContain("Show everything it printed");
    expect(html([])).toContain("Nothing yet.");
  });
  it("names people and states in words", () => {
    expect(whoWorks("code", [], "Echo")).toBe("Echo");
    expect(whoWorks("jarvis", [{ id: "jarvis", name: "Jarvis" }])).toBe("Jarvis");
    expect(workStatus("interrupted")).toBe("Stopped by a restart");
    expect(spoken(41_000)).toBe("41 s");
    expect(spoken(125_000)).toBe("2 min 5 s");
    const span = (name: string, parent: string, ms: number) => ({ name, id: name, parent, start_ms: 0, duration_ms: ms, status: "ok", attrs: {} });
    expect(traceSummary({ trace_id: "t", message_id: "m", agent: "Echo", spans: [span("reply", "", 40_000), span("model.call", "r", 30_000), span("tool.run", "r", 10_000)] })).toBe("30 s thinking, 10 s working");
  });
});

describe("a run that a restart cut off", () => {
  it("is shown again only while nothing came after it", () => {
    expect(runToRecover([{ id: "a", status: "interrupted" }])?.id).toBe("a");
    expect(runToRecover([{ id: "a", status: "interrupted", continued: true }])).toBe(undefined);
    expect(runToRecover([{ id: "b", status: "completed" }, { id: "a", status: "interrupted" }])).toBe(undefined);
    expect(runToRecover([{ id: "b", status: "completed" }, { id: "a", status: "running" }])?.id).toBe("a");
  });
  it("is told once", () => {
    const told = "EchoSpeak restarted during this run. Nothing was run again.";
    expect(alreadyTold("EchoSpeak restarted during this run. Saved output is available.", [{ kind: "error", message: told }])).toBe(true);
    expect(alreadyTold("EchoSpeak restarted during this run. Saved output is available.", [{ kind: "tool" }])).toBe(false);
    expect(alreadyTold("The model stopped.", [{ kind: "error", message: told }])).toBe(false);
  });
});
