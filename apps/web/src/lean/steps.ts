import type { LeanLiveState, LeanMessageData, LeanSegment } from "./types";

/**
 * How an agent's work reads in the chat: consecutive tool steps fold into one
 * line ("Searched the web ×3 · Read 5 pages · Checked prices"), and between
 * steps the agent says what it is doing ("Looking over the results…").
 */

export type ApprovalSeg = Extract<LeanSegment, { kind: "approval" }>;

export function pendingInteractions(live: LeanLiveState | null) {
  return live?.order.flatMap(messageId => {
    const message = live.messages[messageId];
    if (!message) return [];
    return message.segments
      .filter((seg): seg is ApprovalSeg => seg.kind === "approval" && Boolean(seg.id) && !seg.decision)
      .map(segment => ({ message, segment }));
  }) ?? [];
}

export type ToolSeg = Extract<LeanSegment, { kind: "tool" }>;
export type StepItem = { kind: "steps"; tools: ToolSeg[]; key: string } | { kind: "seg"; seg: LeanSegment; index: number };

const blank = (seg: LeanSegment) => seg.kind === "text" && !seg.text.trim();

/** Segments in order, with each run of consecutive tool steps gathered into one item. */
export function groupSteps(segments: LeanSegment[]): StepItem[] {
  const items: StepItem[] = [];
  segments.forEach((seg, index) => {
    if (blank(seg)) return;
    const last = items[items.length - 1];
    if (seg.kind === "tool") {
      if (last && last.kind === "steps") last.tools.push(seg);
      else items.push({ kind: "steps", tools: [seg], key: `s${seg.id || index}` });
      return;
    }
    items.push({ kind: "seg", seg, index });
  });
  return items;
}

type Bucket = { order: number; count: number; label: (n: number) => string };

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const times = (n: number) => (n > 1 ? ` ×${n}` : "");

/** Which line a tool counts toward, in the order the lines read. */
function bucketOf(name: string): [string, number, (n: number) => string] | null {
  switch (name) {
    case "web_search": return ["search", 0, (n) => `Searched the web${times(n)}`];
    case "safe_web_fetch": return ["pages", 1, (n) => `Read ${plural(n, "page")}`];
    case "product_search": return ["prices", 2, (n) => `Checked prices${times(n)}`];
    case "image_search": return ["images", 3, () => "Found pictures"];
    case "video_search": return ["videos", 3, () => "Found videos"];
    case "file_read": return ["read", 4, (n) => `Read ${plural(n, "file")}`];
    case "file_list": case "file_find": case "file_search": return ["look", 5, (n) => `Looked through files${times(n)}`];
    case "file_write": case "file_edit": case "file_move": case "file_copy": case "file_mkdir": case "file_delete":
      return ["change", 6, (n) => `Changed ${plural(n, "file")}`];
    case "terminal": case "terminal_run": case "process_start": case "process_output": case "process_stop":
      return ["run", 7, (n) => `Ran ${plural(n, "command")}`];
    case "memory_search": case "memory_save": return ["memory", 8, () => "Checked memory"];
    case "calculate": return ["math", 8, (n) => (n > 1 ? `Did ${n} calculations` : "Did a calculation")];
    case "create_artifact": case "update_artifact": return ["artifact", 9, (n) => (n > 1 ? `Built ${n} artifacts` : "Built an artifact")];
    case "delegate_to_agent": return ["team", 10, () => "Asked a teammate"];
    default: return null;
  }
}

/** "Searched the web ×3 · Read 5 pages · Checked prices" for the finished steps in a run. */
export function stepsSummary(tools: ToolSeg[]): string {
  const buckets = new Map<string, Bucket>();
  let other = 0;
  let failed = 0;
  const add = (key: string, order: number, label: (n: number) => string, n = 1) => {
    const bucket = buckets.get(key) || { order, count: 0, label };
    bucket.count += n;
    buckets.set(key, bucket);
  };
  for (const tool of tools) {
    if (tool.status === "running") continue;
    if (tool.status === "failed") failed += 1;
    const found = bucketOf(tool.name);
    if (found) add(...found);
    else other += 1;
    // Pages web_search read for itself count as pages read.
    const pages = Number(tool.meta?.pages || 0);
    if (tool.name === "web_search" && pages) add("pages", 1, (n) => `Read ${plural(n, "page")}`, pages);
  }
  const parts = [...buckets.values()].sort((a, b) => a.order - b.order).map((b) => b.label(b.count));
  if (other) parts.push(plural(other, "other step"));
  if (failed) parts.push(`${failed} failed`);
  return parts.join(" · ");
}

