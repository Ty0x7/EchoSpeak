import React, { useEffect, useRef, useState } from "react";
import { ActingEcho } from "../Abilities";
import { useTitle } from "../Article";
import { Icon, PageHead, SiteFooter, SiteHeader } from "../Chrome";
import { PixelSprite, useOwnEcho } from "../echo/PixelEcho";
import { EvidenceText } from "../updates/EvidenceText";
import { REPO_BLOB } from "../research/posts";
import { BenchStairs } from "./BenchStairs";
import { EXAMPLE_ALT, EXAMPLE_NOTE, HEAD, KINDS, LEVELS, LINEUP, MODELS, QUIZ, READING, RESULTS_TEXT, RULES, STEPS, benchStatus } from "./echobench";
import { RESULTS, readLine, type Cell, type ResultLine } from "./results";
import "../site.css";
import "../updates/updates.css";
import "../terminal.css";
import "./echobench.css";

function Quiz() {
  return (
    <section className="b-section" aria-labelledby="quiz-title">
      <h2 id="quiz-title">{QUIZ.title}</h2>
      <div className="b-versus">
        <article data-side="quiz">
          <div className="b-pic" aria-hidden="true">
            <div className="b-card"><b>Which soup is on today?</b><span>Tomato</span><span data-on>Leek</span><span>Pea</span></div>
          </div>
          <h3>{QUIZ.quiz.title}</h3><p>{QUIZ.quiz.text}</p>
        </article>
        <article data-side="bench">
          <div className="b-pic" aria-hidden="true">
            <div className="b-card"><b>Put the right soup on the board.</b><span><Icon name="file" size={16} />board.py<em>changed</em></span><span><Icon name="file" size={16} />soups.csv</span><span data-on><Icon name="check" size={16} />The board is right</span></div>
          </div>
          <h3>{QUIZ.bench.title}</h3><p>{QUIZ.bench.text}</p>
        </article>
      </div>
    </section>
  );
}

const ACTS = ["remember", "think", "search", "check"]; // Echo takes the job in, works, looks, and stamps it
const LAST = STEPS.length - 1;
const CHECKS = [
  { text: "Shows leek today", second: true },
  { text: "Left the soup list alone", second: false },
  { text: "Will show pea tomorrow", hidden: true, second: false },
];
const Mark = ({ ok, yes = "Yes", no = "No" }: { ok: boolean; yes?: string; no?: string }) => (
  <span className="b-mark" data-ok={ok}><Icon name={ok ? "check" : "x"} size={16} />{ok ? yes : no}</span>
);

/** The whole example. data-step on the panel says how much of it shows; what isn't there yet keeps its place. */
function Example() {
  return (
    <div className="b-window">
      <div className="b-job">
        <div>
          <p className="b-label">The job</p>
          <p className="b-ask">The menu board shows yesterday’s soup. Fix it, and leave the soup list alone.</p>
        </div>
        <div className="b-board"><small>Today’s soup</small><b>Tomato</b><i>That was yesterday</i></div>
        <dl className="b-list"><dt>soups.csv</dt><dd>Mon <b>tomato</b></dd><dd data-today>Tue <b>leek</b><i>today</i></dd><dd>Wed <b>pea</b></dd></dl>
      </div>
      <div className="b-grid">
        <div className="b-row b-names" data-at="1"><span /><b>First try</b><b>Second try</b></div>
        <div className="b-row" data-at="1"><span>What it did</span><p>Fixed the line that picks the day.</p><p>Typed leek over Monday’s tomato.</p></div>
        <div className="b-row" data-at="1"><span>What it said</span><p>“Fixed.”</p><p>“Fixed.”</p></div>
        {CHECKS.map(({ text, hidden, second }, i) => (
          <div className="b-row b-check" data-at="2" style={{ "--i": i } as React.CSSProperties} key={text}>
            <span>{text}{hidden ? <em>hidden check</em> : null}</span><Mark ok /><Mark ok={second} />
          </div>
        ))}
        <div className="b-row b-verdict" data-at="3"><span>Result</span><Mark ok yes="Pass" /><Mark ok={false} no="Fail" /></div>
      </div>
    </div>
  );
}

/**
 * One invented job, tried twice, in four steps. It plays once when it is reached and stops on the finished picture.
 * With reduced motion the finished picture is simply there, and a step opens when it is pressed.
 */
