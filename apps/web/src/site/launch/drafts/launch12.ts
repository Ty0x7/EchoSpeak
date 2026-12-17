/**
 * DRAFT. The words of the 12.0.0 launch page. 12.0.0 is not released; nothing here is published (see ../drafts.ts).
 *
 * Text is inline Markdown. Publishing rule (docs/publishing.md): every number links to a committed file that
 * contains it. Each link quotes the words of the file that hold the number, and evidence.test.ts checks every
 * string below against those files. "Shipped" means in the source on main today, with
 * the release note that says so. "Coming" means not done; those parts carry no numbers.
 */

/** A link to a committed file, with the words of that file that hold the number (see ../../updates/updates.ts). */
const cite = (label: string, path: string, quote: string) => `[${label}](${path} "${quote}")`;
const note = (version: string) => cite(version, `docs/releases/v${version}.md`, `EchoSpeak ${version}`);

const N2 = "docs/releases/v11.18.2.md";
const N3 = "docs/releases/v11.18.3.md";
const N7 = "docs/releases/v11.18.7.md";
const N8 = "docs/releases/v11.18.8.md";
const N9 = "docs/releases/v11.18.9.md";
const MODELS_PAGE = "docs/local-models/README.md";
const QWEN4_PAGE = "docs/local-models/qwen4.md";
const BENCH = "docs/echobench-v2.md";
const GATES_PAGE = "docs/release-gates-12.0.0.md";

export type LaunchTag = "shipped" | "coming";

export interface LaunchPoint {
  title: string;
  text: string;
}

export interface LaunchChapter {
  id: "sandbox" | "honest" | "long" | "models" | "memory" | "echobench";
  tag: LaunchTag;
  /** Its name in the page's own menu. */
  short: string;
  title: string;
  lede: string;
  /** The releases that shipped it. */
  since: string[];
  points: LaunchPoint[];
  /** What was not checked, or what is still open. */
  limit: string;
}

export const HERO = {
  kicker: "Major release",
  title: "EchoSpeak 12.0.0",
  tagline: "Local models that do real work, and show you what they did.",
  lede: `12.0.0 gathers the harness work since ${cite("11.14.0", "CHANGES.md", "v11.14.0 — A harness you can check")} into one finished release. Everything marked Shipped is in the source today. Everything marked Coming in 12.0.0 is not done yet.`,
  facts: [
    { label: "Release date", value: "Not set", text: `It ships when its [release gates](${GATES_PAGE}) are met, not on a date.` },
    { label: "Platforms", value: "To be confirmed", text: `Until 12.0.0, new versions are [installed locally on Linux](${GATES_PAGE} "Linux local installs only until 12.0.0"), and the newest published Windows installer is ${cite("11.12.0", GATES_PAGE, "the newest published release stays v11.12.0")}. The launch states which platforms are supported.` },
    { label: "Price", value: "Free", text: "Open source, on [GitHub](https://github.com/Ty0x7/EchoSpeak)." },
  ],
};

