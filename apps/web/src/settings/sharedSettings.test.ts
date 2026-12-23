import { describe, expect, it } from "vitest";
import { controlOptions, optionDescription, optionLabel, PERMISSION_ROWS, SHARED_SETTINGS, sharedLabel, sharedOptions } from "./sharedSettings";
import { APPROVAL_LABEL } from "../app/sessionOverview";

// Source text of every screen (tests and this list's own file left out), and the terminal's copy of the list.
// This project's tsconfig has no Node types, so files are read through the bundler, not fs.
const sources = import.meta.glob(["../**/*.ts", "../**/*.tsx", "!../**/*.test.*", "!../settings/sharedSettings.ts"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const terminalCopy = import.meta.glob("../../../terminal/echospeak_cli/settings_schema.json", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const source = (suffix: string): string => {
  const hit = Object.entries(sources).find(([name]) => name.endsWith(suffix));
  if (!hit) throw new Error(`no source ${suffix}`);
  return hit[1];
};

describe("the shared settings list", () => {
  it("is the same file the terminal keeps (and the backend's tests hold both to the backend)", () => {
    const terminal = Object.values(terminalCopy)[0];
    expect(terminal).toBeTruthy();
    expect(SHARED_SETTINGS).toEqual(JSON.parse(terminal).settings);
  });

  it("gives every permission the app's name, and Email is one of them", () => {
    expect(PERMISSION_ROWS.map((r) => r.label)).toEqual([
      "Create and edit files", "Run terminal commands", "Browse the web in a real browser", "Open apps", "Open Chrome",
      "Control the desktop", "Email", "Edit EchoSpeak itself",
    ]);
    expect(sharedLabel("enable_system_actions")).toBe("Allow actions on this computer");
  });

  it("describes offline as this PC and the owner's own network, not as nothing leaving the computer", () => {
    expect(optionDescription("privacy_mode", "offline")).toContain("own network");
    expect(optionDescription("privacy_mode", "offline")).not.toContain("Nothing leaves this computer");
  });

  it("names the approval modes the same in the header, the settings and the terminal", () => {
    expect(APPROVAL_LABEL).toEqual({ always: "Ask first", smart: "Ask for risky actions", autonomous: "Work independently", never: "Don't ask" });
    expect(controlOptions("lean_approval_mode").map((o) => o.label)).toEqual(Object.values(APPROVAL_LABEL));
  });

  it("offers effort levels with a label for each", () => {
    expect(sharedOptions("chat_reasoning_effort").map((o) => o.value)).toEqual(["minimal", "low", "medium", "high", "extra_high", "max", "ultra"]);
    expect(optionLabel("chat_reasoning_effort", "extra_high")).toBe("Extra high");
  });

  it("is every setting a look shows in both: each has the app among its surfaces", () => {
    for (const row of SHARED_SETTINGS) expect(row.surfaces, row.key).toContain("app");
  });

  it("is not worded a second time in the app: no shared label is typed as a string in a screen", () => {
    // Reasoning effort and Thinking also head the composer's picker and Echo Code's own effort picker (other controls).
    for (const row of SHARED_SETTINGS.filter((r) => !r.key.startsWith("chat_"))) {
      for (const text of [row.label, ...(row.options || []).map((o) => o.label)].filter((t) => t.length > 9)) {
        for (const [file, body] of Object.entries(sources)) {
          const typed = body.includes(`label="${text}"`) || body.includes(`label: "${text}"`) || body.includes(`label: '${text}'`);
          expect(typed, `${text} typed in ${file}`).toBe(false);
        }
      }
    }
  });

  it("saves read aloud and reasoning effort as settings, not as this window's localStorage", () => {
    const voice = source("/useVoice.ts");
    expect(voice).toContain('"voice_read_aloud"');
    expect(voice).not.toMatch(/useState<boolean>\(\s*\(\) => window\.localStorage\.getItem\("echospeak\.voice\.read_aloud"\)/);
    const main = source("/index.tsx");
    expect(main).toContain('"chat_reasoning_effort"');
    expect(main).toContain('"chat_thinking_enabled"');
  });

  it("has no Humour control: the setting changed nothing", () => {
    expect(source("/CompanionSettings.tsx")).not.toContain("companion_humor");
  });
});

describe("opening Settings › Models never saves for the owner", () => {
  const panel = source("/SettingsPanel.tsx");
  it("does not pick the first listed model when the saved one isn't listed", () => {
    expect(panel).not.toContain("models[0] } })");
  });
  it("does not switch the app to another running one by itself", () => {
    expect(panel).not.toMatch(/if \(other\) void useDetected\(other\)/);
  });
});
