import React, { useEffect } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link, useParams } from "react-router-dom";
import { SiteFooter, SiteHeader } from "../Chrome";
import { StudyArt } from "./StudyArt";
import { Figure } from "./Figures";
import { POSTS, REPO_BLOB, STATUS_LABEL, findPost, type Post } from "./posts";
import "./research.css";

function Badge({ status }: { status: Post["status"] }) {
  return <span className={`r-badge r-badge-${status}`}>{STATUS_LABEL[status]}</span>;
}

function useTitle(title: string) {
  useEffect(() => {
    const previous = document.title;
    document.title = title;
    return () => { document.title = previous; };
  }, [title]);
}

const FINDINGS: { status: Post["status"]; title: string; text: string; slug: string }[] = [
  { status: "measured", title: "Harness changes raised task completion", slug: "same-model-better-harness",
    text: "Overall execution success rose from 48% to 83% across 14 tasks with the same 9B model." },
  { status: "measured", title: "A 27B model fits an 8 GB card", slug: "bonsai-27b-on-8gb",
    text: "With a 4-bit cache: 32K of context, 96% of the 13 agent tasks completed, screenshot questions 18 of 18." },
  { status: "measured", title: "Completion claims need evidence", slug: "evidence-based-execution",
    text: "The judge flagged 9 of 177 runs for the 9B model and 1 of 177 for the 27B. The 27B flag was disputed." },
  { status: "measured", title: "The scorer and the guards needed checking too", slug: "evidence-based-execution",
    text: "Blind reviewers found 2 false passes in 44 scored runs. All 3 new guards passed their own tests and were then beaten by a live local model." },
  { status: "measured", title: "Quality and speed can disagree", slug: "bonsai-27b-on-8gb",
    text: "The stronger model writes about 2.5× faster but reasons about four times as much, so its median task takes longer. We report both." },
  { status: "negative", title: "A listed skill went unused", slug: "same-model-better-harness",
    text: "A 9B model never opened an available written procedure in 182 requests. We kept nothing from that experiment." },
];

export function ResearchIndex() {
  useTitle("Research · EchoSpeak");
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" className="shell r-main" tabIndex={-1}>
        <section className="r-articles" aria-labelledby="articles-title">
          <h1 id="articles-title" className="r-index-label">Research articles</h1>
          <ol className="r-list">
            {POSTS.map((p) => (
              <li key={p.slug}>
                <Link to={`/research/${p.slug}`}>
                  <StudyArt slug={p.slug} />
                  <div className="r-study-copy">
                    <Badge status={p.status} />
                    <h2>{p.title}</h2>
                    <p>{p.summary}</p>
                  </div>
                </Link>
              </li>
            ))}
          </ol>
        </section>

        <section className="r-section" aria-labelledby="findings-title">
          <h2 id="findings-title">Findings so far</h2>
          <div className="r-findings">
            {FINDINGS.map((f) => (
              <details key={f.title}>
                <summary><Badge status={f.status} /><span>{f.title}</span></summary>
                <p>{f.text} <Link to={`/research/${f.slug}`}>Read the study</Link></p>
              </details>
            ))}
          </div>
        </section>

        <section className="r-section r-next" aria-labelledby="next-title">
          <h2 id="next-title">What we're investigating next</h2>
          <ul>
            <li><strong>Learning on the current local models.</strong> Whether lessons an agent keeps help on fresh tasks, with learning on against learning off on the same tasks. A first run on Qwen 3.5 9B gave no answer: the kept lessons reached the prompt in only 6 of 23 held-out tasks, short of the 80% a fair comparison needs (<a href={REPO_BLOB + "docs/feature-register.md"} target="_blank" rel="noreferrer">feature register</a>). Next: lessons that reach the tasks they match, then the comparison on two models with a control.</li>
            <li><strong>Hostile instructions in web pages and files.</strong> Run in December on isolated test fixtures: three local models, three runs each, on one workstation. The quarantined reader was set to "all" (web pages and apps), not the default "messages". Planted instructions were carried out in 17 of 189 attacks on the code then shipped, and in 0 of 189 with the reader fix plus file screening, which is off by default. That 0 was measured one commit before the merged version and not rerun on it, and with file screening on, Bonsai raised 9 false alarms on one harmless task (<a href={REPO_BLOB + "docs/releases/v11.18.4.md"} target="_blank" rel="noreferrer">release note</a>, <a href={REPO_BLOB + "docs/research/research-corrections-2026-12.md"} target="_blank" rel="noreferrer">evidence note</a>). Next: a write-up, and the cause of that false alarm.</li>
          </ul>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}

function formatDate(iso: string) {
  const d = new Date(`${iso}T12:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

export function ResearchPost() {
  const { slug } = useParams();
  const post = findPost(slug);
  useTitle(post ? `${post.title} · EchoSpeak research` : "Research · EchoSpeak");
  if (!post) {
    return (
      <div className="site"><SiteHeader /><main id="main-content" className="shell r-main" tabIndex={-1}><h1>Article unavailable</h1><Link className="text-link" to="/research">All research</Link></main><SiteFooter /></div>
    );
  }
  const index = POSTS.findIndex((p) => p.slug === post.slug);
  const next = index >= 0 ? POSTS[index + 1] : undefined;
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" className="shell r-main" tabIndex={-1}>
        <article className="r-article">
          <Link to="/research" className="r-back">All research</Link>
          <div className="r-list-meta"><Badge status={post.status} /><time dateTime={post.date}>{formatDate(post.date)}</time></div>
          <h1>{post.title}</h1>
          <p className="r-lede">{post.summary}</p>
          <StudyArt slug={post.slug} />
          <div className="r-prose">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                p({ children }) {
                  const text = React.Children.toArray(children).join("");
                  const m = /^::figure ([a-z0-9-]+)$/.exec(text.trim());
                  return m ? <Figure name={m[1]} /> : <p>{children}</p>;
                },
                a({ href, children }) {
                  const internal = href?.startsWith("#/");
                  return <a href={href} {...(internal ? {} : { target: "_blank", rel: "noreferrer" })}>{children}</a>;
                },
                table({ children }) { return <div className="r-table"><table>{children}</table></div>; },
              }}
            >
              {post.body}
            </ReactMarkdown>
          </div>
          {post.evidence.length ? (
            <aside className="r-evidence" aria-label="Evidence">
              <h2>Evidence</h2>
              <p>The technical reports behind this article, with methods, raw numbers and limitations:</p>
              <ul>{post.evidence.map((e) => <li key={e}><a href={REPO_BLOB + e} target="_blank" rel="noreferrer"><code>{e}</code></a></li>)}</ul>
            </aside>
          ) : null}
          {next ? (
            <Link to={`/research/${next.slug}`} className="r-nextpost">
              <span>Next</span><strong>{next.title}</strong>
            </Link>
          ) : null}
        </article>
      </main>
      <SiteFooter />
    </div>
  );
}