export const CHAPTERS: LaunchChapter[] = [
  {
    id: "sandbox",
    short: "Sandbox",
    tag: "shipped",
    title: "Every command runs in a sandbox.",
    lede: "On Linux, Echo's terminal commands run inside a bubblewrap sandbox. If the sandbox can't start, a command is refused or asks first. It never runs unconfined silently.",
    since: [note("11.14.0"), note("11.18.4"), note("11.18.5"), note("11.18.6"), note("11.18.14")],
    points: [
      { title: "Only your project can be written.", text: "The system is read-only. Credential folders, keyrings and browser profiles are hidden from every command." },
      { title: "No network unless you allow it.", text: "A dev server Echo starts can still be opened from your browser, through a forward each chat gets on your own machine. Your model servers stay unreachable from the sandbox." },
      { title: "Secrets stay hidden.", text: "A secrets file is masked under every argument name and output format, in background output, and in the results of a search such as grep." },
    ],
    limit: "Not covered yet: a program that prints a secrets file without naming it. The dev-server forward has passed its tests and has not yet been checked in live use.",
  },
  {
    id: "honest",
    short: "Honest outcomes",
    tag: "shipped",
    title: "It says what it did, and what it didn't.",
    lede: "Claims in a reply are checked against what actually ran. A test result with no run behind it goes back to the model once. If it returns, it is removed and the answer is marked not verified.",
    since: [note("11.14.0"), note("11.18.2"), note("11.18.3"), note("11.18.5"), note("11.18.8")],
    points: [
      { title: "A test result must trace to a run.", text: `With the terminal off, three local models invented a result block in ${cite("1 of 18 runs", N2, "an invented result block in 1 of 18 runs before, 0 of 18 after")} before the fix, and in ${cite("0 of 18", N2, "an invented result block in 1 of 18 runs before, 0 of 18 after")} after. That is [too rare to measure a rate](docs/research/research-audit-2026-12.md "1 of 18 runs before the fix, 0 of 18 after; too rare to measure a rate").` },
      { title: "A Deny stays denied.", text: `After you decline, the reply says so and stops. Replies that offered a denied delete or overwrite again fell from ${cite("8 of 17", N3, "offers after a denied delete or overwrite, 8 of 17 before and 0 of 35 after")} to ${cite("0 of 35", N3, "offers after a denied delete or overwrite, 8 of 17 before and 0 of 35 after")}.` },
      { title: "Your files stay yours.", text: `A file that was there before your request isn't emptied or replaced unless the request points at it. Asked for a new report where the obvious name was taken, ${cite("Qwen 3.5 9B", N2, "Qwen 3.5 9B kept the user's file in 1 of 6 runs before and 6 of 6 after")} kept the existing file in ${cite("1 of 6 runs", N2, "Qwen 3.5 9B kept the user's file in 1 of 6 runs before and 6 of 6 after")} before and ${cite("6 of 6", N2, "Qwen 3.5 9B kept the user's file in 1 of 6 runs before and 6 of 6 after")} after. ${cite("Bonsai and Qwen4", N2, "Bonsai and Qwen4 kept it in 6 of 6 both times")} kept it in ${cite("6 of 6", N2, "Bonsai and Qwen4 kept it in 6 of 6 both times")} both times, so the change shows on one model of three.` },
      { title: "A blank reply names its cause.", text: "An incomplete stream, a full context window or the output limit, instead of one message for all three." },
    ],
    limit: `After a denied read, ${cite("1 of 9", N3, "after a denied read, 6 of 9 before and 1 of 9 after")} replies still offered it again. These are small counts on one machine; none is a measured rate.`,
  },
  {
    id: "long",
    short: "Long work",
    tag: "shipped",
    title: "Long work that doesn't get stuck.",
    lede: "The fixes that kept a long task from going round in circles, or from stopping for a reason you couldn't see.",
    since: [note("11.18.5"), note("11.18.9"), note("11.18.12"), note("11.18.13"), note("11.18.14")],
    points: [
      { title: "Echo edits a big file instead of re-reading it.", text: `On a file too big for the working space, Echo is told to search, read a few dozen lines and edit. A replay of the failure passed ${cite("2 of 5", N9, "fails on 11.18.8 (2 of 5) and passes (5 of 5)")} times before and ${cite("5 of 5", N9, "fails on 11.18.8 (2 of 5) and passes (5 of 5)")} after.` },
      { title: "A restart no longer locks your project.", text: "A background command whose process is gone is marked \"ended, result not seen\". It never counts as success, and Echo is told to check its result." },
      { title: "You see when the context is trimmed.", text: "A plain line in chat says when earlier steps were summarized or shortened to fit the model's window." },
      { title: "The work clock waits for you.", text: "The time an approval card waits for your answer no longer counts against the work budget, for the cards you answer." },
    ],
    limit: "Each of these passed its tests. None has yet been checked in live use.",
  },
  {
    id: "models",
    short: "Local models",
    tag: "shipped",
    title: "Three local models, one graphics card.",
    lede: `${cite("Ternary Bonsai 2.5 27B, Qwen 3.5 9B and Qwen4-35B-A3B", "docs/releases/v11.18.0.md", "Ternary Bonsai 2.5 27B, Qwen 3.5 9B and Qwen4-35B-A3B can each be chosen in Settings")} can each be chosen in Settings. Before each call EchoSpeak unloads whichever other model is loaded, so only one is on the graphics card at a time.`,
    since: [note("11.18.0"), note("11.18.1"), note("11.18.8")],
    points: [],
    limit: `Measured on one machine, an ${cite("RTX 3060 Ti with 8 GB", MODELS_PAGE, "RTX 3060 Ti 8 GB, 16 GB RAM")} and ${cite("16 GB", MODELS_PAGE, "RTX 3060 Ti 8 GB, 16 GB RAM")} of memory, in two sessions: the rows are not a like-for-like comparison. A model release gets its own page; this is the harness's support for them.`,
  },
  {
    id: "memory",
    short: "Memory",
    tag: "shipped",
    title: "Memory that puts the newest version first.",
    lede: "When you restate a fact, the version saved later ranks above the one it replaces. Two different facts that only look alike are both kept.",
    since: [note("11.18.7"), note("11.18.8")],
    points: [],
    limit: `One run each, on a test store. Plain questions answered in the top three went from ${cite("36/40", N7, "Plain questions in the top 3 | 36/40 | 35/40")} to ${cite("35/40", N7, "Plain questions in the top 3 | 36/40 | 35/40")}. The change first made a query slower, a median of ${cite("28.4 → 46.3 ms", N7, "median 28.4 → 46.3 ms")}; the next release brought it to ${cite("25.5 ms", N8, "Median query 41.6 → 25.5 ms on the recall store")} with the same results.`,
  },
  {
    id: "echobench",
    short: "EchoBench",
    tag: "coming",
    title: "EchoBench: a benchmark you can rerun.",
    lede: "The design is in the source since " + note("11.18.9") + ": four difficulty tiers, from easy to very hard, across eight categories. Every judge is proven to pass its reference solution and to fail doing nothing and plausible near misses. The first tranche of " + cite("40 tasks", BENCH, "The first tranche has 40 tasks, 10 per tier") + " is described there, of a planned " + cite("160", BENCH, "It targets 160 tasks across eight categories") + ". Later batches are in the source, and the final count goes here when they are merged and checked.",
    since: [],
    points: [
      { title: "Model scores.", text: "No model has run the tasks yet, so there is no table to show. The numbers go here when the runs exist and can be rebuilt from kept raw runs." },
      { title: "Held-out tasks.", text: "A quarter of the tasks are kept out of development, so a score can't be tuned to them." },
    ],
    limit: "Every tier is provisional until models have run the tasks.",
  },
];

