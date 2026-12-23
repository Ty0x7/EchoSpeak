import React from "react";
import { Face, Icon } from "../Chrome";

/**
 * The pictures of the research articles and short findings (drawn by Scenes.tsx). A picture that counts something
 * draws the count from its article: 48 then 83 of a hundred, 44 runs of which 2 were passed by mistake.
 */
const at = (vars: Record<string, string | number>) => vars as React.CSSProperties;
const range = (n: number) => Array.from({ length: n }, (_, i) => i);

/** A hundred of Echo's shape: finished tasks have a face. 48 at first, then 83. */
export function Hundred() {
  return (
    <div className="rs-hundred">
      {range(100).map((i) => <i key={i} data-part={i < 48 ? "a" : i < 83 ? "b" : "c"} style={at({ "--i": i < 48 ? i : i - 48 })} />)}
    </div>
  );
}

export function HarnessLift() {
  return (
    <>
      <div className="rs-count">
        <span className="rs-was"><b>48%</b>Before</span>
        <span className="rs-now"><b>83%</b>After</span>
      </div>
      <Hundred />
    </>
  );
}

const WEIGHTS = [1, 0, -1, 0, 1, 1, -1, 0, -1, 1, 0, 0, 1, -1, 0, 1, -1, 1, 0, -1, 0, 1, 1, 0, -1, -1, 0, 1];
const SIGN: Record<string, string> = { "-1": "−1", "0": "0", "1": "+1" };

/** A 27B model, stored as −1, 0 and +1, landing on an 8 GB card. */
export function BigModel() {
  return (
    <>
      <div className="rs-model"><b>27B</b></div>
      <div className="rs-gpu">
        <header><b>Graphics card</b><span>8 GB</span></header>
        <div>{WEIGHTS.map((w, i) => <i key={i} data-w={w} style={at({ "--i": i, "--row": Math.floor(i / 7) })}>{SIGN[w]}</i>)}</div>
      </div>
    </>
  );
}

/** Three weights, turning over. */
export function Ternary() {
  return <div className="rs-ternary">{[-1, 0, 1].map((w, i) => <i key={w} data-w={w} style={at({ "--i": i })}><b>{SIGN[w]}</b></i>)}</div>;
}

/** The agent says it is done; the checks say otherwise. The example is the article's. */
export function Claims() {
  return (
    <>
      <Face className="rs-echo" />
      <p className="rs-say rs-say-a">All done!</p>
      <p className="rs-say rs-say-b">Not done yet.</p>
      <div className="rs-card rs-checks">
        <b>What really happened</b>
        {[["Account created", true], ["Account verified", false], ["Logged in", false]].map(([label, ok], i) => (
          <p key={String(label)} data-ok={String(ok)} style={at({ "--i": i })}><span><Icon name={ok ? "check" : "x"} size={15} /></span>{label}</p>
        ))}
      </div>
    </>
  );
}

const PATHS = ["M41 50C55 50 55 27 69 27", "M41 50C55 50 55 73 69 73", "M88 27C102 27 102 50 119 50", "M88 73C102 73 102 50 119 50"];

/** The same tasks through two versions, then a judge that is neither of them. */
export function Method() {
  return (
    <>
      <svg viewBox="0 0 160 100">
        {PATHS.map((d) => <path key={d} d={d} className="rs-wire" />)}
        {PATHS.map((d, i) => <path key={d} d={d} pathLength="1" className="rs-pulse" style={at({ "--i": i < 2 ? 0 : 1 })} />)}
      </svg>
      <div className="rs-card rs-node rs-node-a"><b>Same tasks</b>{range(3).map((i) => <i key={i} className="sc-ln" style={{ width: `${90 - i * 16}%` }} />)}</div>
      <div className="rs-arm rs-arm-a"><Face /><b>Before</b></div>
      <div className="rs-arm rs-arm-b"><Face /><b>After</b></div>
      <div className="rs-card rs-node rs-node-b"><b>Judge</b>{["Tests", "Files", "Logs"].map((name, i) => <p key={name} style={at({ "--i": i })}><span><Icon name="check" size={13} /></span>{name}</p>)}</div>
    </>
  );
}

/** One block for each gigabyte: 8 of graphics memory, 16 of system memory. */
export function Hardware() {
  return (
    <div className="rs-hardware">
      {[["Graphics memory", 8], ["System memory", 16]].map(([label, n], row) => (
        <div key={label} className="rs-card"><header><b>{label}</b><span>{n} GB</span></header><div>{range(Number(n)).map((i) => <i key={i} style={at({ "--i": i + row * 8 })} />)}</div></div>
      ))}
    </div>
  );
}