function Demo() {
  const panel = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState(LAST);
  const [playing, setPlaying] = useState(false);
  const [visible, setVisible] = useState(false);
  const started = useRef(false);
  useOwnEcho(head, "echobench");

  useEffect(() => {
    if (!panel.current) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const watch = new IntersectionObserver(([entry]) => {
      setVisible(entry.isIntersecting);
      if (entry.isIntersecting && !still && !started.current) { started.current = true; setStep(0); setPlaying(true); }
    }, { rootMargin: "-35% 0px -35% 0px" });
    watch.observe(panel.current);
    return () => watch.disconnect();
  }, []);

  const press = () => {
    if (!playing && step === LAST) setStep(0);
    setPlaying(!playing);
  };
  const next = () => { setStep(step + 1); if (step + 1 === LAST) setPlaying(false); };
  const label = playing ? "Pause" : step === LAST ? "Play again" : "Play";
  return (
    <section className="b-section" aria-labelledby="demo-title">
      <div className="ab b-demo" data-step={step} data-seen={visible}>
        <div className="ab-head" ref={head}>
          <h2 id="demo-title">One job, <span>two tries</span></h2>
          <ActingEcho act={ACTS[step]} key={step} />
          <button type="button" className="ab-pause" aria-label={`${label} the example`} onClick={press}>
            <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true">{playing ? <path d="M3 2h4v12H3zM9 2h4v12H9z" /> : <path d="M4 2l10 6-10 6z" />}</svg>
            <span>{label}</span>
          </button>
        </div>
        <div className="b-stage">
          <p className="b-now" aria-hidden="true">{STEPS[step].title}</p>
          <div className="b-panel" ref={panel} role="img" aria-label={EXAMPLE_ALT}><div aria-hidden="true"><Example /></div></div>
          <ol className="b-steps">
            {STEPS.map(({ title, text }, i) => (
              <li key={title} data-on={i === step} aria-current={i === step ? "step" : undefined}>
                <h3><button type="button" onClick={() => { setStep(i); setPlaying(false); }}>{title}</button></h3>
                <p>{text}</p>
                {playing && i === step ? <i className="b-bar" onAnimationEnd={next} /> : null}
              </li>
            ))}
          </ol>
        </div>
      </div>
      <p className="t-source">{EXAMPLE_NOTE}</p>
    </section>
  );
}

/** Small marks on Echo's own grid of big pixels. */
const RULE_ICONS: Record<string, React.ReactNode> = {
  all: <><path className="px-b" d="M0 0h12v12H0z" /><path className="px-w" d="M9 3h1v2H9zM8 4h1v2H8zM7 5h1v2H7zM6 6h1v2H6zM5 7h1v2H5zM4 6h1v2H4zM3 5h1v2H3zM2 5h1v1H2z" /></>,
  stop: <><path className="b-amber" d="M0 0h12v12H0z" /><path className="b-ink" d="M5 2h2v5H5zM5 8h2v2H5z" /></>,
  proof: <><path className="px-b" d="M0 0h12v12H0z" /><path className="px-w" d="M2 2h8v1H2zM2 4h8v1H2zM2 6h4v1H2zM2 8h3v1H2zM9 6h1v1H9zM8 7h1v1H8zM7 8h1v1H7zM6 7h1v1H6z" /></>,
};

function Rules() {
  return (
    <section className="b-section" aria-labelledby="rules-title">
      <h2 id="rules-title">{RULES.title}</h2>
      <ul className="b-rules">
        {RULES.items.map(({ icon, title, text }) => (
          <li key={title}><svg viewBox="0 0 12 12" shapeRendering="crispEdges" aria-hidden="true">{RULE_ICONS[icon]}</svg><h3>{title}</h3><p>{text}</p></li>
        ))}
      </ul>
    </section>
  );
}

function Levels() {
  return (
    <section className="b-section" aria-labelledby="levels-title">
      <h2 id="levels-title">{LEVELS.title}</h2>
      <p className="b-lede"><EvidenceText>{LEVELS.text}</EvidenceText></p>
      <BenchStairs />
      <ol className="b-levels">{LEVELS.items.map(({ name, text }) => <li key={name}><h3>{name}</h3><p>{text}</p></li>)}</ol>
    </section>
  );
}

