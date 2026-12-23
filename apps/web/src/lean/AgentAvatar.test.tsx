import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AgentAvatar } from "./LeanMessage";

const tone = (id: string, name: string) => renderToStaticMarkup(<AgentAvatar id={id} name={name} />).match(/data-tone="(\w+)"/)?.[1];

describe("agent faces", () => {
  it("Echo is the light one under every id Echo answers with", () => {
    for (const id of ["echo", "chat", "code", "assistant"]) expect(tone(id, "Echo")).toBe("light");
  });
  it("teammates keep their own colour, and a model in Chat keeps its own mark", () => {
    expect(tone("scout", "Jarvis")).toBe("dark");
    expect(tone("chat", "gemma4_12b")).toBeUndefined();
  });
});