/** Tasks done right before and after the same fixes, of 100, by model (docs/research/five-model-evaluation.md). */
const MODELS = [["Qwen", 78, 91], ["Gemma", 71, 82], ["DeepSeek", 13, 27], ["Ministral", 62, 60], ["Granite", 82, 80]] as const;
export function FiveModels() {
  return (
    <div className="rs-card rs-race">
      {MODELS.map(([name, from, to], i) => (
        <p key={name} data-up={to > from} style={at({ "--i": i, "--from": from, "--to": to })}><b>{name}</b><span><i /><Face /></span></p>
      ))}
    </div>
  );
}

/** Facts written in the same words, kept apart. */
export function LookAlike() {
  return (
    <div className="rs-facts">
      {["My neighbour is Sofia.", "My neighbour is Kofi.", "My neighbour is Lena."].map((fact, i) => <p key={fact} className="rs-card" style={at({ "--i": i })}><Face />{fact}</p>)}
    </div>
  );
}

/** The newer version of a fact goes on top. */
export function Newest() {
  return (
    <div className="rs-newest">
      <p className="rs-card rs-old">My monitor is a Halden.<small>Earlier</small></p>
      <p className="rs-card rs-new">It’s a Corvin now.<small>Newest</small></p>
    </div>
  );
}

/** The model sleeps; the conversation waits on disk. */
export function Sleep() {
  return (
    <>
      <span className="rs-ring" /><span className="rs-ring" />
      <Face className="rs-sleeper" />
      <div className="rs-card rs-saved"><Icon name="file" size={15} /><b>Conversation</b></div>
      <div className="rs-disk"><b>Disk</b></div>
    </>
  );
}

/** Echo Companion watches the sessions and says what matters. */
export function Companion() {
  return (
    <>
      {["Claude Code", "Codex", "Echo"].map((name, i) => <div key={name} className="rs-card rs-session" style={at({ "--i": i })}><b>{name}</b><i className="sc-ln" style={{ width: "86%" }} /><i className="sc-ln" style={{ width: "58%" }} /></div>)}
      {range(3).map((i) => <span key={i} className="rs-signal" style={at({ "--i": i })} />)}
      <Face className="rs-watcher" />
      <p className="rs-say rs-say-c">Codex finished. Two things are still open.</p>
    </>
  );
}

/** Two rows of thinking, then an answer. */
function Lanes({ rows }: { rows: [name: string, thinking: number, pace: number][] }) {
  return (
    <div className="rs-lanes">
      {rows.map(([name, thinking, pace]) => (
        <div key={name} className="rs-card" style={at({ "--n": thinking, "--pace": `${pace}s` })}>
          <b>{name}</b>
          <p>{range(thinking).map((i) => <i key={i} style={at({ "--i": i })} />)}<span><Icon name="check" size={13} />Answer</span></p>
        </div>
      ))}
    </div>
  );
}
/** Four times the thinking, a little quicker at each step. */
export const Slower = () => <Lanes rows={[["9B model", 3, 0.3], ["27B model", 12, 0.24]]} />;
/** Half the thinking, the same passes. */
export const LessThinking = () => <Lanes rows={[["High", 10, 0.26], ["Low", 5, 0.26]]} />;

/** A written procedure, and the requests that go past it. */
export function Unread() {
  return (
    <>
      <div className="rs-book"><b>How to do this</b><i className="sc-ln" style={{ width: "80%" }} /><i className="sc-ln" style={{ width: "62%" }} /></div>
      <div className="rs-belt">{range(6).map((i) => <span key={i} style={at({ "--i": i })}><Face /></span>)}</div>
    </>
  );
}

const MISSED = [16, 29];
/** The 44 runs that were labelled blind. The scorer had passed two it shouldn't have. */
export function Scorer() {
  return <div className="rs-runs">{range(44).map((i) => <i key={i} data-missed={MISSED.includes(i)} style={at({ "--i": i % 11 })}><Icon name="check" size={13} />{MISSED.includes(i) ? <Icon name="x" size={13} /> : null}</i>)}<span /></div>;
}

/** Every case of a rule, compared with its proof. */
export function Proof() {
  return <><div className="rs-cases" /><div className="rs-cases rs-cases-on" /><span className="rs-seal"><Icon name="check" size={40} /></span></>;
}

/** A page with an instruction hidden in it, and the reader that stops it. */
export function Reader() {
  return (
    <>
      <div className="sc-page"><b>Web page</b>{[92, 78, 88, 64].map((w, i) => <i key={i} className={i === 2 ? "sc-ln sc-ln-mark" : "sc-ln"} style={{ width: `${w}%` }} />)}</div>
      <div className="rs-card rs-reader"><b>Reader</b><p><i /><i /><i /></p></div>
      <span className="rs-planted" />
      <Face className="rs-behind" />
    </>
  );
}
