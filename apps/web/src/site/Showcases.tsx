import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Face, Icon } from "./Chrome";
import "./showcases.css";

/**
 * "Give an agent a job to finish": a drawn example of one small job. Glados finds why a price goes below zero,
 * fixes the line and runs the tests. It plays by itself while it is on screen, with a pause button; choosing a step
 * stops it there. With reduced motion it opens on the finished job. The picture is hidden from screen readers, which
 * get the sentence under it instead.
 */
const STAGES = [
  { label: "Attach", ms: 3000, say: "", note: "You attach the project and ask. A big discount pushes the price below zero." },
  { label: "Read", ms: 3400, say: "Found it. The discount has no lower limit.", note: "Glados reads the code and finds the line that goes below zero." },
  { label: "Fix", ms: 3600, say: "I’ll stop it at zero.", note: "It changes that one line." },
  { label: "Test", ms: 3400, say: "Running the project’s tests.", note: "It runs the project’s tests in the sandbox." },
  { label: "Done", ms: 5200, say: "Fixed. All three tests pass.", note: "All three tests pass, and the price stops at zero." },
];
const LAST = STAGES.length - 1;

function Work() {
  return (
    <div className="w-window" aria-hidden="true">
      <div className="w-chat">
        <p className="w-ask">A big discount makes the price go below zero. Fix it and run the tests.</p>
        {STAGES.map(({ say }, i) => say ? <p key={say} className="w-say" data-at={i}><Face tone="dark" size={30} /><span>{say}</span></p> : null)}
      </div>
      <div className="w-desk">
        <div className="w-code">
          <header><Icon name="file" size={15} /><b>price.py</b><em>Shop</em></header>
          <code><i>def</i> total(price, discount):</code>
          <code className="w-old"><span>return price - discount</span></code>
          <code className="w-new"><span>return <b>max(0, </b>price - discount<b>)</b></span></code>
          <span className="w-scan" />
        </div>
        <div className="w-tests">
          <header><Icon name="terminal" size={15} /><b>python -m unittest</b><em>Sandbox</em></header>
          {["A normal discount", "A discount bigger than the price", "No discount"].map((name, i) => <p key={name} style={{ ["--i" as string]: i }}><span><Icon name="check" size={14} /></span>{name}</p>)}
          <strong className="w-pass"><Icon name="check" size={16} />Checks pass</strong>
        </div>
      </div>
    </div>
  );
}

export function AgentWalkthrough() {
  const [stage, setStage] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [visible, setVisible] = useState(false);
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { setPlaying(false); setStage(LAST); }
    const el = panel.current;
    if (!el) return;
    const watch = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: 0.3 });
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const running = playing && visible;
  useEffect(() => {
    if (!running) return;
    const timer = window.setTimeout(() => setStage((n) => (n + 1) % STAGES.length), STAGES[stage].ms);
    return () => window.clearTimeout(timer);
  }, [running, stage]);

  return (
    <section id="watch" className="shell h-agents" aria-labelledby="agents-title" tabIndex={-1}>
      <div className="h-agents-copy">
        <h2 id="agents-title">Give an agent a job to finish.</h2>
        <p>Follow one small job. The agent reads the project, makes the change and runs the tests, then tells you how it went.</p>
      </div>
      <div className="w-panel" ref={panel} data-stage={stage} data-running={running} style={{ ["--at" as string]: stage, ["--ms" as string]: `${STAGES[stage].ms}ms` }}>
        <Work />
        <div className="w-steps">
          <button type="button" className="w-play" onClick={() => setPlaying((on) => !on)} aria-label={playing ? "Pause the example" : "Play the example"}><i data-on={playing} /></button>
          <div role="group" aria-label="Steps of the example">
            <span className="w-walker" aria-hidden="true"><Face tone="dark" size={34} /></span>
            {STAGES.map(({ label }, i) => (
              <button key={label} type="button" aria-pressed={stage === i} data-done={i < stage} onClick={() => { setPlaying(false); setStage(i); }}><i />{label}</button>
            ))}
          </div>
        </div>
        <p className="w-note" aria-live={playing ? "off" : "polite"}>{STAGES[stage].note}</p>
      </div>
      <Link className="text-link h-agents-link" to="/docs/agents">Meet the agents<Icon name="arrow" size={16} /></Link>
    </section>
  );
}
