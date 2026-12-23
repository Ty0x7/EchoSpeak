import React, { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link, useLocation } from "react-router-dom";
import { SiteFooter, SiteHeader } from "./Chrome";
import { Figure } from "./research/Figures";
import { Scene } from "./scenes/Scenes";
import { evidenceHref } from "./updates/updates";
import "./site.css";
import "./article.css";

export function useTitle(title: string) {
  useEffect(() => {
    const previous = document.title;
    document.title = title;
    return () => { document.title = previous; };
  }, [title]);
}

const anchor = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "");
const words = (node: React.ReactNode): string => React.Children.toArray(node).map((n) =>
  typeof n === "string" || typeof n === "number" ? String(n) : React.isValidElement<{ children?: React.ReactNode }>(n) ? words(n.props.children) : "").join("");

/** The `## ` headings of a page's Markdown, without marks. */
const sections = (body: string) => [...body.matchAll(/^## (.+)$/gm)].map(([, text]) => text.replace(/[*`]/g, "").trim());

/** Which section is being read: the last heading that has passed under the header. */
function useReading(ids: string[]) {
  const [current, setCurrent] = useState(0);
  const key = ids.join(" ");
  useEffect(() => {
    let frame = 0;
    const measure = () => {
      frame = 0;
      const line = 160;
      const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      const passed = key.split(" ").filter((id) => (document.getElementById(id)?.getBoundingClientRect().top ?? Infinity) < line).length;
      setCurrent(atEnd ? key.split(" ").length - 1 : Math.max(0, passed - 1));
    };
    const onScroll = () => { frame ||= requestAnimationFrame(measure); };
    measure();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => { window.removeEventListener("scroll", onScroll); cancelAnimationFrame(frame); };
  }, [key]);
  return current;
}

function Contents({ titles }: { titles: string[] }) {
  const { pathname } = useLocation();
  const current = useReading(titles.map(anchor));
  return (
    <nav className="a-contents" aria-label="On this page" style={{ ["--at" as string]: current, ["--of" as string]: titles.length }}>
      <ol>
        {titles.map((title, i) => (
          <li key={title}><Link to={{ pathname, hash: `#${anchor(title)}` }} aria-current={i === current ? "location" : undefined}>{title}</Link></li>
        ))}
      </ol>
    </nav>
  );
}

function Body({ children }: { children: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        h2({ children: text }) { return <h2 id={anchor(words(text))} tabIndex={-1}>{text}</h2>; },
        p({ children: text }) {
          const block = /^::(figure|scene) ([a-z0-9-]+)$/.exec(words(text).trim());
          if (!block) return <p>{text}</p>;
          return block[1] === "figure" ? <Figure name={block[2]} /> : <Scene name={block[2]} className="a-scene" />;
        },
        a({ href = "", title, children: label }) {
          const to = evidenceHref(href);
          return <a href={to} title={title ? `In the file: ${title}` : undefined} {...(to.startsWith("#/") ? {} : { target: "_blank", rel: "noreferrer" })}>{label}</a>;
        },
        table({ children: rows }) { return <div className="r-table"><table>{rows}</table></div>; },
      }}
    >
      {children}
    </ReactMarkdown>
  );
}

export interface ArticleLink { to: string; label: string; title: string }

/** One announcement or research article: what it is and when, the claim, where it stands, a picture, then the text. */
export function Article({ back, meta, title, deck, status, art, body, children, more = [] }: {
  back: { to: string; label: string };
  meta: React.ReactNode;
  title: string;
  deck: React.ReactNode;
  status?: React.ReactNode;
  art: string;
  body: string;
  /** After the text: sources. */
  children?: React.ReactNode;
  more?: ArticleLink[];
}) {
  const titles = sections(body);
  return (
    <div className="site">
      <SiteHeader />
      <main id="main-content" className="a-main" tabIndex={-1}>
        <article>
          <header className="a-head shell">
            <Link to={back.to} className="a-back">{back.label}</Link>
            <p className="a-meta">{meta}</p>
            <h1>{title}</h1>
            <p className="a-deck">{deck}</p>
            {status ? <p className="u-status">{status}</p> : null}
          </header>
          <div className="shell a-hero"><Scene name={art} /></div>
          <div className="shell a-columns">
            {titles.length > 2 ? <Contents titles={titles} /> : <span />}
            <div className="a-body">
              <div className="r-prose"><Body>{body}</Body></div>
              {children}
              {more.length ? (
                <nav className="a-more" aria-label="More to read">
                  {more.map(({ to, label, title: name }) => <Link key={to} to={to}><span>{label}</span><strong>{name}</strong></Link>)}
                </nav>
              ) : null}
            </div>
          </div>
        </article>
      </main>
      <SiteFooter />
    </div>
  );
}
