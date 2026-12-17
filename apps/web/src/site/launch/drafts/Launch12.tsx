import React, { useEffect } from "react";
import { Face, Icon, SiteFooter, SiteHeader, WindowsLater } from "../../Chrome";
import { EvidenceText } from "../../updates/EvidenceText";
import "../../site.css";
import "../../updates/updates.css";
import "./launch12.css";
import { CHAPTERS, DOWNLOAD, GATES, HERO, MEMORY, MODELS, MODELS_NOTE, TIERS, type LaunchChapter } from "./launch12";

/** While the draft is open: its own tab title, and a request to search engines not to list it. */
function useDraftPage(title: string) {
  useEffect(() => {
    const previous = document.title;
    document.title = title;
    const robots = document.createElement("meta");
    robots.name = "robots";
    robots.content = "noindex, nofollow";
    document.head.appendChild(robots);
    return () => {
      document.title = previous;
      robots.remove();
    };
  }, [title]);
}

function Tag({ tag }: { tag: LaunchChapter["tag"] }) {
  return <span className={`l-tag l-tag-${tag}`}>{tag === "shipped" ? "Shipped" : "Coming in 12.0.0"}</span>;
}

/** What the sandbox lets a command reach, drawn as boxes. */
function SandboxArt() {
  return (
    <div className="l-art l-sandbox" role="img" aria-label="A command runs inside the sandbox. It can write to your project folder and read the system. The network is off unless you allow it. Credential folders and your model servers are outside its reach.">
      <div className="l-sandbox-host" aria-hidden="true">
        <span className="l-art-label">Your computer</span>
        <div className="l-sandbox-box">
          <span className="l-art-label"><Icon name="shield" size={15} /> Sandbox</span>
          <ul>
            <li><b>Project folder</b><i>read and write</i></li>
            <li><b>System</b><i>read only</i></li>
            <li><b>Network</b><i>off unless allowed</i></li>
          </ul>
        </div>
        <ul className="l-sandbox-out">
          <li>Credential folders</li>
          <li>Keyrings</li>
          <li>Browser profiles</li>
          <li>Your model servers</li>
        </ul>
      </div>
    </div>
  );
}

