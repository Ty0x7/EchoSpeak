import { describe, expect, it } from "vitest";
import { terminalWhere } from "./terminalWhere";

describe("terminalWhere", () => {
  it("uses the backend's label, the same words as the TUI", () => {
    expect(terminalWhere({ label: "Auto → Sandbox (bubblewrap)", resolved: "bwrap" })).toEqual({ label: "Auto → Sandbox (bubblewrap)", sandboxed: true });
    expect(terminalWhere({ label: "Auto → This PC", resolved: "host" })).toEqual({ label: "Auto → This PC", sandboxed: false });
  });
  it("is empty for an older backend without a label", () => {
    expect(terminalWhere({ resolved: "bwrap" })).toBeNull();
    expect(terminalWhere(null)).toBeNull();
  });
});
