import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { McpServerRow, sendMcpAction, type McpApproval } from "./AdvancedSection";

const stopped: McpApproval = { name: "my notes", approval: "stopped", detail: "how it starts", message: "It stopped 4 times." };
const html = (item: McpApproval, busy = false) => renderToStaticMarkup(<McpServerRow item={item} busy={busy} onAct={() => {}} />);

/** What pressing the row's button asks for (these tests have no page to click in). */
function press(item: McpApproval): string[] {
  const asked: string[] = [];
  const find = (node: React.ReactNode): void => React.Children.forEach(node, (child) => {
    if (!React.isValidElement<{ onClick?: () => void; children?: React.ReactNode }>(child)) return;
    if (child.type === "button") child.props.onClick?.();
    find(child.props.children);
  });
  find(McpServerRow({ item, busy: false, onAct: (verb) => asked.push(verb) }));
  return asked;
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("an app server that needs the owner", () => {
  it("offers Start again when it stopped by itself, and says why", () => {
    expect(html(stopped)).toContain("Start again");
    expect(html(stopped)).toContain("Stopped by itself");
    expect(html(stopped)).toContain("It stopped 4 times.");
    expect(html(stopped)).not.toContain("Approve");
    expect(html(stopped, true)).toContain("Starting…");
    expect(html(stopped, true)).toContain("disabled");
    expect(press(stopped)).toEqual(["reconnect"]);
  });

  it("still asks for approval when it is new or changed", () => {
    for (const approval of ["new", "changed", "tools_changed"]) {
      expect(html({ ...stopped, approval })).toContain("Approve");
      expect(html({ ...stopped, approval })).not.toContain("Start again");
      expect(press({ ...stopped, approval })).toEqual(["approve"]);
    }
  });

  it("sends the request for that server, and shows the backend's reason when it fails", async () => {
    const fetched = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetched);
    await sendMcpAction("http://echo", "my notes", "reconnect");
    expect(fetched).toHaveBeenCalledWith("http://echo/lean/mcp/my%20notes/reconnect", { method: "POST" });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ detail: "No such server" }), { status: 404 }));
    await expect(sendMcpAction("http://echo", "gone", "reconnect")).rejects.toThrow("No such server");
  });
});
