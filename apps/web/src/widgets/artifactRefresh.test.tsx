import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountHook } from "../dashboard/hookHarness";

vi.mock("react", async () => (await import("../dashboard/hookHarness")).react);
vi.mock("./CodeBlock", () => ({ CodeBlock: () => null, CopyButton: () => null }));
vi.mock("./env", () => ({ openExternal: () => undefined }));
vi.mock("./Mermaid", () => ({ MermaidDiagram: () => null }));
vi.mock("./RichMarkdown", () => ({ RichMarkdown: () => null }));

import { ArtifactPanel, artifactSaved, type OpenArtifact } from "./ArtifactPanel";

let latest: number;
let gets: string[];
let edited: string;
let offline: boolean;

/** Every element the panel rendered, in order. */
const elements = (node: any, out: any[] = []): any[] => {
  if (Array.isArray(node)) node.forEach((child) => elements(child, out));
  else if (node && typeof node === "object") { out.push(node); elements(node.props?.children, out); }
  return out;
};
const settle = () => new Promise((resolve) => setTimeout(resolve, 10));

const openPanel = async (opened: OpenArtifact) => {
  let artifact = opened;
  const panel = mountHook(() => (ArtifactPanel as any)({
    embedded: true, apiBase: "http://echo", artifactId: artifact.id, version: artifact.version, latest: artifact.latest,
    onClose: () => undefined, onEdit: (_id: string, version: number) => { edited = `v${version}`; },
  }));
  await settle();
  const find = (match: (element: any) => boolean) => elements(panel.current).find(match);
  return {
    async show(next: OpenArtifact) { artifact = next; panel.rerender(); await settle(); },
    async saved(version: number) { latest = version; await this.show(artifactSaved(artifact, "a1", version)); },
    async pick(version: number) {
      find((el) => el.props["aria-label"] === "Artifact version").props.onChange({ target: { value: String(version) } });
      await settle();
    },
    heading: () => String(find((el) => el.type === "small").props.children).match(/v\d+( of \d+)?/)?.[0],
    copies: () => find((el) => el.props.text !== undefined && typeof el.type === "function").props.text,
    button: (label: string) => find((el) => el.type === "button" && [el.props["aria-label"], el.props.children].includes(label)),
    hasCopy: () => Boolean(find((el) => el.props.text !== undefined && typeof el.type === "function")),
    edits: () => { find((el) => /^Edit/.test(String(el.props.children))).props.onClick(); return edited; },
  };
};

beforeEach(() => {
  latest = 1; gets = []; edited = ""; offline = false;
  vi.stubGlobal("window", new EventTarget());
  vi.stubGlobal("fetch", async (url: string) => {
    gets.push(url);
    if (offline) throw new TypeError("Failed to fetch");
    const n = Number(new URL(url).searchParams.get("version")) || latest;
    return new Response(JSON.stringify({
      id: "a1", title: "Notes", kind: "markdown", language: "", version: latest, versions: latest,
      history: Array.from({ length: latest }, (_, index) => ({ n: index + 1, title: "Notes", at: 0, note: "" })),
      current: { n, title: "Notes", content: `content ${n}` },
    }));
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("an open artifact when Echo saves a new version", () => {
  it("moves to it, and Copy and Edit use it", async () => {
    const panel = await openPanel(artifactSaved(null, "a1", 1));
    expect(gets.length).toBe(1);
    await panel.saved(2);
    expect(panel.heading()).toBe("v2 of 2");
    expect(panel.copies()).toBe("content 2");
    expect(panel.edits()).toBe("v2");
    await panel.saved(3);
    expect(panel.heading()).toBe("v3 of 3");
  });

  it("moves to it when the newest version was opened from its card", async () => {
    latest = 2;
    const panel = await openPanel({ id: "a1", version: 2 });
    await panel.saved(3);
    expect(panel.heading()).toBe("v3 of 3");
  });

  it("stays on an older version picked in the panel, and says there is a newer one", async () => {
    latest = 2;
    const panel = await openPanel({ id: "a1", version: 2 });
    await panel.pick(1);
    await panel.saved(3);
    expect(panel.heading()).toBe("v1 of 3");
    expect(panel.copies()).toBe("content 1");
  });

  it("stays on an older version opened from its card", async () => {
    latest = 2;
    const panel = await openPanel({ id: "a1", version: 1 });
    await panel.saved(3);
    expect(panel.heading()).toBe("v1 of 3");
  });

  it("follows again once the newest version is picked", async () => {
    latest = 2;
    const panel = await openPanel(artifactSaved(null, "a1", 2));
    await panel.pick(1);
    await panel.pick(2);
    await panel.saved(3);
    expect(panel.heading()).toBe("v3 of 3");
  });

  it("when the new version can't be loaded, offers no copy or edit of the old one, and Try again loads it", async () => {
    const panel = await openPanel(artifactSaved(null, "a1", 1));
    offline = true;
    await panel.saved(2);
    expect(panel.heading()).toBeUndefined();
    expect(panel.hasCopy()).toBe(false);
    expect(panel.button("Download")).toBeUndefined();
    expect(panel.button("Edit with Echo")).toBeUndefined();
    offline = false;
    panel.button("Try again").props.onClick();
    await settle();
    expect(panel.heading()).toBe("v2 of 2");
    expect(panel.copies()).toBe("content 2");
    expect(panel.edits()).toBe("v2");
  });

  it("opening it again by hand shows the version asked for", async () => {
    const panel = await openPanel(artifactSaved(null, "a1", 1));
    await panel.saved(2);
    await panel.show({ id: "a1", version: 1 });
    expect(panel.heading()).toBe("v1 of 2");
    await panel.show({ id: "a1" });
    expect(panel.heading()).toBe("v2 of 2");
  });
});
