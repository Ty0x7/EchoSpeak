/** The words and small decisions of the first start, apart from the screens so they can be tested. */
import type { SettingsMap } from "../settings/useSettings";

export type Here = { provider: string; program: string; base_url: string; server?: string; model: string; size_gb: number; loaded: boolean };
export type Download = { provider: string; model: string; label: string; size_gb: number; licence: string; about: string };
export type Program = { id: string; name: string; url: string; running: boolean; installed: boolean };
export type Job = { id: string; provider: string; model: string; base_url: string; status: string; progress: number; detail: string };
export type Look = {
  pc: { system: string; card: { name: string; gb: number } | null; ram_gb: number; disk_free_gb: number };
  models: Here[]; best: Here | null; download: Download | null; download_problem: string; program: Program; job: Job | null;
};
export type Extra = { id: string; name: string; text: string; size_mb: number; on: boolean; busy: boolean; error: string; start: { path: string; body: unknown } };

export const CLOUD = [
  { value: "openai", label: "OpenAI" }, { value: "gemini", label: "Google Gemini" },
  { value: "anthropic", label: "Claude" }, { value: "xai", label: "Grok" },
];

export const running = (job: Job | null) => Boolean(job && ["downloading", "stopping", "loading"].includes(job.status));
export const gb = (value: number) => `${value >= 10 ? Math.round(value) : Math.round(value * 10) / 10} GB`;

/** What the PC has, in one short line each. Memory is shown as the size on the box: a 16 GB PC reports about 15.5. */
export function pcFacts(pc: Look["pc"]): string[] {
  return [
    pc.card ? `${pc.card.name}, ${Math.round(pc.card.gb)} GB` : "No graphics card I can use",
    pc.ram_gb ? `${Math.max(1, Math.round(pc.ram_gb / 2) * 2)} GB memory` : "",
    pc.disk_free_gb ? `${Math.round(pc.disk_free_gb)} GB free on disk` : "",
  ].filter(Boolean);
}

/** The one thing the model screen suggests. */
export type Suggestion = "job" | "use" | "download" | "open-program" | "get-program" | "key";
export function suggestion(look: Look): Suggestion {
  if (look.job && look.job.status !== "completed") return "job";
  if (look.best) return "use";
  if (!look.download || look.download_problem) return "key";
  if (look.program.running) return "download";
  return look.program.installed ? "open-program" : "get-program";
}

export const cloudOf = (s: SettingsMap | null) => String(s?.default_cloud_provider || "openai");
/** The model Echo would use now, or "" when there is none. */
export function currentModel(s: SettingsMap | null): string {
  if (!s) return "";
  if (s.use_local_models !== false) return String(s.local?.model_name || "");
  const cloud = s[cloudOf(s)];
  return cloud?.api_key ? String(cloud.model || "") : "";
}

/** "read" and "files" are the two choices setup offers; "own" is anything else, which setup leaves alone. */
export type Allowed = "read" | "files" | "own";
export function allowed(s: SettingsMap): Allowed {
  if (!s.enable_system_actions) return "read";
  const others = Object.keys(s).some(key => key.startsWith("allow_") && key !== "allow_file_write" && s[key] === true);
  return s.allow_file_write && !others ? "files" : "own";
}
export const allowPatch = (choice: string): SettingsMap =>
  choice === "files" ? { enable_system_actions: true, allow_file_write: true } : { enable_system_actions: false };

export type StarterJob = { title: string; text: string };
/** Three jobs that work with what this person switched on: nothing that needs the web in Private or Offline mode, and
    nothing that makes files unless Echo may. */
export function starterJobs(s: SettingsMap): StarterJob[] {
  const web = String(s.privacy_mode || "standard") === "standard";
  const files = Boolean(s.enable_system_actions && s.allow_file_write);
  return [
    { title: "Plan my week", text: "Help me plan my week. First ask me three short questions about what I have to do. Then write a simple plan, day by day." },
    web ? { title: "Find three quick dinners", text: "Search the web for three dinners I can cook in 30 minutes. Give me a link to each recipe and one shopping list for all three." }
      : { title: "Quiz me on the planets", text: "Quiz me on the planets of the solar system. Ask five questions, one at a time, and tell me after each answer if I was right." },
    files ? { title: "Make a packing list page", text: "Make a web page with a packing list for a weekend away. I want to tick off each thing. Show me the page when it is ready." }
      : { title: "Write a polite complaint", text: "Write a short, polite email to a shop. My parcel is two weeks late and I want my money back." },
  ];
}
