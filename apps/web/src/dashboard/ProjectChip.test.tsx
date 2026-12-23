import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ProjectChip, chipLabel } from "./ProjectChip";

const projects = [{ id: "p1", name: "Travel", workspace_root: "/work/travel", git_metadata: { is_repository: true, branch: "spring" } }];
const chip = (projectId: string, folder = "") => renderToStaticMarkup(
  <ProjectChip projects={projects} projectId={projectId} folder={folder} onProject={async () => {}} onFolder={async () => {}} />);

describe("the project in the message box's tool row", () => {
  it("names the project and can take the chat out of it", () => {
    const html = chip("p1", "/work/travel");
    expect(html).toContain('aria-label="Project: Travel"');
    expect(html).toContain('aria-label="Take this chat out of Travel"');
    expect(html).toContain("/work/travel\nBranch: spring");
  });

  it("says so when there is none, with nothing to remove", () => {
    const html = chip("");
    expect(html).toContain("No project");
    expect(html).not.toContain("Take this chat out");
  });

  it("names a folder that is no longer a saved project, on Linux and Windows", () => {
    expect(chip("", "/work/old-site/")).toContain('aria-label="Take this chat out of old-site"');
    expect(chipLabel(undefined, "C:\\work\\old-site\\")).toBe("old-site");
  });
});
