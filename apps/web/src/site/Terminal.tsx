import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "./Chrome";
import { PixelSprite, setVisiting } from "./echo/PixelEcho";
import "./terminal.css";

/**
 * The terminal client, with pixel Echo on top of its window. The lines are copied from a recording of the real client
 * (tests/uilab.py with a scripted model), with the path, a few lines and the timings left out. They play once when the
 * section comes into view; with reduced motion the finished job is simply there. While the section is on screen the
 * pixel Echo that follows the pointer steps aside, so there is only one. On a phone the window is square and scrolls
 * like a terminal, and Echo sits beside the input, as in the client (tui/pet.py).
 */
const WAITS = [500, 2300, 1300, 1700, 1500, 1300]; // before each stage: typed, read, edited, tested, checked, done
const LAST = WAITS.length;
const ASK = "A big discount makes the price go below zero. Fix it and run the tests.";

function Screen() {
  return (
    <div className="t-screen">
      <div className="t-log">
        <div className="t-banner">
          <svg viewBox="0 0 12 12" shapeRendering="crispEdges"><path d="M0 0h12v12H0zM3 4v4h2V4zM7 4v4h2V4z" fillRule="evenodd" /></svg>
          <p><b>EchoSpeak</b><br />Echo · Personal agent · your model<br />~/shop · ask for risky actions</p>
        </div>
        <p className="t-ask" data-at="1"><i>›</i><span>{ASK}</span></p>
        <div data-at="2"><p><b>●</b> I’ll read the price code first.</p><p className="t-dim">✓ Read price.py · 3 lines</p></div>
        <div data-at="3">
          <p><b>●</b> Found it: the discount is taken off with no lower limit.</p>
          <p className="t-dim">✓ <strong>Edited price.py</strong> · +1 −1</p>
          <p className="t-diff" data-side="old">2 -  return price - discount</p>
          <p className="t-diff" data-side="new">2 +  return max(0, price - discount)</p>
        </div>
        <div data-at="4"><p><b>●</b> Now the tests.</p><p className="t-dim">✓ Ran python -m unittest · OK · in sandbox</p></div>
        <p className="t-dim" data-at="5">✓ Checks pass · 0 failed, 3 passed</p>
        <div data-at="6"><p><b>●</b> Fixed. The price stops at zero, and all three tests pass.</p><p className="t-done">◆ Done · Checks pass</p></div>
      </div>
      <div className="t-input"><i>›</i><span>Build a feature, fix a bug, or explore your code</span></div>
      <p className="t-foot"><span>shop · ◇ ask for risky actions</span><span>← sessions · ? for shortcuts</span></p>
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
      if (entry.isIntersecting && !still && !started.current) { started.current = true; setStage(0); }
    }, { threshold: 0.35 });
    const mine = el.querySelector(".t-echo");
    const guest = new IntersectionObserver(([entry]) => setVisiting("terminal", entry.isIntersecting));
    watch.observe(el);
    if (mine) guest.observe(mine);
    return () => { watch.disconnect(); guest.disconnect(); setVisiting("terminal", false); };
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
            <button type="button" className="t-again" aria-disabled={stage < LAST} onClick={() => { if (stage >= LAST) setStage(0); }}>{stage >= LAST ? "Play it again" : "Playing…"}</button>
          </div>
        </div>
        <div className="t-window" role="img" aria-label="An example in the terminal: Echo is asked to fix a price that goes below zero. It reads the file, changes one line, runs the tests in the sandbox, and reports that the checks pass.">
          <div className="px t-echo" data-mood={stage >= LAST ? "stand" : "walk"} data-hop={stage === LAST && started.current ? "" : undefined} aria-hidden="true">
            <i className="px-ring" /><i className="px-ring" />
            <i className="px-shadow" /><span className="px-jump"><PixelSprite /></span>
          </div>
          <div className="t-frame" aria-hidden="true"><Screen /></div>
        </div>
      </div>
      <p className="t-source">An example, copied from the real terminal app and shortened.</p>
    </section>
  );
}
