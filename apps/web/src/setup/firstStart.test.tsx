import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { allowed, allowPatch, currentModel, pcFacts, starterJobs, suggestion, type Look } from "./firstStart";
import { AllowStep } from "./OtherSteps";
import { StarterRow } from "./StarterJobs";

const look = (over: Partial<Look> = {}): Look => ({
  pc: { system: "Linux", card: { name: "Card", gb: 8 }, ram_gb: 15.5, disk_free_gb: 120 }, models: [], best: null,
  download: { provider: "ollama", model: "m", label: "M", size_gb: 6.6, licence: "Apache 2.0", about: "" }, download_problem: "",
  program: { id: "ollama", name: "Ollama", url: "", running: true, installed: true }, job: null, ...over,
});
const best = { provider: "ollama", program: "Ollama", base_url: "", model: "here", size_gb: 2, loaded: false };
const job = { id: "1", provider: "ollama", model: "m", base_url: "", status: "stopped", progress: 0.4, detail: "" };

describe("first start", () => {
  it("suggests one thing: what is there, else a download, else the program or a key", () => {
    expect(suggestion(look({ best }))).toBe("use");
    expect(suggestion(look())).toBe("download");
    expect(suggestion(look({ program: { ...look().program, running: false } }))).toBe("open-program");
    expect(suggestion(look({ program: { ...look().program, running: false, installed: false } }))).toBe("get-program");
    expect(suggestion(look({ download: null, download_problem: "Too little memory." }))).toBe("key");
    expect(suggestion(look({ job, best }))).toBe("job");
    expect(suggestion(look({ job: { ...job, status: "completed" }, best }))).toBe("use");
  });
  it("shows memory as the size on the box, and says when there is no usable card", () => {
    expect(pcFacts(look().pc)).toEqual(["Card, 8 GB", "16 GB memory", "120 GB free on disk"]);
    expect(pcFacts({ ...look().pc, card: null })[0]).toBe("No graphics card I can use");
  });
  it("shows the safe choices to a new person, and leaves someone's own permissions alone", () => {
    expect(allowed({})).toBe("read");
    expect(allowed(allowPatch("files"))).toBe("files");
    const own = { ...allowPatch("files"), allow_terminal_commands: true };
    expect(allowed(own)).toBe("own");
    const html = renderToStaticMarkup(<AllowStep s={own} save={async () => undefined} />);
    expect(html).toContain("It stays that way");
    expect(html.match(/aria-pressed="true"/g)?.length).toBe(1); // only the privacy mode
  });
  it("says that a cloud model can't answer in Private mode", () => {
    const html = (s: object) => renderToStaticMarkup(<AllowStep s={s} save={async () => undefined} />);
    expect(html({ use_local_models: false, privacy_mode: "private" })).toContain("can&#x27;t answer in this mode");
    expect(html({ use_local_models: true, privacy_mode: "private" })).not.toContain("in this mode");
  });
  it("offers only jobs that work with what is switched on", () => {
    const texts = (s: object) => starterJobs(s).map(row => row.text).join(" ");
    expect(texts({ privacy_mode: "offline" })).not.toContain("Search the web");
    expect(texts({})).not.toContain("Make a web page");
    expect(texts(allowPatch("files"))).toContain("Make a web page");
  });
  it("offers the way back to setup instead of jobs while there is no model", () => {
    expect(currentModel({ use_local_models: false, default_cloud_provider: "openai", openai: { model: "x" } })).toBe("");
    const none = renderToStaticMarkup(<StarterRow settings={{ local: {} }} onPick={() => undefined} />);
    expect(none).toContain("Choose a model");
    expect(renderToStaticMarkup(<StarterRow settings={{ local: { model_name: "m" } }} onPick={() => undefined} />)).toContain("Plan my week");
  });
});
