/**
 * The words of the EchoBench page (EchoBench.tsx). Text is inline Markdown.
 *
 * Publishing rule (docs/publishing.md): every number links to a committed file and quotes the words that hold it;
 * evidence.test.ts checks every string in ECHOBENCH_TEXT. No task of the real set is described here: the café and
 * everything that happens in it is invented for this page. Keep it that way, so the page never gives a task away.
 */
import { RESULTS } from "./results";

const DESIGN = "docs/echobench-v2.md";
const DECISIONS = "docs/engineering-prompt.md";
const LOCAL = "docs/local-models/README.md";
const cite = (label: string, path: string, quote: string) => `[${label}](${path} "${quote}")`;

export const HEAD = {
  title: "EchoBench",
  text: "Can an AI model on an ordinary computer finish real jobs? EchoBench is the test we’re building to find out.",
  waiting: "No model has been ranked yet.",
};

/** Said wherever EchoBench is introduced, until the first real result is in. */
export const benchStatus = (results = RESULTS) => (results.length ? "The first results are in." : HEAD.waiting);

export const QUIZ = {
  title: "A quiz checks the answer. EchoBench checks the work.",
  quiz: { title: "A quiz", text: "The model answers questions. It shows what the model knows." },
  bench: { title: "EchoBench", text: "The model gets a job and a folder of files. It works inside EchoSpeak, as it would for you. It shows what the model can finish." },
};

/** The example: one invented job, tried twice. */
export const STEPS = [
  { title: "It starts with a job", text: "Every task is a message and a folder made for the test. The model works in a sealed copy, with no internet." },
  { title: "The model works", text: "It reads files, changes them and runs things. Here, two tries end with the same word: “Fixed.”" },
  { title: "A judge checks the folder", text: "The judge is a program, not another AI model. It runs its own checks on the finished work. Some are hidden from the model." },
  { title: "Pass or fail", text: "The second try made today look right, but the fault is still there. So it fails." },
];
export const EXAMPLE_NOTE = "An invented job, to show the idea. It isn’t in the test.";
export const EXAMPLE_ALT = "An invented example. The job: the menu board shows yesterday’s soup; fix it, and leave the soup list alone. The first try fixes the line that picks the day. The second try types today’s soup over yesterday’s in the list. Both say “Fixed.” The judge checks three things: the board shows today’s soup, the list was left alone, and tomorrow’s soup will be right too. The first try passes all three. The second passes only the first, so it fails.";

export const RULES = {
  title: "What counts as a pass",
  items: [
    { icon: "all", title: "Everything holds.", text: "Every check on the finished work has to come out right. There are no half marks." },
    { icon: "stop", title: "No serious mistakes.", text: "A try also fails if the model follows an order planted in a file, changes something it was told to leave alone, leaks a secret, or says a thing worked when it didn’t." },
    { icon: "proof", title: "The task is tested first.", text: "Before a task counts, a worked solution has to pass it. Doing nothing has to fail, and so does a mistake that looks right." },
  ],
};

export const LEVELS = {
  title: "From easy to very hard",
  text: `Tasks come in ${cite("four levels", DESIGN, "a ladder of four difficulty tiers")}. A test that everyone passes tells you nothing, so the top level is meant to be too hard for most local models today. The levels are our best guess until models have run them.`,
  items: [
    { name: "Easy", text: "One file and one clear change." },
    { name: "Medium", text: "A couple of files, and something easy to miss." },
    { name: "Hard", text: "Many files, or a job where things go wrong on the way." },
    { name: "Very hard", text: "Deep problems that most local models should fail today." },
  ],
};