/** What the agent is doing between visible steps, or "" when a step or the answer already shows it. */
export function phaseOf(msg: LeanMessageData): string {
  if (msg.status !== "streaming") return "";
  const segments = msg.segments.filter((s) => !blank(s));
  const last = segments[segments.length - 1];
  if (!last) return msg.role === "merge" ? "Pulling it together…" : "Getting started…";
  if (last.kind === "thinking") return "Thinking it through…";
  if (last.kind === "approval") return last.decision ? "Carrying on…" : "";
  if (last.kind === "text" || last.kind === "note") return "";
  if (last.status === "running") return "";
  // A step just finished: say what comes next, from what it was.
  const kind = bucketOf(last.name)?.[0] || "";
  if (kind === "search" || kind === "pages" || kind === "prices" || kind === "images" || kind === "videos") return "Looking over the results…";
  if (kind === "run") return last.status === "failed" ? "Working out what went wrong…" : "Checking the output…";
  if (kind === "change" || kind === "artifact") return "Checking the changes…";
  if (kind === "read" || kind === "look") return "Reading through it…";
  if (kind === "team") return "Waiting on the team…";
  return "Deciding what to do next…";
}

/** A stretch of work between pieces of the answer: thinking and tool steps, in order. */
export type ActivityItem = { kind: "activity"; key: string; parts: StepItem[] };
export type MessageItem = StepItem | ActivityItem;

const isWork = (item: StepItem) => item.kind === "steps" || (item.kind === "seg" && item.seg.kind === "thinking");

/**
 * Gather consecutive thinking and tool steps into one activity item, so a finished stretch of work can
 * read as a single quiet line ("Worked for 42s · Read 3 files · Ran 2 commands") with the detail one
 * click away, the way Claude and ChatGPT show it. Answers, questions, approvals and notes stay in place.
 */
export function groupActivity(items: StepItem[]): MessageItem[] {
  const out: MessageItem[] = [];
  for (const item of items) {
    const last = out[out.length - 1];
    if (!isWork(item)) { out.push(item); continue; }
    if (last && last.kind === "activity") last.parts.push(item);
    else out.push({ kind: "activity", key: `a${item.kind === "steps" ? item.key : item.index}`, parts: [item] });
  }
  return out;
}

/** The tools in an activity item, in order. */
export function activityTools(parts: StepItem[]): ToolSeg[] {
  return parts.flatMap((part) => (part.kind === "steps" ? part.tools : []));
}

/** Whether anything in the activity is still going. */
export function activityRunning(parts: StepItem[]): boolean {
  return parts.some((part) => (part.kind === "steps" ? part.tools.some((t) => t.status === "running")
    : part.seg.kind === "thinking" && !part.seg.endedAt));
}

/** How long the stretch of work took, in ms (thinking start to the last step's end). */
export function activityDuration(parts: StepItem[], now = Date.now()): number {
  let start = Infinity;
  let end = 0;
  for (const part of parts) {
    if (part.kind === "steps") {
      for (const tool of part.tools) {
        const began = tool.startedAt || now;
        start = Math.min(start, began);
        end = Math.max(end, tool.status === "running" ? now : began + (tool.durationMs || 0));
      }
    } else if (part.seg.kind === "thinking") {
      start = Math.min(start, part.seg.startedAt);
      end = Math.max(end, part.seg.endedAt || now);
    }
  }
  return start === Infinity ? 0 : Math.max(0, end - start);
}

/** "Worked for 42s" (or "Thought for 8s" when it was only thinking), then what the steps did. */
export function activityHeadline(parts: StepItem[], seconds: (ms: number) => string): { title: string; detail: string } {
  const tools = activityTools(parts);
  const ms = activityDuration(parts);
  const time = ms >= 1000 ? ` for ${seconds(ms)}` : "";
  return { title: tools.length ? `Worked${time}` : `Thought${time}`, detail: stepsSummary(tools) };
}

