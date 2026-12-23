import React, { useEffect, useRef, useState } from "react";
import { PixelSprite, setVisiting } from "./echo/PixelEcho";
import "./abilities.css";

/**
 * What Echo does: six short jobs that play in a terminal, one after another, while pixel Echo acts each one out beside
 * the title. The wording of the steps is the terminal client's own (tui/state.py, tui/theme.py); the jobs are made up.
 * It plays only while it is on screen. Paused, the job that is chosen is simply there, finished. With reduced motion nothing moves by itself: the first job
 * is there, finished, and the others open when they are pressed.
 */
const Ask = ({ children }: { children: React.ReactNode }) => <p className="t-ask"><i>›</i><span>{children}</span></p>;
const Say = ({ children }: { children: React.ReactNode }) => <p><b>●</b> {children}</p>;
const Step = ({ children }: { children: React.ReactNode }) => <p className="t-dim">✓ {children}</p>;
const End = ({ children }: { children: React.ReactNode }) => <p className="t-done">{children}</p>;

const ABILITIES = [
  {
    act: "think", title: "Works in your project",
    text: "Attach a folder you trust and switch on editing. Echo changes the code, runs the tests, and keeps a copy of a file before overwriting it.",
    lines: [
      <Ask>Let people add a gift note to an order.</Ask>,
      <Step>Read order.py · 12 lines</Step>,
      <Step><strong>Edited order.py</strong> · +1 −0</Step>,
      <p className="t-diff" data-side="new">8 +  gift_note: str = ""</p>,
      <Step>Ran python -m unittest · OK · in sandbox</Step>,
      <End>◆ Done · Checks pass</End>,
    ],
  },
  {
    act: "check", title: "Says what was checked",
    text: "After project work, you see whether the result was verified, partly verified or not verified. Work that wasn’t checked is marked not verified.",
    lines: [
      <Ask>Tidy the order code, and explain it in the guide.</Ask>,
      <Step><strong>Edited order.py</strong> · +4 −9</Step>,
      <Step>Ran python -m unittest · OK · in sandbox</Step>,
      <Step><strong>Edited guide.md</strong> · +6 −0</Step>,
      <Say>The code passed its tests. Nothing has checked the guide yet.</Say>,
      <End>◇ Finished (not verified)</End>,
    ],
  },
  {
    act: "search", title: "Looks things up",
    text: "It searches the web, reads pages and PDFs, and shows the sources it used.",
    lines: [
      <Ask>How do I count the days to a date in Python?</Ask>,
      <Step>Searched “python days between dates”</Step>,
      <p className="t-dim ab-more">⎿ docs.python.org · datetime</p>,
      <Step>Read 1 page</Step>,
      <Say>Subtract today from the date. The result has a <strong>days</strong> value. [1]</Say>,
      <p className="t-dim">[1] docs.python.org</p>,
    ],
  },
  {
    act: "remember", title: "Remembers",
    text: "Short facts about you and your projects, kept on your computer. You can read, change or delete each one.",
    lines: [
      <Ask>Remember that I like short answers.</Ask>,
      <Step>Saved to memory</Step>,
      <Say>Got it. Short answers.</Say>,
      <Ask>/memory</Ask>,
      <p className="t-dim">Memory · 2 item(s)</p>,
      <dl className="ab-table"><dt>preference</dt><dd>Likes short answers</dd><dt>note</dt><dd>Shop prices include tax</dd></dl>,
    ],
  },
  {
    act: "team", title: "Works as a team",
    text: "Jarvis researches and Glados builds. Add your own agents, give each its own model, or put them in a group chat.",
    lines: [
      <Ask>Find a good way to email receipts, then add it.</Ask>,
      <p className="ab-hand">→ Echo handed work to Jarvis: compare ways to send a receipt</p>,
      <p><b>●</b> <strong>Jarvis</strong> Python can send it with no extra package.</p>,
      <p className="ab-hand">→ Jarvis handed work to Glados: add the receipt email</p>,
      <Step>Ran python -m unittest · OK · in sandbox</Step>,
      <End>◆ Done · Checks pass</End>,
    ],
  },
  {
    act: "dance", title: "Fits how you work",
    text: "Use the desktop app, the terminal or your voice, and connect other apps through MCP.",
    lines: [
      <Ask>/voice on</Ask>,
      <p className="t-dim">Echo reads replies aloud</p>,
      <Ask>What’s left on the shop?</Ask>,
      <Say>Two things: the receipt email, and the guide.</Say>,
      <Ask>/sessions</Ask>,
      <dl className="ab-table"><dt>shop</dt><dd>Add a gift note to an order</dd><dt>shop</dt><dd>What’s left on the shop?</dd></dl>,
    ],
  },
];

