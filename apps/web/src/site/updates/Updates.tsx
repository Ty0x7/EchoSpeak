import React from "react";
import { Icon } from "../Chrome";
import { REPO_BLOB } from "../research/posts";
import { EvidenceText } from "./EvidenceText";
import { KIND_LABEL, evidenceHref, formatUpdateDate, latestUpdate, type Update } from "./updates";
import "./updates.css";

const PAGE_LABEL: Record<Update["kind"], string> = {
  harness: "Read the full update",
  model: "Open the model page",
  launch: "Open the release page",
};

function PageLink({ update, className = "text-link" }: { update: Update; className?: string }) {
  const to = evidenceHref(update.page);
  const label = <>{PAGE_LABEL[update.kind]}<Icon name="arrow" size={16} /></>;
  return to.startsWith("#/") ? <a className={className} href={to}>{label}</a>
    : <a className={className} href={to} target="_blank" rel="noreferrer">{label}</a>;
}

function Meta({ update, label }: { update: Update; label: string }) {
  return (
    <p className="u-meta">
      <span>{label}</span>
      <a href={evidenceHref(update.page)} target="_blank" rel="noreferrer">{update.dated ? `${update.dated} ` : ""}<time dateTime={update.date}>{formatUpdateDate(update.date)}</time></a>
    </p>
  );
}

/** The newest update of any kind, where the front page used to show the recorded demo. */
export function LatestUpdate() {
  const update = latestUpdate();
  if (!update) return null;
  return (
    <section className="shell u-latest" aria-labelledby="latest-title">
      <div className="u-latest-card">
        <div className="u-latest-side">
          <Meta update={update} label="Latest update" />
          <a className="u-latest-name" href={evidenceHref(update.page)} target="_blank" rel="noreferrer">{update.name}</a>
          <span className="u-kind">{KIND_LABEL[update.kind]}</span>
        </div>
        <div className="u-latest-main">
          <h2 id="latest-title"><a href={evidenceHref(update.page)} target="_blank" rel="noreferrer" title={update.title}>{update.headline || update.title}</a></h2>
          <p className="u-summary"><EvidenceText>{update.summary}</EvidenceText></p>
          <p className="u-status"><EvidenceText>{update.status}</EvidenceText></p>
          <div className="u-actions">
            <PageLink update={update} />
            <a className="u-all" href={REPO_BLOB + "CHANGES.md"} target="_blank" rel="noreferrer">All changes</a>
          </div>
        </div>
      </div>
    </section>
  );
}

function Stream({ update }: { update: Update }) {
  return (
    <article className="u-stream">
      <Meta update={update} label={KIND_LABEL[update.kind]} />
      <h3><a href={evidenceHref(update.page)} target="_blank" rel="noreferrer">{update.name}</a></h3>
      <div className="u-body"><EvidenceText block>{update.body}</EvidenceText></div>
      <p className="u-status"><EvidenceText>{update.status}</EvidenceText></p>
      <PageLink update={update} />
    </article>
  );
}

/** Further down the front page: the newest harness update and the newest model update, side by side. */
export function UpdateStreams() {
  const streams = [latestUpdate("harness"), latestUpdate("model")].filter((u): u is Update => Boolean(u));
  if (!streams.length) return null;
  return (
    <section className="shell u-streams" aria-labelledby="streams-title">
      <div className="u-streams-copy">
        <h2 id="streams-title">See what changed.</h2>
        <p>The newest harness release and the newest model page. Every number opens the file it came from.</p>
      </div>
      <div className="u-stream-grid">
        {streams.map((update) => <Stream key={update.kind} update={update} />)}
      </div>
    </section>
  );
}
