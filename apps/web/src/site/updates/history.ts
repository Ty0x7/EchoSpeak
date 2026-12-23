/**
 * The release log on the Updates page: every release since 11.18.0, one line each, linked to its note. The titles are
 * the changelog's own and the dates are the release notes' (evidence.test.ts checks both). A release worth more than
 * a line also gets a page in content/updates.
 */
export interface Release { version: string; date: string; title: string }

export const RELEASES: Release[] = [
  { version: "11.18.15", date: "2026-12-17", title: "Safer actions after outside content, one place to see where commands run, a Tasks checklist, and backup and restore" },
  { version: "11.18.14", date: "2026-12-16", title: "Restarts no longer lock your project, and Echo's dev server is reachable from the sandbox" },
  { version: "11.18.13", date: "2026-12-16", title: "Echo stops re-reading files through the terminal, and re-runs a build after a fix" },
  { version: "11.18.12", date: "2026-12-16", title: "You see when Echo trims its context, and the work clock waits for you" },
  { version: "11.18.11", date: "2026-12-16", title: "Agent reports stay out of your game work, and Qwen4 gets its tool list right" },
  { version: "11.18.10", date: "2026-12-15", title: "A text-only model can stay in a chat that has a screenshot" },
  { version: "11.18.9", date: "2026-12-15", title: "Echo edits big files instead of re-reading them, a tidy sidebar, and EchoBench v2" },
  { version: "11.18.8", date: "2026-12-15", title: "A denied action is no longer claimed as done, and Qwen4 gets the full Chat profile" },
  { version: "11.18.7", date: "2026-12-15", title: "Memory keeps look-alike facts and puts the newest version first, and /context works for preset models" },
  { version: "11.18.6", date: "2026-12-14", title: "Secrets found by grep stay hidden, and a written file isn't sent back to the model" },
  { version: "11.18.5", date: "2026-12-14", title: "A refusal stays a refusal, secrets stay hidden in background output, and a long task stops re-reading" },
  { version: "11.18.4", date: "2026-12-14", title: "Secrets stay hidden, the safety reader answers, and a conversation survives the model's sleep" },
  { version: "11.18.3", date: "2026-12-13", title: "A default folder that isn't your whole home, a Deny that stays denied, and builds in Chat that don't stall" },
  { version: "11.18.2", date: "2026-12-12", title: "Results you can trace, files that stay yours" },
  { version: "11.18.1", date: "2026-12-12", title: "Carried reads, Qwen4 config and a faster Bonsai default" },
  { version: "11.18.0", date: "2026-12-11", title: "Three local models" },
];
