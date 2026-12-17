// What Settings › Terminal shows and saves, from what the backend reports (GET /lean/terminal).
// On Linux the sandbox is bubblewrap (bwrap): the Sandbox choice saves it, and Docker is never offered.
import { terminalWhere } from "./terminalWhere";

export type TerminalLike = {
  platform?: string;
  mode?: string;
  label?: string;
  resolved?: string;
  host_shell?: string;
  bwrap?: { available?: boolean; detail?: string };
  docker?: { docker_installed?: boolean; docker_running?: boolean; container_running?: boolean; image_ready?: boolean; detail?: string };
  setup?: { running: boolean; message: string; ok: boolean | null };
};

export type TerminalCard = "auto" | "sandbox" | "host";
type Tone = "ok" | "warn" | "err" | "idle";

/** The backend says which system it runs on. An older backend that only reports a bwrap entry is taken as Linux. */
export const isLinuxBackend = (info: TerminalLike | null | undefined) =>
  info?.platform ? info.platform === "linux" : Boolean(info?.bwrap);

/** The card for a saved mode: bwrap and docker are both "the sandbox". */
export function cardFor(rawMode: string): TerminalCard {
  const mode = String(rawMode || "auto").toLowerCase();
  return mode === "host" ? "host" : mode === "docker" || mode === "bwrap" ? "sandbox" : "auto";
}

/** What the Sandbox card saves: bwrap where it works, Docker everywhere else. */
export function sandboxValue(info: TerminalLike | null | undefined): "bwrap" | "docker" {
  return isLinuxBackend(info) && (info?.bwrap?.available || !info?.docker?.docker_installed) ? "bwrap" : "docker";
}

/** Linux with neither bwrap nor Docker: the Sandbox card can't work, so it is disabled. */
export function sandboxUnavailable(info: TerminalLike | null | undefined): boolean {
  return isLinuxBackend(info) && !info?.bwrap?.available && !info?.docker?.docker_installed;
}

/** The Docker controls (Reset, Set up, folders) apply only when Docker is what runs commands. */
export function usesDocker(info: TerminalLike | null | undefined, card: TerminalCard, rawMode: string): boolean {
  if (card === "host") return false;
  if (info?.resolved) return info.resolved === "docker";
  return String(rawMode) === "docker";
}

export function autoBody(info: TerminalLike | null | undefined): string {
  return isLinuxBackend(info)
    ? "Uses the Linux sandbox (bubblewrap) when it can start, and this PC otherwise. Agents ask before leaving the sandbox."
    : "Uses the sandbox whenever Docker Desktop is running, and this PC otherwise. Agents ask before leaving the sandbox.";
}

export function sandboxBody(info: TerminalLike | null | undefined): string {
  if (sandboxUnavailable(info)) return "Not available here: bubblewrap can't start and Docker isn't installed. Install bubblewrap to use it.";
  if (isLinuxBackend(info)) return "Commands run in a locked-down Linux sandbox (bubblewrap). It only sees the folders agents are allowed to use, so commands can't touch the rest of your PC.";
  return "A Linux container with Node, Python, and git. It only sees the folders agents are allowed to use, so commands can't touch the rest of your PC.";
}

export function hostBody(info: TerminalLike | null | undefined): string {
  return isLinuxBackend(info)
    ? "Runs bash directly, with every tool you have installed. Fastest and most capable. Risky commands still ask first."
    : "Runs PowerShell directly, with every tool you have installed. Fastest and most capable. Risky commands still ask first.";
}

/** The sandbox this answer says commands run in can't start (a saved choice: Auto never picks one that can't). */
export function sandboxDown(info: TerminalLike | null | undefined): string | null {
  if (info?.resolved === "bwrap" && info.bwrap?.available === false) return info.bwrap.detail || "bubblewrap can't start";
  if (info?.resolved === "docker" && info.docker?.docker_running === false) return info.docker.detail || "Docker isn't running";
  return null;
}

export type StatusView = { tone: Tone; text: string; help?: string };

/** The status line: the backend's own words for where commands run (the same as the TUI's /status), the facts beside it. */
export function statusLine(info: TerminalLike | null | undefined, card: TerminalCard): StatusView {
  if (!info) return { tone: "idle", text: "Checking…" };
  const where = terminalWhere(info);
  const docker = info.docker || {};
  const linux = isLinuxBackend(info);
  if (card === "host") return { tone: "ok", text: `${where?.label || "This PC"} · ${info.host_shell || ""}`.replace(/ · $/, "") };
  const down = sandboxDown(info);
  if (down) return { tone: "err", text: `${where?.label || "Sandbox (unavailable)"} · ${down}`, help: "Every command is refused until it works. Pick Auto or This PC to keep going." };
  if (info.setup?.running && info.resolved === "docker") return { tone: "warn", text: info.setup.message || "Setting up…" };
  if (info.resolved === "bwrap") return { tone: "ok", text: where?.label || "Sandbox (bubblewrap)" };
  if (info.resolved === "docker") {
    const label = where?.label || "Sandbox (Docker)";
    if (docker.container_running) return { tone: "ok", text: label, help: "Sandbox running" };
    return { tone: "warn", text: label, help: docker.image_ready ? "Sandbox stopped (starts on first command)" : "Sandbox not set up yet" };
  }
  // Commands run on this PC although a sandbox was wanted: Auto fell back.
  if (linux) {
    const why = info.bwrap?.detail ? ` · ${info.bwrap.detail}` : "";
    return { tone: "warn", text: `${where?.label || "Auto → This PC"}${why}` };
  }
  if (card === "auto") return { tone: "ok", text: `${where?.label || "Running on this PC"} · start Docker Desktop to use the sandbox` };
  if (!docker.docker_installed) return { tone: "err", text: "Docker isn't installed" };
  return { tone: "warn", text: "Docker Desktop isn't running" };
}

/** The memory limit applies to Docker only: hidden when bubblewrap or this PC runs commands on Linux. */
export const showsMemoryLimit = (info: TerminalLike | null | undefined, dockerRuns: boolean) => !isLinuxBackend(info) || dockerRuns;
