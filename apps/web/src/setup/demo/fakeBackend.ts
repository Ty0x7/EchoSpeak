import type { Extra, Job, Look } from "../firstStart";
import type { SettingsMap } from "../../settings/useSettings";
import { mergeDeep } from "../../settings/useSettings";

/** Made-up PCs for the click-through page (first-start-demo.html). Nothing here is part of the app that ships. */
export const PCS: Record<string, string> = {
  card: "Graphics card, Ollama open",
  "no-card": "No graphics card",
  has: "A model is already there",
  empty: "Nothing installed",
  closed: "Ollama not open",
  small: "Small old PC",
  offline: "No internet",
  halfway: "Closed half-way",
  known: "Someone who used it before",
};

const QWEN9 = { provider: "ollama", model: "qwen3.5:9b", label: "Qwen 3.5 9B", size_gb: 6.6, licence: "Apache 2.0", about: "Good at everyday questions, web research and working with files." };
const QWEN4 = { ...QWEN9, model: "qwen3.5:4b", label: "Qwen 3.5 4B", size_gb: 3.4, about: "Good at everyday questions and short jobs. Long jobs can go wrong." };
const OLLAMA = { id: "ollama", name: "Ollama", url: "https://ollama.com/download", running: true, installed: true };

function lookFor(kind: string): Look {
  const look: Look = {
    pc: { system: "Linux", card: { name: "Example graphics card", gb: 12 }, ram_gb: 31.2, disk_free_gb: 214 },
    models: [], best: null, download: QWEN9, download_problem: "", program: OLLAMA, job: null,
  };
  if (kind === "no-card") return { ...look, pc: { ...look.pc, card: null, ram_gb: 15.5 }, download: QWEN4 };
  if (kind === "empty") return { ...look, program: { ...OLLAMA, running: false, installed: false } };
  if (kind === "closed") return { ...look, program: { ...OLLAMA, running: false } };
  if (kind === "small") return { ...look, pc: { system: "Windows", card: null, ram_gb: 3.8, disk_free_gb: 40 }, download: null, download_problem: "This PC has too little memory to run a useful model." };
  if (kind === "has" || kind === "known") {
    const best = { provider: "lmstudio", program: "LM Studio", base_url: "http://localhost:1234", model: "example/chat-model-8b", size_gb: 5.2, loaded: true };
    return { ...look, models: [best, { ...best, provider: "ollama", program: "Ollama", base_url: "http://localhost:11434", model: "example-small:3b", size_gb: 2, loaded: false }], best };
  }
  return look;
}

/** Answers every request the page makes. A request it doesn't know gets a 404 and never leaves the page. */
export function fakeBackend(kind: string) {
  const known = kind === "known", halfway = kind === "halfway";
  const look = lookFor(kind);
  let settings: SettingsMap = {
    use_local_models: true, default_cloud_provider: "openai", privacy_mode: "standard", enable_system_actions: known, allow_file_write: known,
    local: { provider: "lmstudio", model_name: known ? "example/chat-model-8b" : "", base_url: "http://localhost:1234" }, openai: {}, gemini: {}, anthropic: {}, xai: {},
  };
  let start = { status: known ? "existing" : halfway ? "in_progress" : "new", step: halfway ? 1 : 0, chats: known, show: !known };
  let job: Job | null = null;
  let progress = halfway ? 0.42 : 0;
  const newJob = (model: string): Job => ({ id: "demo", provider: "ollama", model, base_url: "http://localhost:11434", status: "downloading", progress, detail: "Downloading…" });
  if (halfway) look.job = job = newJob(QWEN9.model);
  const extras: Extra[] = [
    { id: "search", name: "Search by meaning", text: "Echo finds old chats and notes even when you use other words.", size_mb: 90, on: false, busy: false, error: "", start: { path: "/demo/extra/search", body: {} } },
    { id: "listening", name: "Talk instead of typing", text: "Your voice is turned into text on this PC.", size_mb: 145, on: false, busy: false, error: "", start: { path: "/demo/extra/listening", body: {} } },
  ];

  return async (path: string, method: string, body: any): Promise<[number, unknown]> => {
    if (path === "/onboarding") {
      if (method === "PUT") start = { ...start, step: body.step, status: body.status, show: body.status === "in_progress" };
      return [200, start];
    }
    if (path === "/onboarding/look") return [200, { ...look, job }];
    if (path === "/onboarding/extras") return [200, { items: extras }];
    if (path.startsWith("/demo/extra/")) {
      await new Promise(done => setTimeout(done, 1500));
      if (kind === "offline") return [503, { detail: "No internet connection. Check it, then try again." }];
      extras.find(row => path.endsWith(row.id))!.on = true;
      return [200, {}];
    }
    if (path === "/settings") {
      if (method === "PUT") {
        settings = mergeDeep(settings, body);
        const cloud = Object.keys(body).find(key => body[key]?.api_key);
        if (cloud) settings[cloud].api_key = "***";
      }
      return [200, { settings, revision: 1 }];
    }
    if (path.startsWith("/provider/models")) return [200, { models: ["example-large", "example-small"], message: "" }];
    if (path === "/settings/test") { await new Promise(done => setTimeout(done, 2000)); return [200, { ok: true, message: "" }]; }
    if (path === "/onboarding/local-models/jobs") { look.job = job = newJob(body.model); return [200, job]; }
    if (path.endsWith("/cancel") && job) { job = { ...job, status: "stopped", detail: "Stopped. Start again, and it continues where it was." }; return [200, job]; }
    if (path.startsWith("/onboarding/local-models/jobs/") && job) {
      if (job.status === "downloading") {
        progress = Math.min(1, progress + 0.12);
        job = kind === "offline" ? { ...job, status: "failed", detail: "No internet connection. Check it, then try again. The download continues where it stopped." }
          : { ...job, progress, ...(progress === 1 ? { status: "completed", detail: "Downloaded." } : {}) };
      }
      return [200, job];
    }
    return [404, { detail: "The made-up backend doesn't know this request." }];
  };
}