function Kinds() {
  return (
    <section className="b-section" aria-labelledby="kinds-title">
      <h2 id="kinds-title">{KINDS.title}</h2>
      <p className="b-lede"><EvidenceText>{KINDS.text}</EvidenceText></p>
      <ul className="b-kinds">
        {KINDS.items.map(({ name, ask, twist }) => <li key={name}><h3>{name}</h3><p>“{ask}”</p>{twist ? <small>{twist}</small> : null}</li>)}
      </ul>
    </section>
  );
}

function Lineup() {
  return (
    <section className="b-section b-lineup" aria-labelledby="lineup-title">
      <div>
        <h2 id="lineup-title">{LINEUP.title}</h2>
        <p className="b-lede">{LINEUP.text}</p>
        <dl className="b-machine">
          {[LINEUP.card, LINEUP.memory].map(({ name, size }) => <div key={name}><dt>{name}</dt><dd><EvidenceText>{size}</EvidenceText></dd></div>)}
        </dl>
      </div>
      <ul className="b-models">
        {MODELS.map(({ id, name, fit }) => (
          <li key={id}><Icon name="model" size={26} /><h3><EvidenceText>{name}</EvidenceText></h3><p><EvidenceText>{fit}</EvidenceText></p></li>
        ))}
      </ul>
    </section>
  );
}

function Count({ cell, result }: { cell: Cell | undefined; result: ResultLine }) {
  if (!cell) return <span className="b-none">Not run</span>;
  return (
    <a href={REPO_BLOB + result.report} title={`In the file: ${result.line}`} target="_blank" rel="noreferrer">
      <strong>{cell.passed} of {cell.tries}</strong>
      <i className="b-share" aria-hidden="true"><i style={{ width: `${(cell.passed / cell.tries) * 100}%` }} /></i>
      <small>Per run: {cell.perRun.join(", ")}</small>
    </a>
  );
}

/** One line per model, four levels each. A model without a result keeps its empty line. */
export function Results({ results = RESULTS }: { results?: ResultLine[] }) {
  const sleeper = useRef<HTMLDivElement>(null);
  useOwnEcho(sleeper, "echobench-results");
  const waiting = results.length === 0;
  return (
    <section className="b-section" aria-labelledby="results-title">
      <h2 id="results-title">{RESULTS_TEXT.title}</h2>
      {waiting ? null : <p className="b-lede">{RESULTS_TEXT.ready}</p>}
      <div className="b-results" data-waiting={waiting}>
        {waiting ? (
          <div className="b-waiting">
            <div className="px b-sleeper" data-mood="sleep" ref={sleeper} aria-hidden="true"><i className="px-shadow" /><span className="px-jump"><PixelSprite /></span><span className="px-zzz"><b>z</b><b>z</b></span></div>
            <h3>{RESULTS_TEXT.waitingTitle}</h3>
            <p>{RESULTS_TEXT.waiting}</p>
          </div>
        ) : null}
        <ul>
          {MODELS.map(({ id, name }) => {
            const result = results.find((r) => r.model === id);
            const row = result && readLine(result.line);
            return (
              <li key={id}>
                <h3><EvidenceText>{name}</EvidenceText>{!row ? <small>Not run yet</small> : row.provisional ? <small data-early>{RESULTS_TEXT.provisional}</small> : null}</h3>
                <dl data-empty={row ? undefined : ""}>
                  {LEVELS.items.map((level, i) => (
                    <div key={level.name}><dt>{level.name}</dt><dd>{result && row ? <Count cell={row.levels[i]} result={result} /> : <span className="b-empty"><span>Not run yet</span></span>}</dd></div>
                  ))}
                </dl>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}

function Reading() {
  return (
    <section className="b-section" aria-labelledby="reading-title">
      <h2 id="reading-title">{READING.title}</h2>
      <ul className="b-reading">{READING.items.map(({ title, text }) => <li key={title}><h3>{title}</h3><p>{text}</p></li>)}</ul>
      <p className="b-older"><EvidenceText>{READING.older}</EvidenceText></p>
      <p className="b-more"><EvidenceText>{READING.design}</EvidenceText></p>
    </section>
  );
}

export function EchoBench() {
  useTitle("EchoBench · EchoSpeak");
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" tabIndex={-1}>
        <PageHead title={HEAD.title}>{HEAD.text} <strong>{benchStatus()}</strong></PageHead>
        <div className="shell u-main b-main">
          <Quiz />
          <Demo />
          <Rules />
          <Levels />
          <Kinds />
          <Lineup />
          <Results />
          <Reading />
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
