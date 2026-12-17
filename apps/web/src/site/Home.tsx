import React, { useLayoutEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { Face, PlatformActions, Icon, SiteFooter, SiteHeader } from "./Chrome";
import { AgentWalkthrough } from "./Showcases";
import "./site.css";
import "./home.css";
import { useLatestRelease } from "./release";
import { EvidenceText } from "./updates/EvidenceText";
import { LatestUpdate, UpdateStreams } from "./updates/Updates";

function Hero() {
  return (
    <section className="h-hero shell" aria-labelledby="hero-title">
      <h1 id="hero-title"><span>Ask Echo.</span> <span>See the work.</span></h1>
      <p>Bring a question or attach a folder. EchoSpeak gives the model you choose a workspace on your computer, with tools and permissions you control.</p>
      <PlatformActions />
    </section>
  );
}

function OpeningIntro({ onEnd }: { onEnd: () => void }) {
  const opening = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => opening.current?.focus({ preventScroll: true }), []);

  return (
    <div ref={opening} className="h-opening" role="dialog" aria-modal="true" aria-labelledby="opening-title" tabIndex={-1}
      onKeyDown={(event) => { if (event.key === "Escape") onEnd(); }}
      onAnimationEnd={(event) => { if (event.target === event.currentTarget) onEnd(); }}>
      <div className="h-intro">
        <span className="h-intro-travel" aria-hidden="true"><Face className="h-intro-face" /></span>
        <p id="opening-title" className="h-opening-title">Hi, I’m <span>Echo.</span></p>
      </div>
      <button className="site-skip h-opening-skip" type="button" onClick={onEnd}>Skip intro</button>
    </div>
  );
}

function LocalWork() {
  return (
    <section className="shell h-local" aria-labelledby="local-title">
      <div className="h-local-copy">
        <h2 id="local-title">On your computer. At your discretion.</h2>
        <p>Chats, project context and memory are stored locally. Online tools and cloud models use the connections you configure.</p>
      </div>
      <dl className="h-local-choices">
        <div><Icon name="model" /><dt>Choose where the model runs.</dt><dd>Connect Ollama, LM Studio, a compatible local server or a supported cloud model.</dd></div>
        <div><Icon name="shield" /><dt>Choose what it can do.</dt><dd>Set the tools each agent can use and review actions that need your approval.</dd></div>
      </dl>
      <Link className="text-link" to="/docs/privacy">Read about privacy</Link>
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

const researchGuides = [
  { slug: "accessible-hardware", icon: "model", title: "The test machine", detail: `Why we chose an [8 GB GPU and 16 GB of RAM](${BONSAI_REPORT} "Machine: RTX 3060 Ti 8 GB (driver 615.78.08), Ryzen 7 5700G, 16 GB RAM").` },
  { slug: "evidence-based-execution", icon: "shield", title: "What counts as done?", detail: "How we check an agent’s claim against the work." },
  { slug: "research-methodology", icon: "branch", title: "Inside the method", detail: "Follow a task from the first prompt to the final check." },
] as const;

/** The teaser's words, for the evidence check. A title links to its research article, which must hold its numbers. */
export const RESEARCH_TEASER_TEXT: string[] = [
  ...harnessExperiment.bars.map((bar) => bar.text), harnessExperiment.text, bonsaiExperiment.text,
  ...[harnessExperiment, bonsaiExperiment].map((e) => `[${e.title}](#/research/${e.slug})`),
  ...researchGuides.map((g) => g.detail),
];

function ResearchTeaser() {
  return (
    <section className="shell h-research" aria-labelledby="research-title">
      <div className="h-research-copy">
        <div>
          <Link className="h-research-label" to="/research">EchoSpeak Research</Link>
          <h2 id="research-title">How much can<br />run <em>locally?</em></h2>
        </div>
        <p>We put local models to work on a single consumer GPU. Two experiments show what changes when you tune the software around them.</p>
      </div>
      <div className="h-research-links">
        <article className="h-experiment">
          <div className="h-run-plot" role="group" aria-label="Task execution success before and after the changes">
            {harnessExperiment.bars.map(({ label, value, text }) => (
              <div key={label} className="h-run-row">
                <span>{label}</span>
                <i aria-hidden="true"><i style={{ width: value + "%" }} /></i>
                <strong><EvidenceText>{text}</EvidenceText></strong>
              </div>
            ))}
          </div>
          <h3><Link to={`/research/${harnessExperiment.slug}`}>{harnessExperiment.title}</Link></h3>
          <p><EvidenceText>{harnessExperiment.text}</EvidenceText></p>
        </article>
        <article className="h-experiment">
          <div className="h-chip-plot" aria-hidden="true">
            <span className="h-chip"><b>27B</b></span>
            <span className="h-chip-bus" />
            <span className="h-chip-memory"><b>8 GB</b><small>GPU memory</small></span>
          </div>
          <h3><Link to={`/research/${bonsaiExperiment.slug}`}>{bonsaiExperiment.title}</Link></h3>
          <p><EvidenceText>{bonsaiExperiment.text}</EvidenceText></p>
        </article>
      </div>
      <ul className="h-research-studies" aria-label="More research articles">
        {researchGuides.map(({ slug, icon, title, detail }) => (
          <li key={slug}>
            <Icon name={icon} size={23} />
            <span><Link to={`/research/${slug}`}><strong>{title}</strong></Link><small><EvidenceText>{detail}</EvidenceText></small></span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function DownloadSection() {
  const release = useLatestRelease();
  return (
    <section className="shell h-download" aria-labelledby="download-title">
      <div className="h-folder-stage" aria-hidden="true">
        <div className="h-project-folder">
          <span className="h-folder-back" />
          <span className="h-folder-sheet" />
          <Face className="h-folder-echo" />
          <span className="h-folder-front"><Icon name="code" size={28} /></span>
        </div>
      </div>
      <div className="h-download-copy">
        <h2 id="download-title">Give Echo<br />a project.</h2>
        <p>Install EchoSpeak, choose your model and open a folder. Your first conversation starts there.</p>
        <PlatformActions />
        <a className="h-release-link" href={release.notesUrl}>{release.version ? `Public release v${release.version}` : "Public release notes"}</a>
      </div>
    </section>
  );
}

export function Home({ finishOpening }: { finishOpening?: () => void }) {
  const content = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (content.current) content.current.inert = Boolean(finishOpening);
  }, [finishOpening]);

  return (
    <div className="site site-home">
      <div ref={content} aria-hidden={finishOpening ? true : undefined}>
        <SiteHeader />
        <main id="main-content" tabIndex={-1}>
          <Hero />
          <LatestUpdate />
          <AgentWalkthrough />
          <LocalWork />
          <UpdateStreams />
          <ResearchTeaser />
          <DownloadSection />
        </main>
        <SiteFooter />
      </div>
      {finishOpening && <OpeningIntro onEnd={finishOpening} />}
    </div>
  );
}
