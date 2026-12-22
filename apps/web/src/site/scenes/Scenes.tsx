import React, { useEffect, useRef } from "react";
import { Face, Icon } from "../Chrome";
import { StudyArt } from "../research/StudyArt";
import "./scenes.css";

/**
 * Small animated pictures of what an update or a feature does. They are drawings, not recordings: decoration for the
 * text beside them, hidden from screen readers. Each one also reads as a still picture (reduced motion), and moves
 * only while it is on screen.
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

const SCENES = {
  gate: { tone: "blue", draw: Gate },
  restart: { tone: "ink", draw: Restart },
  split: { tone: "pale", draw: Split },
  sandbox: { tone: "blue", draw: Sandbox },
  checklist: { tone: "pale", draw: Checklist },
  deny: { tone: "ink", draw: Deny },
} as const;
export type SceneName = keyof typeof SCENES;
export const isScene = (name: string): name is SceneName => name in SCENES;

/** A scene by name, or the drawing of a research article by its slug. */
export function Scene({ name, className = "" }: { name: string; className?: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const seen = new IntersectionObserver(([entry]) => { el.dataset.play = String(entry.isIntersecting); }, { threshold: 0.25 });
    seen.observe(el);
    return () => seen.disconnect();
  }, [name]);
  if (!isScene(name)) return <div ref={box} className={`sc sc-study ${className}`} aria-hidden="true"><StudyArt slug={name} /></div>;
  const { tone, draw: Draw } = SCENES[name];
  return <div ref={box} className={`sc sc-${name} sc-tone-${tone} ${className}`} aria-hidden="true"><div className="sc-in"><div className="sc-fit"><Draw /></div></div></div>;
}
