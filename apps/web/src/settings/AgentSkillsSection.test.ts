import { describe, expect, it } from "vitest";

import { skillToolsLine } from "./AgentSkillsSection";

// Skills with their own tools: the review screen says what approval turns on (review round 1, finding 8).
describe("skillToolsLine", () => {
  it("names the tools approval turns on before the owner approves", () => {
    expect(skillToolsLine({ status: "needs_review", tools: ["docs_find_existing"] })).toBe(
      "Approving it also turns on: docs_find_existing (read-only tools that look through the conversation's project).",
    );
    expect(skillToolsLine({ status: "changed", tools: ["a", "b"] })).toContain("Approving it also turns on: a, b");
  });

  it("names them as the skill's tools once approved, and says nothing when there are none", () => {
    expect(skillToolsLine({ status: "approved", tools: ["find_hardcoded_answers"] })).toContain(
      "Tools it brings: find_hardcoded_answers",
    );
    expect(skillToolsLine({ status: "needs_review", tools: [] })).toBe("");
    expect(skillToolsLine({ status: "approved" })).toBe("");
  });
});
