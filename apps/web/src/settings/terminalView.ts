// What Settings › Terminal shows and saves, from what the backend reports (GET /lean/terminal).
// On Linux the sandbox is bubblewrap (bwrap): the Sandbox choice saves it, and Docker is never offered.
import { terminalWhere } from "./terminalWhere";

export type TerminalLike = {
  label?: string;
  resolved?: string;
  host_shell?: string;
  bwrap?: { available?: boolean; detail?: string };
  docker?: { docker_installed?: boolean; docker_running?: boolean; container_running?: boolean; image_ready?: boolean; detail?: string };
  setup?: { running: boolean; message: string; ok: boolean | null };
};

export type TerminalCard = "auto" | "sandbox" | "host";
type Tone = "ok" | "warn" | "err" | "idle";

/** Only Linux reports a bwrap entry; that is how the app knows Docker is not the sandbox here. */
export const isLinuxBackend = (info: TerminalLike | null | undefined) => Boolean(info?.bwrap);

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

/** The status line: what is true now, using the backend's own words for where commands run. */
export function statusLine(info: TerminalLike | null | undefined, card: TerminalCard): { tone: Tone; text: string } {
  if (!info) return { tone: "idle", text: "Checking…" };
  const where = terminalWhere(info);
  const docker = info.docker || {};
  const linux = isLinuxBackend(info);
  if (card === "host") return { tone: "ok", text: `${where?.label || "This PC"} · ${info.host_shell || ""}`.replace(/ · $/, "") };
  if (info.resolved === "bwrap") return { tone: "ok", text: where?.label || "Sandbox (bubblewrap)" };
  if (linux) {
    // Auto fell back, or a sandbox that can't start: say so, and never suggest Docker Desktop.
    const why = info.bwrap?.detail ? ` · ${info.bwrap.detail}` : "";
    if (card === "auto") return { tone: "warn", text: `${where?.label || "Auto → This PC"}${why}` };
    if (info.resolved !== "docker") return { tone: "err", text: `Sandbox can't start${why}` };
  }
  if (card === "auto" && info.resolved !== "docker") {
    return { tone: "ok", text: `${where?.label || "Running on this PC"} · start Docker Desktop to use the sandbox` };
  }
  if (info.setup?.running) return { tone: "warn", text: info.setup.message || "Setting up…" };
  if (!docker.docker_installed) return { tone: "err", text: "Docker isn't installed" };
  if (!docker.docker_running) return { tone: "warn", text: "Docker Desktop isn't running" };
  if (docker.container_running) return { tone: "ok", text: "Sandbox running" };
  return { tone: "warn", text: docker.image_ready ? "Sandbox stopped (starts on first command)" : "Sandbox not set up yet" };
}
