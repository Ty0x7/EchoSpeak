import { describe, expect, it } from "vitest";
import { clearQuestion, clearResult } from "./AdvancedSection";

describe("Settings › Memory › Clear all", () => {
  it("asks about what it deletes, not about every memory", () => {
    expect(clearQuestion(false)).toBe("Delete the memories saved only for this chat? Memories shared by all your chats are kept.");
    expect(clearQuestion(true)).toContain("this project and this chat?");
  });

  it("says what was deleted and what was kept", () => {
    expect(clearResult(0, 12)).toBe("Nothing was deleted. Kept 12 shared by all your chats; you can delete them one at a time.");
    expect(clearResult(1, 1)).toBe("Deleted 1 memory. Kept 1 shared by all your chats; you can delete it one at a time.");
    expect(clearResult(3, 0)).toBe("Deleted 3 memories.");
  });
});
