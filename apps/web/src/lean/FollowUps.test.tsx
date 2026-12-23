import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { FollowUpQueue } from "./FollowUps";

const nothing = () => undefined;
const queue = (unsent: React.ComponentProps<typeof FollowUpQueue>["unsent"]) => renderToStaticMarkup(
  <FollowUpQueue items={[]} paused={false} notice="" busy={false} unsent={unsent} chatName={() => "Trip plan"}
    onRequeue={nothing} onDropUnsent={nothing} onEdit={nothing} onRemove={nothing} onResume={nothing} />);

describe("a follow-up that could not go back to its queue", () => {
  it("is shown in full, whatever chat is open, with a way to queue it again", () => {
    const html = queue([{ session: "A", item: { message: "book the train", client_request_id: "q1", claim_id: "c1" } }]);
    expect(html).toContain('role="alert"');
    expect(html).toContain("Trip plan");
    expect(html).toContain("book the train");
    expect(html).toContain("Queue again");
  });

  it("nothing waiting, nothing shown", () => {
    expect(queue([])).toBe("");
  });
});
