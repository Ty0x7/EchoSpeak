import { describe, expect, it } from "vitest";
import { autoBody, cardFor, isLinuxBackend, sandboxBody, showsMemoryLimit, sandboxUnavailable, sandboxValue, statusLine, usesDocker } from "./terminalView";

// Shapes the backend really sends (terminal_status): resolved is the saved mode when it isn't Auto.
const linuxBwrap = { platform: "linux", mode: "auto", label: "Auto → Sandbox (bubblewrap)", resolved: "bwrap", host_shell: "bash", bwrap: { available: true, detail: "ok" }, docker: { docker_installed: true, docker_running: false, detail: "daemon off" } };
const linuxNothing = { platform: "linux", mode: "auto", label: "Auto → This PC", resolved: "host", host_shell: "bash", bwrap: { available: false, detail: "user namespaces are disabled" }, docker: { docker_installed: false, docker_running: false, detail: "docker not installed" } };
const linuxSavedBwrapDown = { platform: "linux", mode: "bwrap", label: "Sandbox (unavailable)", resolved: "bwrap", host_shell: "bash", bwrap: { available: false, detail: "bwrap can't create a sandbox here: Permission denied" }, docker: { docker_installed: false, docker_running: false, detail: "docker not installed" } };
const linuxDockerOnly = { platform: "linux", mode: "auto", label: "Auto → Sandbox (Docker)", resolved: "docker", host_shell: "bash", bwrap: { available: false, detail: "bubblewrap (bwrap) isn't installed" }, docker: { docker_installed: true, docker_running: true, container_running: true } };
const macBackend = { platform: "darwin", mode: "auto", label: "Auto → This PC", resolved: "host", host_shell: "bash", bwrap: { available: false, detail: "bwrap is Linux only" }, docker: { docker_installed: false, docker_running: false } };
const windowsDocker = { platform: "win32", mode: "auto", label: "Auto → Sandbox (Docker)", resolved: "docker", host_shell: "PowerShell 7", docker: { docker_installed: true, docker_running: true, container_running: true } };
const windowsOff = { platform: "win32", mode: "auto", label: "Auto → This PC", resolved: "host", host_shell: "PowerShell 7", docker: { docker_installed: true, docker_running: false } };

describe("Settings > Terminal on Linux", () => {
  it("the Sandbox choice saves bwrap when it works, even with Docker installed", () => {
    expect(sandboxValue(linuxBwrap)).toBe("bwrap");
  });
  it("saves bwrap, never docker, when Docker isn't installed", () => {
    expect(sandboxValue(linuxNothing)).toBe("bwrap");
    expect(sandboxUnavailable(linuxNothing)).toBe(true);
    expect(sandboxUnavailable(linuxBwrap)).toBe(false);
  });
  it("saves docker where there is no bwrap (Windows, macOS)", () => {
    expect(sandboxValue(windowsDocker)).toBe("docker");
    expect(sandboxValue(null)).toBe("docker");
    expect(sandboxUnavailable(windowsOff)).toBe(false);
  });
  it("the status line says what Auto resolves to, with no Docker Desktop hint", () => {
    expect(statusLine(linuxBwrap, "auto")).toEqual({ tone: "ok", text: "Auto → Sandbox (bubblewrap)" });
    const down = statusLine(linuxNothing, "auto");
    expect(down.text).toContain("Auto → This PC");
    expect(down.text).toContain("user namespaces are disabled");
    expect(down.text).not.toMatch(/docker/i);
    expect(down.tone).toBe("warn");
  });
  it("a saved sandbox that can't start is red, never a green 'Sandbox (bubblewrap)'", () => {
    const s = statusLine(linuxSavedBwrapDown, "sandbox");
    expect(s.tone).toBe("err");
    expect(s.text).toContain("Sandbox (unavailable)");
    expect(s.text).toContain("Permission denied");
    expect(s.text).not.toMatch(/docker|\(bubblewrap\)/i);
  });
  it("uses the backend's Docker wording, the same as the TUI /status", () => {
    expect(statusLine(linuxDockerOnly, "auto")).toMatchObject({ tone: "ok", text: "Auto → Sandbox (Docker)" });
    expect(statusLine(windowsDocker, "auto")).toMatchObject({ tone: "ok", text: "Auto → Sandbox (Docker)" });
    expect(statusLine({ ...windowsDocker, mode: "docker", label: "Sandbox (Docker)" }, "sandbox").text).toBe("Sandbox (Docker)");
  });
  it("Docker state beside the label, not instead of it", () => {
    const stopped = { ...windowsDocker, docker: { docker_installed: true, docker_running: true, container_running: false, image_ready: true } };
    expect(statusLine(stopped, "auto")).toEqual({ tone: "warn", text: "Auto → Sandbox (Docker)", help: "Sandbox stopped (starts on first command)" });
  });
  it("a saved Docker that isn't running is red with the unavailable label", () => {
    const down = { ...windowsOff, mode: "docker", label: "Sandbox (unavailable)", resolved: "docker" };
    expect(statusLine(down, "sandbox")).toMatchObject({ tone: "err" });
    expect(statusLine(down, "sandbox").text).toContain("Sandbox (unavailable)");
  });
  it("the memory limit shows when Docker is the sandbox on Linux, not for bubblewrap", () => {
    expect(showsMemoryLimit(linuxDockerOnly, usesDocker(linuxDockerOnly, "auto", "auto"))).toBe(true);
    expect(showsMemoryLimit(linuxBwrap, usesDocker(linuxBwrap, "auto", "auto"))).toBe(false);
    expect(showsMemoryLimit(windowsDocker, true)).toBe(true);
  });
  it("a mac backend reports bwrap but is not Linux", () => {
    expect(isLinuxBackend(macBackend)).toBe(false);
    expect(autoBody(macBackend)).toMatch(/Docker Desktop/);
    expect(sandboxValue(macBackend)).toBe("docker");
    expect(sandboxUnavailable(macBackend)).toBe(false);
    expect(isLinuxBackend({ bwrap: { available: true } })).toBe(true); // an older backend without platform
  });
  it("Docker controls stay hidden when bwrap runs the commands", () => {
    expect(usesDocker(linuxBwrap, "auto", "auto")).toBe(false);
    expect(usesDocker(linuxBwrap, "sandbox", "bwrap")).toBe(false);
    expect(usesDocker(windowsDocker, "auto", "auto")).toBe(true);
  });
  it("the descriptions do not mention Docker Desktop on Linux", () => {
    expect(autoBody(linuxBwrap)).not.toMatch(/docker/i);
    expect(sandboxBody(linuxBwrap)).not.toMatch(/docker|container/i);
    expect(autoBody(windowsDocker)).toMatch(/Docker Desktop/);
  });
});

describe("Settings > Terminal elsewhere is unchanged", () => {
  it("Auto with Docker off keeps the Docker Desktop hint", () => {
    expect(statusLine(windowsOff, "auto").text).toBe("Auto → This PC · start Docker Desktop to use the sandbox");
  });
  it("Docker running reports the container", () => {
    expect(statusLine(windowsDocker, "sandbox")).toEqual({ tone: "ok", text: "Auto → Sandbox (Docker)", help: "Sandbox running" });
  });
  it("maps saved modes to cards", () => {
    expect(["auto", "docker", "bwrap", "host", ""].map(cardFor)).toEqual(["auto", "sandbox", "sandbox", "host", "auto"]);
  });
});
