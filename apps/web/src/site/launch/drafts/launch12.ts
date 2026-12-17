/**
 * DRAFT. The words of the 12.0.0 launch page. 12.0.0 is not released; nothing here is published (see ../drafts.ts).
 *
 * Text is inline Markdown. Publishing rule (docs/publishing.md): every number links to a committed file that
 * contains it, and evidence.test.ts checks every string below. "Shipped" means in the source on main today, with
 * the release note that says so. "Coming" means not done; those parts carry no numbers.
 */

const note = (version: string) => `[${version}](docs/releases/v${version}.md)`;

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
  lede: "12.0.0 gathers the harness work of the [11.14](CHANGES.md) to [11.18](CHANGES.md) releases into one finished release. Everything marked Shipped is in the source today. Everything marked Coming in 12.0.0 is not done yet.",
  facts: [
    { label: "Release date", value: "Not set", text: "It ships when its [release gates](docs/release-gates-12.0.0.md) are met, not on a date." },
    { label: "Platforms", value: "To be confirmed", text: "Until 12.0.0, EchoSpeak is [installed locally on Linux](docs/release-gates-12.0.0.md). The launch states which platforms are supported." },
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
      { title: "A test result must trace to a run.", text: "With the terminal off, three local models invented a result block in [1 of 18 runs](docs/releases/v11.18.2.md) before, and in [0 of 18](docs/releases/v11.18.2.md) after." },
      { title: "A Deny stays denied.", text: "After you decline, the reply says so and stops. Replies that offered a denied delete or overwrite again fell from [8 of 17](docs/releases/v11.18.3.md) to [0 of 35](docs/releases/v11.18.3.md)." },
      { title: "Your files stay yours.", text: "A file that was there before your request isn't emptied or replaced unless the request points at it. Asked for a new report where the obvious name was taken, [Qwen 3.5 9B](docs/releases/v11.18.2.md) kept the existing file in [1 of 6 runs](docs/releases/v11.18.2.md) before and [6 of 6](docs/releases/v11.18.2.md) after." },
      { title: "A blank reply names its cause.", text: "An incomplete stream, a full context window or the output limit, instead of one message for all three." },
    ],
    limit: "After a denied read, [1 of 9](docs/releases/v11.18.3.md) replies still offered it again. These are small counts on one machine.",
  },
  {
    id: "long",
    short: "Long work",
    tag: "shipped",
    title: "Long work that doesn't get stuck.",
    lede: "The fixes that kept a long task from going round in circles, or from stopping for a reason you couldn't see.",
    since: [note("11.18.5"), note("11.18.9"), note("11.18.12"), note("11.18.13"), note("11.18.14")],
    points: [
      { title: "Echo edits a big file instead of re-reading it.", text: "On a file too big for the working space, Echo is told to search, read a few dozen lines and edit. A replay of the failure passed [2 of 5](docs/releases/v11.18.9.md) times before and [5 of 5](docs/releases/v11.18.9.md) after." },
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
    lede: "[Ternary Bonsai 2.5 27B, Qwen 3.5 9B and Qwen4-35B-A3B](docs/releases/v11.18.0.md) can each be chosen in Settings. Before each call EchoSpeak unloads whichever other model is loaded, so only one is on the graphics card at a time.",
    since: [note("11.18.0"), note("11.18.1"), note("11.18.8")],
    points: [],
    limit: "Measured on one machine, an [RTX 3060 Ti with 8 GB](docs/local-models/README.md) and [16 GB](docs/local-models/README.md) of memory. A model release gets its own page; this is the harness's support for them.",
  },
  {
    id: "memory",
    short: "Memory",
    tag: "shipped",
    title: "Memory that puts the newest version first.",
    lede: "When you restate a fact, the version saved later ranks above the one it replaces. Two different facts that only look alike are both kept.",
    since: [note("11.18.7"), note("11.18.8")],
    points: [],
    limit: "One run each, on a test store. Plain questions answered in the top three went from [36/40](docs/releases/v11.18.7.md) to [35/40](docs/releases/v11.18.7.md). The change first made a query slower, a median of [28.4 → 46.3 ms](docs/releases/v11.18.7.md); the next release brought it to [25.5 ms](docs/releases/v11.18.8.md) with the same results.",
  },
  {
    id: "echobench",
    short: "EchoBench",
    tag: "coming",
    title: "EchoBench: a benchmark you can rerun.",
    lede: "The design is in the source since " + note("11.18.9") + ": four difficulty tiers, from easy to very hard, across eight categories. Every judge is proven to pass its reference solution and to fail doing nothing and plausible near misses. The first tranche of [40 tasks](docs/echobench-v2.md) is described there, of a planned [160](docs/echobench-v2.md). Later batches are in the source, and the final count goes here.",
    since: [],
    points: [
      { title: "Model scores.", text: "No model has run the tasks yet, so there is no table to show. The numbers go here when the runs exist and can be rebuilt from kept raw runs." },
      { title: "Held-out tasks.", text: "A quarter of the tasks are kept out of development, so a score can't be tuned to them." },
    ],
    limit: "Every tier is provisional until models have run the tasks.",
  },
];

