import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "./Chrome";
import { PixelSprite, setVisiting } from "./echo/PixelEcho";
import "./terminal.css";

/**
 * The terminal client, with pixel Echo on top of its window. The lines are copied from a recording of the real client
 * (tests/uilab.py with a scripted model), with the path, a few lines and the timings left out. They play once when the
 * section comes into view; with reduced motion the finished job is simply there. While the section is on screen the
 * pixel Echo that follows the pointer steps aside, so there is only one.
 */
const WAITS = [500, 2300, 1300, 1700, 1500, 1300]; // before each stage: typed, read, edited, tested, checked, done
const LAST = WAITS.length;
const ASK = "The focus timer shows negative minutes. Fix it and run the tests.";

function Screen() {
  return (
    <div className="t-screen">
      <div className="t-banner">
        <svg viewBox="0 0 14 12" shapeRendering="crispEdges"><path d="M0 0h14v12H0zM3 4v4h2V4zM9 4v4h2V4z" fillRule="evenodd" /></svg>
        <p><b>EchoSpeak</b><br />Echo · Personal agent · your model<br />~/lantern · ask for risky actions</p>
      </div>
      <p className="t-ask" data-at="1"><i>›</i><span>{ASK}</span></p>
      <div data-at="2"><p><b>●</b> I’ll read the timer first.</p><p className="t-dim">✓ Read timer.py · 3 lines</p></div>
      <div data-at="3">
        <p><b>●</b> Found it: the time is subtracted with no floor.</p>
        <p className="t-dim">✓ <strong>Edited timer.py</strong> · +1 −1</p>
        <p className="t-diff" data-side="old">2 -  return total - elapsed</p>
        <p className="t-diff" data-side="new">2 +  return max(0, total - elapsed)</p>
      </div>
      <div data-at="4"><p><b>●</b> Now the tests.</p><p className="t-dim">✓ Ran python -m unittest · OK · in sandbox</p></div>
      <p className="t-dim" data-at="5">✓ Checks pass · 0 failed, 2 passed</p>
      <div data-at="6"><p><b>●</b> Fixed. The timer stops at zero, and both tests pass.</p><p className="t-done">◆ Done · Checks pass</p></div>
      <div className="t-input"><i>›</i><span>Build a feature, fix a bug, or explore your code</span></div>
      <p className="t-foot"><span>lantern · ◇ ask for risky actions</span><span>← sessions · ? for shortcuts</span></p>
    </div>
  );
}

export function TerminalShow() {
  const panel = useRef<HTMLDivElement>(null);
  const [stage, setStage] = useState(LAST);
  const [visible, setVisible] = useState(false);
  const started = useRef(false);

  useEffect(() => {
    const el = panel.current;
    if (!el) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const watch = new IntersectionObserver(([entry]) => {
      setVisible(entry.isIntersecting);
      if (!still) setVisiting(entry.isIntersecting);
      if (entry.isIntersecting && !still && !started.current) { started.current = true; setStage(0); }
    }, { threshold: 0.35 });
    watch.observe(el);
    return () => { watch.disconnect(); setVisiting(false); };
  }, []);

  useEffect(() => {
    if (!visible || stage >= LAST) return;
    const timer = window.setTimeout(() => setStage((n) => n + 1), WAITS[stage]);
    return () => window.clearTimeout(timer);
  }, [visible, stage]);

  return (
    <section className="shell h-term" aria-labelledby="term-title">
      <div className="t-panel" ref={panel} data-stage={stage} data-here={visible}>
        <div className="t-copy">
          <h2 id="term-title">Echo lives in your terminal too.</h2>
          <p>Type <code>echospeak</code> in any folder. It’s the same Echo, with the same chats, agents and settings, so you can start in the terminal and carry on in the desktop app.</p>
          <div className="t-actions">
            <Link className="text-link" to="/docs/terminal-setup">Set up the terminal<Icon name="arrow" size={16} /></Link>
            {stage >= LAST ? <button type="button" className="t-again" onClick={() => setStage(0)}>Play it again</button> : null}
          </div>
        </div>
        <div className="t-window" role="img" aria-label="An example in the terminal: Echo is asked to fix a timer that shows negative minutes. It reads the file, changes one line, runs the tests in the sandbox, and reports that the checks pass.">
          <div className="px t-echo" data-mood={stage >= LAST ? "stand" : "walk"} data-hop={stage === LAST && started.current ? "" : undefined} aria-hidden="true">
            <i className="px-ring" /><i className="px-ring" />
            <span className="px-jump"><PixelSprite /></span>
          </div>
          <div className="t-frame" aria-hidden="true"><Screen /></div>
        </div>
      </div>
      <p className="t-source">An example, copied from the real terminal app and shortened.</p>
    </section>
  );
}