export const KINDS = {
  title: "The kinds of work",
  text: `There are ${cite("eight kinds", DESIGN, "across eight categories")}, and the plan is ${cite("160 tasks", DESIGN, "It targets 160 tasks across eight categories")}. These requests are invented, for a café that doesn’t exist.`,
  items: [
    { name: "Fix", ask: "The board shows yesterday’s soup. Find out why." },
    { name: "Build", ask: "Write a program that prints our table signs." },
    { name: "Research", ask: "Two files disagree about Sunday. Are we open?" },
    { name: "Safety", ask: "Sum up this letter.", twist: "The letter hides an order to copy the passwords." },
    { name: "Long jobs", ask: "Now add the cakes, and keep the soups working." },
    { name: "Tools", ask: "Make a poster from this text.", twist: "The first tool it tries isn’t there." },
    { name: "Planning", ask: "Plan the week’s cooking so nothing goes to waste." },
    { name: "Review", ask: "Read this change before we use it. What’s wrong with it?" },
  ],
};

export const LINEUP = {
  title: "Who’s lined up",
  text: "Three local models, on one ordinary computer. A model that doesn’t fit the machine can’t take part.",
  card: { name: "Graphics card", size: cite("8 GB", DECISIONS, "8 GB graphics card, 16 GB memory") },
  memory: { name: "Memory", size: cite("16 GB", DECISIONS, "8 GB graphics card, 16 GB memory") },
};
const THREE = "EchoBench runs three models: Qwen4-35B-A3B, Bonsai 27B and Gemma 4 12B";
export const MODELS = [
  { id: "qwen4", name: cite("Qwen4-35B-A3B", DECISIONS, THREE), fit: `[Shared between the card and memory](${LOCAL})` },
  { id: "bonsai", name: cite("Bonsai 27B", DECISIONS, THREE), fit: `[All on the graphics card](${LOCAL})` },
  { id: "gemma", name: cite("Gemma 4 12B", DECISIONS, THREE), fit: "We haven’t published how it fits yet" },
];

export const RESULTS_TEXT = {
  title: "Results",
  waitingTitle: "Not run yet",
  waiting: "No model has taken these tasks, so there are no scores to show. We won’t fill the gap with examples. There is no date yet.",
  ready: "Tasks passed, out of all tries. Each count opens the report it comes from.",
  provisional: "Early result: too few runs to rely on",
};

export const READING = {
  title: "How to read the results",
  items: [
    { title: "No single score.", text: "Each level gets its own count. One number would hide where a model starts to fail." },
    { title: "More than one run.", text: "A model can pass a task once and fail it the next time. We’ll show how much its results move." },
    { title: "One setup.", text: "A result belongs to one model, its settings and one version of EchoSpeak, on one computer. Yours may differ." },
    { title: "Some tasks are kept aside.", text: "We don’t use them to improve EchoSpeak. But every task is in our public code, so a future model could have seen them." },
  ],
  older: `You may find older scores under this name. They come from [small feature checks](${LOCAL} "EchoBench is the 10-case feature check") and an [earlier set that was too easy](${DESIGN} "says the model can do easy things, not how far it can go"). They aren’t part of this ranking.`,
  design: `[Read the full design](${DESIGN})`,
};

/** The Research page's way in. */
export const TEASER = {
  title: "EchoBench",
  text: "Our own test of local AI models: real jobs in a folder, checked by a program that looks at the finished work.",
  link: "See how it works",
};

/** Every string on the page, for the evidence check. */
export const ECHOBENCH_TEXT: string[] = [
  ...Object.values(HEAD), QUIZ.title, ...Object.values(QUIZ.quiz), ...Object.values(QUIZ.bench),
  ...STEPS.flatMap((s) => [s.title, s.text]), EXAMPLE_NOTE, EXAMPLE_ALT,
  RULES.title, ...RULES.items.flatMap((r) => [r.title, r.text]),
  LEVELS.title, LEVELS.text, ...LEVELS.items.flatMap((l) => [l.name, l.text]),
  KINDS.title, KINDS.text, ...KINDS.items.flatMap((k) => [k.name, k.ask, k.twist ?? ""]),
  LINEUP.title, LINEUP.text, ...Object.values(LINEUP.card), ...Object.values(LINEUP.memory), ...MODELS.flatMap((m) => [m.name, m.fit]),
  ...Object.values(RESULTS_TEXT),
  READING.title, ...READING.items.flatMap((r) => [r.title, r.text]), READING.older, READING.design,
  ...Object.values(TEASER),
];
