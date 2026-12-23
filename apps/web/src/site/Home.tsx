import React, { useRef } from "react";
import { Link } from "react-router-dom";
import { Icon, PlatformActions, SiteFooter, SiteHeader } from "./Chrome";
import { EchoField } from "./echo/EchoField";
import { EchoPeek } from "./echo/EchoPeek";
import { MorphLink } from "./Morph";
import { Scene } from "./scenes/Scenes";
import { usePlay } from "./scenes/usePlay";
import { AgentWalkthrough } from "./Showcases";
import { Abilities } from "./Abilities";
import { TerminalShow } from "./Terminal";
import { EvidenceText } from "./updates/EvidenceText";
import { News } from "./updates/Updates";
import "./site.css";
import "./home.css";

function Hero() {
  return (
    <section className="h-hero" data-field aria-labelledby="hero-title">
      <EchoField />
      <div className="shell h-hero-copy">
        <h1 id="hero-title"><span>Ask Echo.</span> <span>See the work.</span></h1>
        <p>EchoSpeak is an open-source AI agent for your own computer. It can edit code, run tests, research the web and remember your projects, with a local model or a cloud one you pick.</p>
        <PlatformActions />
      </div>
    </section>
  );
}

/** What Echo can do, in the words of the user guide (docs/GUIDE.md). */
const CONTROLS = [
  { scene: "sandbox", title: "Commands stay in the sandbox.", text: "On Linux, Echo’s commands can change your project and package caches, and none of your other files. Common credential folders, keyrings, and Chrome, Chromium, Brave and Firefox profiles are hidden; other files can still be read. The internet is off, and a command only leaves the sandbox if you allow it. Without bubblewrap or Docker there is no sandbox, and each command asks first." },
  { scene: "deny", title: "A no stays a no.", text: "By default, risky actions wait for your answer. After you decline, Echo says so and moves on." },
  { scene: "checklist", title: "Follow the plan.", text: "On longer work, Echo can keep a checklist that ticks off as it goes." },
] as const;

function LocalWork() {
  return (
    <section className="shell h-local" aria-labelledby="local-title">
      <div className="h-local-copy">
        <h2 id="local-title">On your computer. On your terms.</h2>
        <p>Chats, project notes and memory are stored on your computer. With a local model, your conversation stays there too. A cloud model gets what each request needs, and web searches and connected apps go online. <Link to="/docs/privacy">Read about privacy</Link></p>
      </div>
      <div className="h-controls">
        {CONTROLS.map(({ scene, title, text }) => (
          <article key={scene}><Scene name={scene} /><h3>{title}</h3><p>{text}</p></article>
        ))}
      </div>
    </section>
  );
}

// Every number in the research teaser opens the committed report that holds it (docs/publishing.md). The link
// format, a repository path and the quoted words of the file, is described in updates/updates.ts.
const HARNESS_REPORT = "docs/research/harness-evaluation.md";
const SUCCESS_ROW = "Execution success (judge's own outcome checks) | 48% | 83%";
const BONSAI_REPORT = "docs/research/bonsai-vs-qwen-2026-11.md";

const harnessExperiment = {
  slug: "same-model-better-harness",
  title: "Same model. More tasks finished.",
  bars: [
    { label: "Before", value: 48, text: `[48%](${HARNESS_REPORT} "${SUCCESS_ROW}")` },
    { label: "After", value: 83, text: `[83%](${HARNESS_REPORT} "${SUCCESS_ROW}")` },
  ],
  text: `With the same [9B model](${HARNESS_REPORT} "qwen3.5:9b (Q4_K_M, fits in VRAM): all live runs"), changes to the agent software raised execution success across [14 tasks](${HARNESS_REPORT} "Same model, same 14 cases × 3 runs, same judge").`,
};
const bonsaiExperiment = {
  slug: "bonsai-27b-on-8gb",
  title: "A 27B model on an 8 GB card.",
  text: `With compressed weights and a [4-bit cache](${BONSAI_REPORT} "fits 32K only with a 4-bit KV cache"), Bonsai held [32K tokens](${BONSAI_REPORT} "fits 32K only with a 4-bit KV cache") of context on our test machine.`,
};

const modelsExperiment = {
  slug: "one-harness-five-models",
  title: "One set of fixes, five models.",
  text: "We fixed what five local models got wrong in the same software. Two scored a little higher and finished more tasks, one finished more but still very few, and two did not improve.",
};
const claimExperiment = {
  slug: "evidence-based-execution",
  title: "“Done” is a claim, not a result.",
  text: "The agent, the scorer that checks it and the guard that enforces it were each wrong at least once. An independent look found every error.",
};
const small = [bonsaiExperiment, modelsExperiment, claimExperiment];

/** The teaser's words, for the evidence check. A title links to its research article, which must hold its numbers. */
export const RESEARCH_TEASER_TEXT: string[] = [
  ...harnessExperiment.bars.map((bar) => bar.text), harnessExperiment.text, ...small.map((e) => e.text),
  ...[harnessExperiment, ...small].map((e) => `[${e.title}](#/research/${e.slug})`),
];

function ResearchTeaser() {
  const plot = useRef<HTMLDivElement>(null);
  usePlay(plot);
  return (
    <section className="shell h-research" aria-labelledby="research-title">
      <div className="h-research-copy">
        <h2 id="research-title">How much can run <em>locally?</em></h2>
        <p>We put local models to work on one ordinary graphics card and measure what changes when the software around them does.</p>
        <Link className="text-link" to="/research">All research<Icon name="arrow" size={16} /></Link>
      </div>
      <article className="h-experiment h-experiment-lead">
        <div className="h-run-plot" ref={plot}>
          <div className="h-run-copy">
            <h3><Link to={`/research/${harnessExperiment.slug}`}>{harnessExperiment.title}</Link></h3>
            <p><EvidenceText>{harnessExperiment.text}</EvidenceText></p>
            <div className="h-run-rows" role="group" aria-label="Task execution success before and after the changes">
              {harnessExperiment.bars.map(({ label, value, text }) => (
                <div key={label} className="h-run-row">
                  <span>{label}</span>
                  <strong><EvidenceText>{text}</EvidenceText></strong>
                  <i aria-hidden="true"><i style={{ width: value + "%" }} /></i>
                </div>
              ))}
            </div>
          </div>
          <Scene name="hundred" />
        </div>
      </article>
      {small.map(({ slug, title, text }) => (
        <article key={slug} className="h-experiment">
          <Scene name={slug} />
          <h3><MorphLink to={`/research/${slug}`}>{title}</MorphLink></h3>
          <p><EvidenceText>{text}</EvidenceText></p>
        </article>
      ))}
    </section>
  );
}

function DownloadSection() {
  return (
    <section className="h-download" aria-labelledby="download-title">
      <div className="shell h-download-panel">
        <h2 id="download-title">Give Echo a&nbsp;project.</h2>
        <p>Set up EchoSpeak, choose a model and open a folder. Then tell Echo what you want done.</p>
        <PlatformActions />
        <EchoPeek />
      </div>
    </section>
  );
}

export function Home() {
  return (
    <div className="site site-home">
      <SiteHeader />
      <main id="main-content" tabIndex={-1}>
        <Hero />
        <Abilities />
        <News />
        <AgentWalkthrough />
        <TerminalShow />
        <LocalWork />
        <ResearchTeaser />
        <DownloadSection />
      </main>
      <SiteFooter />
    </div>
  );
}
