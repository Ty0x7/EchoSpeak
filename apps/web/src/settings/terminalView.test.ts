import { describe, expect, it } from "vitest";
import { autoBody, cardFor, sandboxBody, sandboxUnavailable, sandboxValue, statusLine, usesDocker } from "./terminalView";

const linuxBwrap = { label: "Auto → Sandbox (bubblewrap)", resolved: "bwrap", host_shell: "bash", bwrap: { available: true, detail: "ok" }, docker: { docker_installed: true, docker_running: false, detail: "daemon off" } };
const linuxNothing = { label: "Auto → This PC", resolved: "host", host_shell: "bash", bwrap: { available: false, detail: "user namespaces are disabled" }, docker: { docker_installed: false, docker_running: false, detail: "docker not installed" } };
const windowsDocker = { label: "Auto → Sandbox (Docker)", resolved: "docker", host_shell: "PowerShell 7", docker: { docker_installed: true, docker_running: true, container_running: true } };
const windowsOff = { label: "Auto → This PC", resolved: "host", host_shell: "PowerShell 7", docker: { docker_installed: true, docker_running: false } };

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
  it("a saved sandbox that can't start is an error, not 'Docker isn't installed'", () => {
    const s = statusLine(linuxNothing, "sandbox");
    expect(s.tone).toBe("err");
    expect(s.text).not.toMatch(/docker/i);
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
    expect(statusLine(windowsDocker, "sandbox")).toEqual({ tone: "ok", text: "Sandbox running" });
  });
  it("maps saved modes to cards", () => {
    expect(["auto", "docker", "bwrap", "host", ""].map(cardFor)).toEqual(["auto", "sandbox", "sandbox", "host", "auto"]);
  });
});
