import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { saveProblem, settingsNotice } from "./settingsLive";
import { SettingsAlerts } from "./SettingsPanel";

const answer = (body: string, status = 503) => new Response(body, { status });

describe("a save that didn't work out", () => {
  it("says a change is saved but not in use yet, in the backend's words", async () => {
    expect(await saveProblem(answer('{"detail": "Saved, not in use yet: why.", "saved": true}')))
      .toEqual({ message: "Saved, not in use yet: why.", saved: true });
  });

  it("never calls any other failure saved", async () => {
    expect(await saveProblem(answer('{"detail": "The keyring is locked."}'))).toEqual({ message: "The keyring is locked.", saved: false });
    expect(await saveProblem(answer("Internal Server Error", 500))).toEqual({ message: "Internal Server Error", saved: false });
    expect(await saveProblem(answer("", 502))).toEqual({ message: "HTTP 502", saved: false });
  });
});

describe("what Settings shows above every page", () => {
  it("shows the damaged settings file and nothing about other issues", () => {
    const damaged = { key: "settings_file", message: "Your settings file was damaged." };
    expect(settingsNotice({ issues: [{ key: "cloud.api_key", message: "Add a key" }, damaged] })).toBe(damaged.message);
    expect(settingsNotice({ issues: [{ key: "cloud.api_key", message: "Add a key" }] })).toBe("");
    expect(settingsNotice({})).toBe("");
  });

  it("shows both problems in full, and nothing when there are none", () => {
    const html = renderToStaticMarkup(<SettingsAlerts notice="File damaged." saveError="Not in use yet." />);
    expect(html).toContain("File damaged.");
    expect(html).toContain("Not in use yet.");
    expect(renderToStaticMarkup(<SettingsAlerts notice="" saveError="" />)).toBe("");
  });
});
