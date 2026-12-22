import React, { useRef } from "react";
import { Face, Icon } from "../Chrome";
import * as R from "./ResearchScenes";
import { usePlay } from "./usePlay";
import "./scenes.css";
import "./research-scenes.css";

/**
 * Small animated pictures of what an update or a feature does. They are drawings, not recordings: decoration for the
 * text beside them, hidden from screen readers. Each one also reads as a still picture (reduced motion), and moves
 * only while it is on screen.
 *
 * Two grounds only, Echo's blue and its pale tint, with white cards on both. Amber marks what needs a look.
 */
function Lines({ widths, mark }: { widths: number[]; mark?: number }) {
  return <>{widths.map((w, i) => <i key={i} className={i === mark ? "sc-ln sc-ln-mark" : "sc-ln"} style={{ width: `${w}%`, ["--i" as string]: i }} />)}</>;
}

function Gate() {
  return (
    <>
      <div className="sc-page"><b>Web page</b><Lines widths={[92, 78, 88, 64, 84, 52]} mark={3} /></div>
      <span className="sc-dot" />
      <Face className="sc-echo" />
      <div className="sc-ask">
        <b>Send this to another site?</b>
        <small>Echo has just read outside content.</small>
        <span className="sc-buttons"><i>Deny</i><i className="sc-press">Allow</i></span>
      </div>
    </>
  );
}

function Restart() {
  return (
    <div className="sc-term">
      <header><Icon name="terminal" size={14} /><b>Project terminal</b></header>
      <code>$ npm run dev</code>
      <code className="sc-soft">ready</code>
      <span className="sc-cut" />
      <p><span className="sc-was">Running</span><span className="sc-is">Ended, result not seen</span></p>
      <code className="sc-again">$ npm test<i /></code>
    </div>
  );
}

function Split() {
  return (
    <>
      <div className="sc-tray sc-tray-a"><b>Graphics card</b></div>
      <div className="sc-tray sc-tray-b"><b>Memory</b></div>
      {Array.from({ length: 12 }, (_, i) => <i key={i} className="sc-slat" data-side={i % 3 === 0 ? "a" : "b"} style={{ ["--i" as string]: i, ["--row" as string]: i % 3 === 0 ? i / 3 : i - 1 - Math.floor(i / 3) }} />)}
    </>
  );
}

function Sandbox() {
  return (
    <>
      <span className="sc-wall sc-wall-2" /><span className="sc-wall sc-wall-1" />
      <div className="sc-wall sc-wall-0"><Face className="sc-echo" /><b><Icon name="file" size={14} /> Your project</b></div>
      {["Keyrings", "Browser profiles", "Credentials", "Network"].map((name, i) => <em key={name} className="sc-out" data-at={i}>{name}</em>)}
      <span className="sc-try" />
    </>
  );
}

function Checklist() {
  return (
    <ol className="sc-list">
      {["Find the timer bug", "Stop it at zero", "Add a test", "Run the tests"].map((task, i) => (
        <li key={task} style={{ ["--i" as string]: i }}><span><Icon name="check" size={17} /></span>{task}</li>
      ))}
    </ol>
  );
}

function Deny() {
  return (
    <div className="sc-ask sc-ask-solo">
      <b>Delete old-build?</b>
      <small>This removes a folder from your project.</small>
      <span className="sc-buttons"><i className="sc-press">Deny</i><i>Allow</i></span>
      <p>Declined. Nothing was deleted.</p>
    </div>
  );
}

const SCENES: Record<string, { tone: "blue" | "pale" | "none"; draw: React.ComponentType }> = {
  gate: { tone: "blue", draw: Gate },
  restart: { tone: "blue", draw: Restart },
  split: { tone: "pale", draw: Split },
  sandbox: { tone: "blue", draw: Sandbox },
  checklist: { tone: "pale", draw: Checklist },
  deny: { tone: "pale", draw: Deny },
  ternary: { tone: "pale", draw: R.Ternary },
  newest: { tone: "pale", draw: R.Newest },
  sleep: { tone: "blue", draw: R.Sleep },
  "big-model": { tone: "pale", draw: R.BigModel },
  companion: { tone: "blue", draw: R.Companion },
  // Research articles, by slug.
  "same-model-better-harness": { tone: "blue", draw: R.HarnessLift },
  "bonsai-27b-on-8gb": { tone: "pale", draw: R.BigModel },
  "evidence-based-execution": { tone: "blue", draw: R.Claims },
  "one-harness-five-models": { tone: "pale", draw: R.FiveModels },
  "facts-that-look-alike": { tone: "blue", draw: R.LookAlike },
  "research-methodology": { tone: "blue", draw: R.Method },
  "accessible-hardware": { tone: "pale", draw: R.Hardware },
  "reader-fails-open": { tone: "blue", draw: R.Reader },
  // Short findings.
  slower: { tone: "pale", draw: R.Slower },
  unread: { tone: "pale", draw: R.Unread },
  scorer: { tone: "pale", draw: R.Scorer },
  proof: { tone: "pale", draw: R.Proof },
  "less-thinking": { tone: "pale", draw: R.LessThinking },
  hundred: { tone: "none", draw: R.Hundred },
};
export const isScene = (name: string) => SCENES[name] !== undefined;

/** A scene by name; a research article's scene has its slug. */
export function Scene({ name, className = "" }: { name: string; className?: string }) {
  const box = useRef<HTMLDivElement>(null);
  usePlay(box, name);
  if (!isScene(name)) return null;
  const { tone, draw: Draw } = SCENES[name];
  return <div ref={box} className={`sc sc-${name} sc-tone-${tone} ${className}`} aria-hidden="true"><div className="sc-in"><div className="sc-fit"><Draw /></div></div></div>;
}
