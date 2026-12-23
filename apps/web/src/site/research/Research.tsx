import React from "react";
import { Link, useParams } from "react-router-dom";
import { Article, useTitle } from "../Article";
import { BenchStairs } from "../bench/BenchStairs";
import { TEASER, benchStatus } from "../bench/echobench";
import { Icon, PageHead, SiteFooter, SiteHeader } from "../Chrome";
import { MorphLink } from "../Morph";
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
const PROOFS = "docs/research/formal-verification.md";
export const ALSO_LEARNED = [
  { scene: "slower", title: "A stronger model can feel slower.", text: `In our tests, the larger Bonsai model wrote faster than the smaller Qwen but did about [four times as much](${SPEED} "four times as much hidden reasoning per task") hidden reasoning per task, so its typical task took longer.` },
  { scene: "unread", title: "Writing a skill down doesn’t mean it gets used.", text: `Across [182 requests](${SKILL} "Across 182 requests it never opened it"), a small model never opened the procedure we gave it. We kept nothing from that experiment.` },
  { scene: "scorer", title: "The scorer needs checking too.", text: `We had [44 runs](${CHECKS} "We had two reviewers label 44 runs blind") labelled blind and compared the labels with our own scorer. It had passed runs it shouldn’t have.` },
  { scene: "sleep", title: "A model can sleep without losing its place.", text: `In a test with thinking off, saving the conversation to disk and restoring it brought Bonsai’s first word after a pause in [4.5 s instead of 16.5 s](docs/releases/v11.18.4.md "Bonsai 16.5 s → 4.5 s (thinking off, 5 pauses each)"). It needs a model server set up for it.` },
  { scene: "proof", title: "Some safety rules can be proved.", text: `“After reading outside content, an outward action asks” is a machine-checked proof about one decision, and all [1,344 cases](${PROOFS} "Compares all 1,344 Lean decisions with production") match the code. Some routes are outside it, and the report lists them.` },
  { scene: "less-thinking", title: "Less thinking, the same passes.", text: `On its Low setting, one local model used half the tokens and passed [19/21](docs/local-models/qwen4.md "half the tokens, 19/21 passes as with High") lab runs, the same as on High. The judge’s average score was slightly lower.` },
];

const FINDINGS = POSTS.filter((p) => p.status !== "method");
const METHOD = POSTS.find((p) => p.status === "method");

export function ResearchIndex() {
  useTitle("Research · EchoSpeak");
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" tabIndex={-1}>
        <PageHead title="Research">What we measure when local models do real work on one ordinary computer, including what didn’t work.</PageHead>
        <div className="shell u-main">
        <ol className="r-list" aria-label="Findings">
          {FINDINGS.map((p) => (
            <li key={p.slug}>
              <MorphLink to={`/research/${p.slug}`}>
                <Scene name={p.slug} />
                <div className="r-study-copy">
                  <h2>{p.title}</h2>
                  <p>{p.summary}</p>
                  <span className="r-list-meta"><Badge status={p.status} /><time dateTime={p.date}>{formatUpdateDate(p.date)}</time></span>
                </div>
              </MorphLink>
            </li>
          ))}
        </ol>

        {/* The benchmark is a project, not a finding (docs/publishing.md), so it stands apart from the list. */}
        <section className="r-section b-teaser" aria-labelledby="bench-title">
          <div>
            <h2 id="bench-title">{TEASER.title}</h2>
            <p>{TEASER.text} <strong>{benchStatus()}</strong></p>
            <Link className="text-link" to="/echobench">{TEASER.link}<Icon name="arrow" size={16} /></Link>
          </div>
          <BenchStairs />
        </section>

        <section className="r-section" aria-labelledby="also-title">
          <h2 id="also-title">Also learned</h2>
          <ul className="r-also">
            {ALSO_LEARNED.map(({ scene, title, text }) => <li key={title}><Scene name={scene} /><h3>{title}</h3><p><EvidenceText>{text}</EvidenceText></p></li>)}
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
        </div>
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
      <div className="site"><SiteHeader /><main id="main-content" tabIndex={-1}><PageHead title="Article unavailable">It may have moved.</PageHead><div className="shell u-main"><Link className="text-link" to="/research">All research</Link></div></main><SiteFooter /></div>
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
