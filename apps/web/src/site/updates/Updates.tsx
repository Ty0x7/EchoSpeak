import React, { useState } from "react";
import { flushSync } from "react-dom";
import { Link, useParams } from "react-router-dom";
import { Article, useTitle } from "../Article";
import { Icon, PageHead, SiteFooter, SiteHeader } from "../Chrome";
import { MorphLink } from "../Morph";
import { REPO_BLOB } from "../research/posts";
import { Scene } from "../scenes/Scenes";
import { EvidenceText } from "./EvidenceText";
import { RELEASES } from "./history";
import { KIND_LABEL, NEWS, UPDATES, evidenceHref, findUpdate, formatUpdateDate, headlines, type NewsItem } from "./updates";
import "../site.css";
import "./updates.css";

function When({ item }: { item: Pick<NewsItem, "date" | "dated"> }) {
  return <>{item.dated ? `${item.dated} ` : ""}<time dateTime={item.date}>{formatUpdateDate(item.date)}</time></>;
}

/** An item of the news. Its title's link covers the whole card; a number's own link sits above it. */
function NewsCard({ item, lead = false, heading: Heading = "h3" }: { item: NewsItem; lead?: boolean; heading?: "h2" | "h3" }) {
  return (
    <article className={lead ? "n-card n-lead" : "n-card"}>
      <Scene name={item.art} />
      <div className="n-copy">
        <p className="n-meta"><Link to={item.to} tabIndex={-1}>{item.label}</Link><When item={item} /></p>
        <Heading><MorphLink to={item.to}>{item.title}</MorphLink></Heading>
        <p className="n-summary"><EvidenceText>{item.kind === "research" ? researchLink(item) : item.summary}</EvidenceText></p>
      </div>
    </article>
  );
}

/** A research summary holds the article's own numbers, so the whole line opens the article. */
const researchLink = (item: NewsItem) => `[${item.summary}](#${item.to})`;

/** The front page's news: the newest update, with the newest of each other kind beside it. */
export function News() {
  const [first, ...rest] = headlines();
  if (!first) return null;
  return (
    <section className="shell n-news" aria-labelledby="news-title">
      <div className="n-top">
        <h2 id="news-title">What’s new</h2>
        <Link className="text-link" to="/updates">All updates<Icon name="arrow" size={16} /></Link>
      </div>
      <div className="n-grid">
        <NewsCard item={first} lead />
        {rest.map((item) => <NewsCard key={item.to} item={item} />)}
      </div>
    </section>
  );
}

const FILTERS = [["all", "Everything"], ["harness", "Harness"], ["model", "Models"], ["research", "Research"]] as const;
type Filter = (typeof FILTERS)[number][0];

export function UpdatesIndex() {
  useTitle("Updates · EchoSpeak");
  const [filter, setFilter] = useState<Filter>("all");
  const shown = NEWS.filter((n) => filter === "all" || n.kind === filter);
  const [first, ...rest] = shown;
  const choose = (next: Filter) => {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || !document.startViewTransition) { setFilter(next); return; }
    document.startViewTransition(() => flushSync(() => setFilter(next)));
  };
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" tabIndex={-1}>
        <PageHead title="Updates">New versions of EchoSpeak, the local models it supports, and what we measured along the way.</PageHead>
        <div className="shell u-main">
        <div className="u-filter" role="group" aria-label="Show">
          {FILTERS.map(([id, label]) => (
            <button key={id} type="button" aria-pressed={filter === id} onClick={() => choose(id)}>{label}</button>
          ))}
        </div>
        {first ? <NewsCard item={first} lead heading="h2" /> : null}
        <ol className="u-rows" aria-label="Earlier">
          {rest.map((item) => (
            <li key={item.to} style={{ viewTransitionName: `row-${item.to.replace(/[^a-z0-9]+/g, "-")}` }}>
              <MorphLink to={item.to}>
                <span className="u-row-when"><b>{item.label}</b> <When item={item} /></span>
                <span className="u-row-copy"><strong>{item.title}</strong><span>{item.summary.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")}</span></span>
                <Scene name={item.art} />
              </MorphLink>
            </li>
          ))}
        </ol>
        {filter === "all" || filter === "harness" ? (
          <section className="u-log" aria-labelledby="log-title">
            <div><h2 id="log-title">Release log</h2><p>Every small release, one line each. A line opens its full notes.</p></div>
            <ol>
              {RELEASES.map(({ version, date, title }) => (
                <li key={version}>
                  <a href={`${REPO_BLOB}docs/releases/v${version}.md`} target="_blank" rel="noreferrer">
                    <b>{version}</b><span>{title}</span><time dateTime={date}>{formatUpdateDate(date).replace(/ \d{4}$/, "")}</time>
                  </a>
                </li>
              ))}
            </ol>
            <a className="text-link" href={REPO_BLOB + "CHANGES.md"} target="_blank" rel="noreferrer">Earlier versions<Icon name="arrow" size={16} /></a>
          </section>
        ) : null}
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}

export function UpdatePage() {
  const { slug } = useParams();
  const update = findUpdate(slug);
  useTitle(update ? `${update.name} · EchoSpeak` : "Updates · EchoSpeak");
  if (!update) {
    return (
      <div className="site"><SiteHeader /><main id="main-content" tabIndex={-1}><PageHead title="Update not found">It may have moved.</PageHead><div className="shell u-main"><Link className="text-link" to="/updates">All updates</Link></div></main><SiteFooter /></div>
    );
  }
  const at = UPDATES.indexOf(update);
  const near = [["Newer", UPDATES[at - 1]], ["Older", UPDATES[at + 1]]] as const;
  return (
    <Article
      key={update.slug}
      back={{ to: "/updates", label: "All updates" }}
      meta={<><span>{update.kind === "model" ? KIND_LABEL.model : update.name}</span>{update.dated ? `${update.dated} ` : ""}<time dateTime={update.date}>{formatUpdateDate(update.date)}</time></>}
      title={update.headline || update.title}
      deck={<EvidenceText>{update.summary}</EvidenceText>}
      status={<EvidenceText>{update.status}</EvidenceText>}
      art={update.art}
      body={update.body}
      more={near.flatMap(([label, u]) => (u ? [{ to: `/updates/${u.slug}`, label, title: u.headline || u.title }] : []))}
    >
      <p className="a-source">
        <a className="text-link" href={evidenceHref(update.page)} target="_blank" rel="noreferrer">{update.kind === "model" ? "Read the full model page" : "Read the full release notes"}<Icon name="arrow" size={16} /></a>
      </p>
    </Article>
  );
}