/** The model table: one row per model, every cell linked to the page that holds it. */
export const MODELS = [
  { name: "[Ternary Bonsai 2.5 27B](docs/local-models/README.md)", speed: "[48–50](docs/local-models/README.md)", fit: "All on the graphics card" },
  { name: "[Qwen 3.5 9B](docs/local-models/README.md)", speed: "[16.7](docs/local-models/README.md)", fit: "Shared between the card and memory" },
  { name: "[Qwen4-35B-A3B](docs/local-models/qwen4.md)", speed: "[37](docs/local-models/qwen4.md)", fit: "Shared between the card and memory" },
];
export const MODELS_NOTE = "Tokens written per second at a [32K](docs/local-models/README.md) context window.";

/** The memory measurements, before and after. */
export const MEMORY = [
  { label: "Changed fact, newest version first", before: "[3/20](docs/releases/v11.18.7.md)", after: "[20/20](docs/releases/v11.18.7.md)" },
  { label: "Right memory in the top three", before: "[52/60](docs/releases/v11.18.7.md)", after: "[55/60](docs/releases/v11.18.7.md)" },
  { label: "Look-alike facts lost", before: "[35 of 1,020](docs/releases/v11.18.7.md)", after: "None" },
];

/** EchoBench's tiers, for the empty score table. */
export const TIERS = ["[T1](docs/echobench-v2.md) easy", "[T2](docs/echobench-v2.md) medium", "[T3](docs/echobench-v2.md) hard", "[T4](docs/echobench-v2.md) very hard"];

export const GATES = {
  title: "Before this page goes live",
  lede: "12.0.0 ships when every release gate is met. On [15 December 2026](docs/release-gates-12.0.0.md) none was recorded as met.",
  items: [
    { title: "No open trust or security bugs.", status: "Not met" },
    { title: "Every claim on the website links to evidence.", status: "Not met" },
    { title: "Echo Labs has run full sessions from its dashboard.", status: "Not met" },
    { title: "EchoBench has enough tasks and models to be worth publishing.", status: "Not met" },
    { title: "The owner has used the release candidate and signed off.", status: "Not started" },
  ],
  more: "[Read the release gates](docs/release-gates-12.0.0.md)",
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
  ...MODELS.flatMap((m) => [m.name, m.speed, m.fit]), MODELS_NOTE,
  ...MEMORY.flatMap((m) => [m.label, m.before, m.after]),
  ...TIERS,
  GATES.title, GATES.lede, GATES.more, ...GATES.items.flatMap((g) => [g.title, g.status]),
  DOWNLOAD.title, DOWNLOAD.text, DOWNLOAD.current,
];