/** The things pixel Echo acts with, on the same grid of big pixels as its body. */
const PROPS: Record<string, React.ReactNode> = {
  think: <>
    <svg className="ab-thought" viewBox="0 0 13 9">
      <path className="px-o" d="M3 0h9v1H3zM2 1h1v5H2zM12 1h1v5h-1zM3 6h9v1H3zM0 7h2v2H0z" /><path className="px-w" d="M3 1h9v5H3z" />
      <path className="px-b" d="M4 3h1v2H4z" /><path className="px-b" d="M7 3h1v2H7z" /><path className="px-b" d="M10 3h1v2h-1z" />
    </svg>
    <svg className="ab-idea" viewBox="0 0 9 11">
      <path className="px-o" d="M2 0h5v1H2zM1 1h1v1H1zM7 1h1v1H7zM0 2h1v4H0zM8 2h1v4H8zM1 6h1v1H1zM7 6h1v1H7zM2 7h1v3H2zM6 7h1v3H6zM3 10h3v1H3z" />
      <path className="px-l" d="M2 1h5v1H2zM1 2h7v4H1zM2 6h5v1H2zM3 7h3v1H3z" /><path className="px-w" d="M2 2h2v2H2z" /><path className="px-b" d="M3 8h3v2H3z" />
    </svg>
  </>,
  check: <svg className="ab-check" viewBox="0 0 9 9"><path className="px-b" d="M0 0h9v9H0z" /><path className="px-w" d="M7 2h1v1H7zM6 3h2v1H6zM1 4h1v1H1zM5 4h2v1H5zM1 5h2v1H1zM4 5h2v1H4zM2 6h3v1H2zM3 7h1v1H3z" /></svg>,
  search: <svg className="ab-glass" viewBox="0 0 10 10"><path className="px-o" d="M1 0h5v1H1zM0 1h1v5H0zM6 1h1v5H6zM1 6h5v1H1zM7 7h1v1H7zM8 8h2v2H8z" /><path className="px-l" d="M1 1h5v5H1z" opacity=".35" /></svg>,
  remember: <svg className="ab-note" viewBox="0 0 8 6"><path className="px-o" d="M0 0h8v6H0z" /><path className="px-w" d="M1 1h6v4H1z" /><path className="px-b" d="M2 2h4v1H2zM2 4h2v1H2z" /></svg>,
  team: <><span className="ab-mate"><PixelSprite /></span><span className="ab-mate"><PixelSprite /></span></>,
  dance: <><svg className="ab-tune" viewBox="0 0 5 7"><path className="px-b" d="M2 0h3v2H3v4H0V4h2z" /></svg><svg className="ab-tune" viewBox="0 0 5 7"><path className="px-b" d="M2 0h3v2H3v4H0V4h2z" /></svg></>,
};

/** Pixel Echo acting one of them out, on a title's line. Also on the EchoBench page. A new `key` starts the act over. */
export function ActingEcho({ act }: { act: string }) {
  return (
    <div className="px ab-echo" data-act={act} aria-hidden="true">
      <i className="px-shadow" /><span className="ab-body"><PixelSprite /></span>{PROPS[act]}
    </div>
  );
}

const FOLLOWER = "abilities";

export function Abilities() {
  const area = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(0);
  const [round, setRound] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [visible, setVisible] = useState(false);
  const { act, lines } = ABILITIES[index];
  const show = (next: number) => { setIndex(next); setRound((n) => n + 1); };

  useEffect(() => {
    if (!area.current || !head.current) return;
    const watch = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: 0.3 });
    const title = new IntersectionObserver(([entry]) => setVisiting(FOLLOWER, entry.isIntersecting));
    watch.observe(area.current);
    title.observe(head.current);
    return () => { watch.disconnect(); title.disconnect(); setVisiting(FOLLOWER, false); };
  }, []);

  return (
    <section className="shell h-does" aria-labelledby="does-title">
      <div className="ab" ref={area} data-playing={playing} data-seen={visible}>
        <div className="ab-head" ref={head}>
          <h2 id="does-title">What Echo <span>does</span></h2>
          <ActingEcho act={act} key={`echo-${round}`} />
          <button type="button" className="ab-pause" aria-label={playing ? "Pause the six jobs" : "Play the six jobs"} onClick={() => setPlaying((on) => !on)}>
            <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true">{playing ? <path d="M3 2h4v12H3zM9 2h4v12H9z" /> : <path d="M4 2l10 6-10 6z" />}</svg>
            <span>{playing ? "Pause" : "Play"}</span>
          </button>
        </div>
        <div className="ab-stage">
          <div className="ab-window" aria-hidden="true">
            <div className="t-screen" key={round}>
              {lines.map((line, i) => <div className="ab-line" style={{ "--i": i } as React.CSSProperties} key={i}>{line}</div>)}
              <div className="t-input"><i>›</i><span>Build a feature, fix a bug, or explore your code</span></div>
              <p className="t-foot"><span>shop · ◇ ask for risky actions</span><span>← sessions · ? for shortcuts</span></p>
            </div>
          </div>
          <ol className="ab-list">
            {ABILITIES.map(({ title, text }, i) => (
              <li key={title} data-on={i === index}>
                <h3><button type="button" aria-expanded={i === index} aria-controls={`does-${i}`} onClick={() => show(i)}>{title}</button></h3>
                <div className="ab-text" id={`does-${i}`}><p>{text}</p></div>
                {i === index ? <i className="ab-bar" key={round} onAnimationEnd={() => show((index + 1) % ABILITIES.length)} /> : null}
              </li>
            ))}
          </ol>
        </div>
      </div>
      <p className="t-source">Made-up jobs, in the terminal app’s own words.</p>
    </section>
  );
}