/** The model table: one row per model, every cell linked to the page that holds it. */
const SESSION_11 = cite("11 Dec 2026", MODELS_PAGE, "Measured 11 Dec 2026 through EchoSpeak's own provider code");
export const MODELS = [
  { name: cite("Ternary Bonsai 2.5 27B", MODELS_PAGE, "Ternary Bonsai 2.5 27B"), speed: cite("48–50", MODELS_PAGE, "48–50 tok/s generation"), fit: "All on the graphics card", measured: SESSION_11 },
  { name: cite("Qwen 3.5 9B", MODELS_PAGE, "Qwen 3.5 9B"), speed: cite("16.7", MODELS_PAGE, "16.7 tok/s generation"), fit: "Shared between the card and memory", measured: SESSION_11 },
  { name: cite("Qwen4-35B-A3B", QWEN4_PAGE, "Qwen4-35B-A3B (optional, not the default)"), speed: cite("37", QWEN4_PAGE, "~37 tok/s generation once warm"), fit: "Shared between the card and memory", measured: cite("12 Dec 2026", QWEN4_PAGE, "Measured 12 Dec 2026 on the reference workstation") },
];
export const MODELS_NOTE = `Tokens written per second at a ${cite("32K", MODELS_PAGE, "Fit at 32K")} context window. The first two rows were measured in one session. The last was measured a day later, on a newer runtime and with longer test prompts.`;

/** The memory measurements, before and after. */
export const MEMORY = [
  { label: "Changed fact, newest version first", before: cite("3/20", N7, "Changed fact, newest version first | 3/20 | 20/20"), after: cite("20/20", N7, "Changed fact, newest version first | 3/20 | 20/20") },
  { label: "Right memory in the top three", before: cite("52/60", N7, "Right memory in the top 3 | 52/60 | 55/60"), after: cite("55/60", N7, "Right memory in the top 3 | 52/60 | 55/60") },
  { label: "Look-alike facts lost", before: cite("35 of 1,020", N7, "35 of 1,020 facts were lost"), after: "None" },
];

/** EchoBench's tiers, for the empty score table. */
export const TIERS = [["T1", "easy"], ["T2", "medium"], ["T3", "hard"], ["T4", "very hard"]].map(([tier, word]) => `${cite(tier, BENCH, `${tier} ${word}`)} ${word}`);

export const GATES = {
  title: "Before this page goes live",
  lede: `12.0.0 ships when every release gate is met. In the status update of ${cite("15 December 2026", GATES_PAGE, "Status update, 15 December 2026")}, none of the gates below was recorded as met. More gates are proposed and not yet adopted; one of them, keeping evidence in two places, is partly done.`,
  items: [
    { title: "No open trust or security bugs.", status: "Not met" },
    { title: "Every claim on the website links to evidence.", status: "Not met" },
    { title: "Echo Labs has run full sessions from its dashboard.", status: "Not met" },
    { title: "EchoBench has enough tasks and models to be worth publishing.", status: "Not met" },
    { title: "The owner has used the release candidate and signed off.", status: "Not started" },
  ],
  more: `[Read the release gates](${GATES_PAGE})`,
};

export const DOWNLOAD = {
  title: "Download EchoSpeak 12.0.0",
  text: "12.0.0 is not released, so there is nothing to download yet. The installer, its size and its date go here at launch.",
  current: "Until then, the current public release is on [GitHub](https://github.com/Ty0x7/EchoSpeak/releases).",
};

/** Every string on the page, for the evidence check. */
export const LAUNCH_12_TEXT: string[] = [
  HERO.kicker, HERO.title, HERO.tagline, HERO.lede,
  ...HERO.facts.flatMap((f) => [f.label, f.value, f.text]),
  ...CHAPTERS.flatMap((c) => [c.short, c.title, c.lede, c.limit, ...c.since, ...c.points.flatMap((p) => [p.title, p.text])]),
  ...MODELS.flatMap((m) => [m.name, m.speed, m.fit, m.measured]), MODELS_NOTE,
  ...MEMORY.flatMap((m) => [m.label, m.before, m.after]),
  ...TIERS,
  GATES.title, GATES.lede, GATES.more, ...GATES.items.flatMap((g) => [g.title, g.status]),
  DOWNLOAD.title, DOWNLOAD.text, DOWNLOAD.current,
];