/** Tools whose saved label is the call itself, "find_tools(query=…)": while it runs, and once done. */
const PLAIN: Record<string, [string, string]> = {
  find_tools: ["Looking for the right tool", "Looked for the right tool"],
  set_objective: ["Setting the goal", "Set the goal"],
  read_skill: ["Reading a how-to", "Read a how-to"],
  propose_skill: ["Suggesting a how-to", "Suggested a how-to"],
  read_output: ["Reading the rest of a result", "Read the rest of a result"],
  chat_search: ["Searching older chats", "Searched older chats"],
  agent_notes: ["Using its notes", "Used its notes"],
  assign_tasks: ["Handing out the tasks", "Handed out the tasks"],
  complete_task: ["Finishing a task", "Finished a task"],
  message_agent: ["Writing to a teammate", "Wrote to a teammate"],
  spawn_workers: ["Starting helpers", "Started helpers"],
  work_status: ["Checking the task", "Checked the task"],
  create_media: ["Working on it", "Made it"],
  creation_status: ["Checking on it", "Checked on it"],
  picture_loras: ["Setting up a picture style", "Set up a picture style"],
  computer_action: ["Using the computer", "Used the computer"],
  take_screenshot: ["Taking a picture of the screen", "Took a picture of the screen"],
  read_image: ["Looking at a picture", "Looked at a picture"],
  vision_qa: ["Looking at a picture", "Looked at a picture"],
  propose_agent_change: ["Suggesting a change to an agent", "Suggested a change to an agent"],
  browse_task: ["Using a web page", "Used a web page"],
  youtube_transcript: ["Reading a video's text", "Read a video's text"],
  weather_live: ["Checking the weather", "Checked the weather"],
  sports_live: ["Checking the scores", "Checked the scores"],
};
const spaced = (text: string) => text.replace(/_+/g, " ").trim();

/** A step in words. Labels that are only a call, also in older chats, become a sentence; the others stay as saved. */
export function plainLabel(seg: Pick<ToolSeg, "name" | "label" | "doneLabel" | "status">): string {
  const label = seg.status === "done" && seg.doneLabel ? seg.doneLabel : seg.label;
  if (label !== seg.name && !label.startsWith(`${seg.name}(`)) return label;
  const done = seg.status === "done" ? 1 : 0;
  const known = PLAIN[seg.name];
  if (known) return known[done];
  const [, server, ...tool] = seg.name.startsWith("mcp__") ? seg.name.split("__") : [];
  return `${done ? "Used" : "Using"} ${tool.length ? `${spaced(tool.join(" "))} from ${spaced(server)}` : spaced(seg.name)}`;
}

export type StepWords = { title: string; detail: string };
const count = (text: string, word: string) => Number((text.match(new RegExp(`([\\d,]+) ${word}`))?.[1] || "0").replace(/,/g, ""));

/** A command's result starts with "[exit code 1 · 1.2s · this PC · /folder]": how it ended and where, apart from what it printed. */
export function commandOutput(output: string): { exit: string; where: string; text: string } {
  const head = output.match(/^\s*\[([^\]\n]*) · (sandbox|this PC) ·[^\]\n]*\]\n?/);
  return head ? { exit: head[1].match(/exit code (-?\d+)/)?.[1] || "", where: head[2] === "this PC" ? "on this PC" : "in sandbox",
    // A command left running also carries notes for the model around what it printed.
    text: output.slice(head[0].length).replace(/^Output so far:\n([\s\S]*?)\nCheck on it with process_output[\s\S]*$/, "$1") } : { exit: "", where: "", text: output };
}

/** A command short enough for one line: without the folder change before it. */
export function shortCommand(command: string): string {
  const line = command.trim().replace(/^cd\s+\S+\s*&&\s*/, "").split("\n")[0].replace(/\s+/g, " ").trim();
  return line.length > 80 ? `${line.slice(0, 79)}…` : line;
}

