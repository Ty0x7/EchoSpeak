import React from "react";
import { Link, useParams } from "react-router-dom";
import { Article, useTitle } from "../Article";
import { Icon, SiteFooter, SiteHeader } from "../Chrome";
import { Scene } from "../scenes/Scenes";
import { EvidenceText } from "../updates/EvidenceText";
import { formatUpdateDate } from "../updates/updates";
import { POSTS, REPO_BLOB, STATUS_LABEL, findPost, type Post } from "./posts";
import "./research.css";

function Badge({ status }: { status: Post["status"] }) {
  return <span className={`r-badge r-badge-${status}`}>{STATUS_LABEL[status]}</span>;
}

/**
 * Results inside an article that its title doesn't tell. Every number is linked with the words of the article that
 * hold it (updates/updates.ts describes the link format).
 */
const SKILL = "#/research/same-model-better-harness";
const SPEED = "#/research/bonsai-27b-on-8gb";
const CHECKS = "#/research/evidence-based-execution";
export const ALSO_LEARNED = [
  { title: "A stronger model can feel slower.", text: `It writes faster but thinks about [four times as much](${SPEED} "four times as much hidden reasoning per task") per task, so its typical task takes longer.` },
  { title: "Writing a skill down doesn’t mean it gets used.", text: `Across [182 requests](${SKILL} "Across 182 requests it never opened it"), a small model never opened the procedure we gave it. We kept nothing from that experiment.` },
  { title: "The scorer needs checking too.", text: `We had [44 runs](${CHECKS} "We had two reviewers label 44 runs blind") labelled blind and compared the labels with our own scorer. It had passed runs it shouldn’t have.` },
];

const FINDINGS = POSTS.filter((p) => p.status !== "method");
const METHOD = POSTS.find((p) => p.status === "method");

export function ResearchIndex() {
  useTitle("Research · EchoSpeak");
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" className="shell u-main" tabIndex={-1}>
        <header className="u-head">
          <h1>Research</h1>
          <p>What we measure when local models do real work on one ordinary computer, including what didn’t work.</p>
        </header>
        <ol className="r-list" aria-label="Findings">
          {FINDINGS.map((p) => (
            <li key={p.slug}>
              <Link to={`/research/${p.slug}`}>
                <Scene name={p.slug} />
                <div className="r-study-copy">
                  <h2>{p.title}</h2>
                  <p>{p.summary}</p>
                  <span className="r-list-meta"><Badge status={p.status} /><time dateTime={p.date}>{formatUpdateDate(p.date)}</time></span>
                </div>
              </Link>
            </li>
          ))}
        </ol>

        <section className="r-section" aria-labelledby="also-title">
          <h2 id="also-title">Also learned</h2>
          <ul className="r-also">
            {ALSO_LEARNED.map(({ title, text }) => <li key={title}><h3>{title}</h3><p><EvidenceText>{text}</EvidenceText></p></li>)}
          </ul>
        </section>

        {METHOD ? (
          <section className="r-section r-method" aria-labelledby="method-title">
            <div>
              <h2 id="method-title">How we test</h2>
              <p>{METHOD.summary}</p>
              <Link className="text-link" to={`/research/${METHOD.slug}`}>Read the method<Icon name="arrow" size={16} /></Link>
            </div>
            <Scene name={METHOD.slug} />
          </section>
        ) : null}
      </main>
      <SiteFooter />
    </div>
  );
}

export function ResearchPost() {
  const { slug } = useParams();
  const post = findPost(slug);
  useTitle(post ? `${post.title} · EchoSpeak research` : "Research · EchoSpeak");
  if (!post) {
    return (
      <div className="site"><SiteHeader /><main id="main-content" className="shell u-main" tabIndex={-1}><header className="u-head"><h1>Article unavailable</h1></header><Link className="text-link" to="/research">All research</Link></main><SiteFooter /></div>
    );
  }
  const index = POSTS.findIndex((p) => p.slug === post.slug);
  const next = index >= 0 ? POSTS[index + 1] : undefined;
  return (
    <Article
      key={post.slug}
      back={{ to: "/research", label: "All research" }}
      meta={<><Badge status={post.status} /><time dateTime={post.date}>{formatUpdateDate(post.date)}</time></>}
      title={post.title}
      deck={post.summary}
      art={post.slug}
      body={post.body}
      more={next ? [{ to: `/research/${next.slug}`, label: "Next", title: next.title }] : []}
    >
      {post.evidence.length ? (
        <aside className="r-evidence" aria-label="Evidence">
          <h2>Evidence</h2>
          <p>The technical reports behind this article, with methods, raw numbers and limitations:</p>
          <ul>{post.evidence.map((e) => <li key={e}><a href={REPO_BLOB + e} target="_blank" rel="noreferrer"><code>{e}</code></a></li>)}</ul>
        </aside>
      ) : null}
    </Article>
  );
}