function ModelTable() {
  return (
    <div className="l-table">
      <table>
        <thead><tr><th scope="col">Model</th><th scope="col">Tokens a second</th><th scope="col">Where it runs</th><th scope="col">Measured</th></tr></thead>
        <tbody>
          {MODELS.map((m) => (
            <tr key={m.name}>
              <th scope="row"><EvidenceText>{m.name}</EvidenceText></th>
              <td className="l-num"><EvidenceText>{m.speed}</EvidenceText></td>
              <td>{m.fit}</td>
              <td className="l-when"><EvidenceText>{m.measured}</EvidenceText></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="l-table-note"><EvidenceText>{MODELS_NOTE}</EvidenceText></p>
    </div>
  );
}

function MemoryTable() {
  return (
    <div className="l-table">
      <table>
        <thead><tr><th scope="col">Recall test</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
        <tbody>
          {MEMORY.map((m) => (
            <tr key={m.label}>
              <th scope="row">{m.label}</th>
              <td className="l-num"><EvidenceText>{m.before}</EvidenceText></td>
              <td className="l-num l-num-after"><EvidenceText>{m.after}</EvidenceText></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The score table as it will look, with no scores in it. */
function EmptyScores() {
  return (
    <div className="l-table l-table-empty">
      <table>
        <thead>
          <tr><th scope="col">Model</th>{TIERS.map((t) => <th scope="col" key={t}><EvidenceText>{t}</EvidenceText></th>)}</tr>
        </thead>
        <tbody>
          {MODELS.map((m) => (
            <tr key={m.name}>
              <th scope="row"><EvidenceText>{m.name}</EvidenceText></th>
              {TIERS.map((t) => <td key={t}><span className="l-placeholder">not run</span></td>)}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="l-table-note">Placeholder. No score is shown until the runs exist.</p>
    </div>
  );
}

const ART: Partial<Record<LaunchChapter["id"], () => React.ReactElement>> = {
  sandbox: SandboxArt,
  models: ModelTable,
  memory: MemoryTable,
  echobench: EmptyScores,
};

function Chapter({ chapter }: { chapter: LaunchChapter }) {
  const Art = ART[chapter.id];
  return (
    <section className="l-chapter" id={chapter.id} aria-labelledby={`${chapter.id}-title`} data-tag={chapter.tag}>
      <div className="l-chapter-copy">
        <Tag tag={chapter.tag} />
        <h2 id={`${chapter.id}-title`}>{chapter.title}</h2>
        <p className="l-lede"><EvidenceText>{chapter.lede}</EvidenceText></p>
        {chapter.since.length ? (
          <p className="l-since">
            <span>Shipped in</span>
            {chapter.since.map((version) => <EvidenceText key={version}>{version}</EvidenceText>)}
          </p>
        ) : null}
      </div>
      <div className="l-chapter-body">
        {Art ? <Art /> : null}
        {chapter.points.length ? (
          <dl className="l-points">
            {chapter.points.map((point) => (
              <div key={point.title}>
                <dt>{point.title}</dt>
                <dd><EvidenceText>{point.text}</EvidenceText></dd>
              </div>
            ))}
          </dl>
        ) : null}
        <p className="l-limit"><b>Limits</b><span><EvidenceText>{chapter.limit}</EvidenceText></span></p>
      </div>
    </section>
  );
}

/** DRAFT: the 12.0.0 launch page. Built only with VITE_SITE_DRAFTS=1 (see ../drafts.ts). */
export default function Launch12() {
  useDraftPage("Draft · EchoSpeak 12.0.0");
  return (
    <div className="site site-launch">
      <SiteHeader />
      <main id="main-content" className="l-main" tabIndex={-1}>
        <p className="l-draft" role="note">
          <b>Draft</b>
          <span>EchoSpeak 12.0.0 is not released. This page is not linked from the site and is left out of the published build.</span>
        </p>

        <section className="shell l-hero" aria-labelledby="launch-title">
          <div className="l-hero-copy">
            <p className="l-kicker">{HERO.kicker}</p>
            <h1 id="launch-title">EchoSpeak <span>12.0.0</span></h1>
            <p className="l-tagline">{HERO.tagline}</p>
            <p className="l-lede"><EvidenceText>{HERO.lede}</EvidenceText></p>
            <nav className="l-jump" aria-label="On this page">
              {CHAPTERS.map((c) => (
                <a key={c.id} href={`#${c.id}`} onClick={(event) => {
                  // The site uses hash routes, so a plain #anchor would change the page. Scroll instead.
                  event.preventDefault();
                  document.getElementById(c.id)?.scrollIntoView({ block: "start" });
                }}>{c.short}</a>
              ))}
            </nav>
          </div>
          <div className="l-hero-art" aria-hidden="true">
            <span className="l-hero-number">12</span>
            <Face className="l-hero-face" />
          </div>
        </section>

        <dl className="shell l-facts">
          {HERO.facts.map((fact) => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd><strong>{fact.value}</strong><span><EvidenceText>{fact.text}</EvidenceText></span></dd>
            </div>
          ))}
        </dl>

        <div className="shell l-chapters">
          {CHAPTERS.map((chapter) => <Chapter key={chapter.id} chapter={chapter} />)}
        </div>

        <section className="shell l-gates" aria-labelledby="gates-title">
          <div>
            <span className="l-tag l-tag-draft">Draft only</span>
            <h2 id="gates-title">{GATES.title}</h2>
            <p className="l-lede"><EvidenceText>{GATES.lede}</EvidenceText></p>
            <p className="l-gates-more"><EvidenceText>{GATES.more}</EvidenceText></p>
          </div>
          <ol>
            {GATES.items.map((gate) => (
              <li key={gate.title}><span>{gate.title}</span><b>{gate.status}</b></li>
            ))}
          </ol>
        </section>

        <section className="shell l-download" aria-labelledby="download-title">
          <h2 id="download-title">{DOWNLOAD.title}</h2>
          <p>{DOWNLOAD.text}</p>
          <div className="platform-actions">
            <button className="btn btn-primary" type="button" disabled>
              <Icon name="down" size={18} />
              <span className="btn-text"><strong>{DOWNLOAD.button}</strong><small>{DOWNLOAD.state}</small></span>
            </button>
            <WindowsLater />
          </div>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}