const CHECKS = /^(?:(?:python3? -m |uv run |poetry run |npx )?(?:pytest|unittest|vitest|jest|mypy|eslint|ruff check|tsc --noEmit)\b|(?:npm|pnpm|yarn|bun) (?:run )?(?:test|lint|typecheck)\b|(?:cargo|go) test\b|make (?:test|check)\b)/;
const INSTALLS = /^(?:(?:npm|pnpm|yarn|bun) (?:install|i|ci|add)\b|(?:python3? -m |uv )?pip3? install\b|uv (?:sync|add)\b|poetry (?:install|add)\b)/;
/** What a command is for, only where its own words leave no doubt. Several commands in one line are "". */
export function commandKind(command: string): "checks" | "install" | "" {
  const line = command.trim().replace(/^cd\s+\S+\s*&&\s*/, "").replace(/\s*\|\s*(?:tail|head)\b[^|;&]*$/, "").trim();
  if (/&&|\|\||[;|\n`]|\$\(|--(?:version|help|dry-run|collect-only|fix)\b/.test(line)) return "";
  return CHECKS.test(line) ? "checks" : INSTALLS.test(line) ? "install" : "";
}

const LOCAL_ADDRESS = /https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d+)?/;
const join = (...parts: (string | undefined)[]) => parts.filter(Boolean).join(" · ");

/** One line of Activity: what happened, and what came of it. A command is told in words, with the command itself on the second line. */
export function stepWords(seg: Pick<ToolSeg, "name" | "label" | "doneLabel" | "status" | "summary" | "where" | "detail"> & { output?: string }): StepWords {
  const label = plainLabel(seg);
  const command = label.match(/`([\s\S]+)`/)?.[1] || "";
  const summary = seg.summary || "";
  const running = seg.status === "running";
  if (seg.name === "process_output") return { title: `${running ? "Looking" : "Looked"} at a command in the background`, detail: seg.detail || "" };
  if (seg.name === "process_stop") return { title: `${running ? "Stopping" : seg.status === "failed" ? "Could not stop" : "Stopped"} a command in the background`, detail: seg.detail || "" };
  if (!command) {
    if (running) return { title: label, detail: seg.detail || "" };
    if (seg.status === "failed" && !summary) return { title: label, detail: seg.name === "ask_user" ? "It stopped before you answered" : "Did not finish" };
    return { title: label, detail: join(summary, seg.where) };
  }
  const short = shortCommand(command);
  const kind = commandKind(command);
  if (running) return { title: kind === "checks" ? "Running the checks" : kind === "install" ? "Installing packages" : "Running a command", detail: seg.detail || short };
  const output = seg.output || "";
  if (seg.status === "failed" && /^\s*Not run: /.test(output)) {
    // "Not run: Resource project:… is held: a process another chat started is still running (…)": only the reason.
    const why = output.trim().replace(/^Not run: /, "").replace(/^Resource .*? is held: /, "").split(/ \(work |\n/)[0];
    return { title: "Did not run a command", detail: join(why.charAt(0).toUpperCase() + why.slice(1), short) };
  }
  const ran = commandOutput(output);
  const where = seg.where || ran.where;
  if (summary.startsWith("Still running in the background")) return { title: LOCAL_ADDRESS.test(output) ? "Started a preview" : "Started a command in the background", detail: join(short, where) };
  if (ran.text.includes("Stopped by the user:")) return { title: kind === "checks" ? "Ran the checks" : "Ran a command", detail: join("Stopped by you", short, where) };
  const bad = Boolean(ran.exit && ran.exit !== "0");
  // The runner's own last line counts; a failed command's saved summary is only its first line.
  const checks = summary.startsWith("Tests:") ? summary : bad ? ran.text.match(/^[=\s]*((?:\d+ (?:passed|failed|errors?|skipped|warnings?),?\s*)+)(?:in [\d.]+\s*s\b.*)?[=\s]*$/m)?.[1] || "" : "";
  const failed = count(checks, "failed");
  const passed = count(checks, "passed");
  if (failed || passed) return { title: failed ? `Ran the checks: ${failed} of ${failed + passed} failed` : `Ran the checks: all ${passed} passed`, detail: join(short, where) };
  // Failed without a result of its own: declined, refused or cut off. Whether it ran is not known here.
  if (seg.status === "failed" && !bad) return { title: kind === "checks" ? "The checks did not finish" : kind === "install" ? "Could not install the packages" : "A command did not finish", detail: join(short, where) };
  const ended = bad ? `Ended with an error (code ${ran.exit})` : "";
  if (kind === "install") return { title: ended ? "Could not install the packages" : "Installed packages", detail: join(ended, short, where) };
  return { title: kind === "checks" ? "Ran the checks" : "Ran a command", detail: join(ended, short, where) };
}

const JOINED: Record<string, string> = { file_read: "file_read", file_write: "file_edit", file_edit: "file_edit", safe_web_fetch: "safe_web_fetch" };
/** Finished steps that read as one line when they follow each other ("Changed 2 files"); "" for the others. A delete is never folded in. */
export const joinKind = (name: string) => JOINED[name] || "";
export const joinedLabel = (name: string, n: number) => bucketOf(name)?.[2](n) || "";
