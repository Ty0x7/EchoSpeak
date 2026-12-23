import React, { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, NavLink, useLocation } from "react-router-dom";
import { useTheme } from "../theme/theme";
import { EchoPeek } from "./echo/EchoPeek";
import { PixelToggle } from "./echo/PixelEcho";
import { GITHUB_URL } from "./release";

export type IconName = "chat" | "team" | "research" | "code" | "memory" | "voice" | "model" | "shield" | "windows" | "github" | "arrow" | "spark" | "house" | "book" | "check" | "chart" | "sun" | "moon" | "image" | "file" | "terminal" | "down" | "learn" | "clock" | "branch" | "x";

export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  const c = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.65, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
  switch (name) {
    case "chat": return <svg {...c}><path d="M5 18.5 3.5 21l.7-4A8.5 8.5 0 1 1 12 20.5H8" /><path d="M8 10h8M8 14h5" /></svg>;
    case "team": return <svg {...c}><circle cx="8" cy="8" r="3" /><circle cx="16.5" cy="9.5" r="2.5" /><path d="M2.5 19a5.5 5.5 0 0 1 11 0M13.5 18.5a4.5 4.5 0 0 1 8-2.8" /></svg>;
    case "research": return <svg {...c}><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></svg>;
    case "code": return <svg {...c}><path d="m8 8-4 4 4 4M16 8l4 4-4 4M14 5l-4 14" /></svg>;
    case "memory": return <svg {...c}><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" /><circle cx="12" cy="12" r="3" /></svg>;
    case "voice": return <svg {...c}><rect x="8" y="3" width="8" height="12" rx="4" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" /></svg>;
    case "model": return <svg {...c}><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M9 9h6v6H9zM9 1.5V4M15 1.5V4M9 20v2.5M15 20v2.5M1.5 9H4M1.5 15H4M20 9h2.5M20 15h2.5" /></svg>;
    case "shield": return <svg {...c}><path d="M12 3 4.5 6v5.5c0 4.4 3 7.7 7.5 9.5 4.5-1.8 7.5-5.1 7.5-9.5V6L12 3Z" /><path d="m9 12 2 2 4-4" /></svg>;
    case "windows": return <svg {...c}><path d="M3 5.5 10.5 4v7H3v-5.5ZM13 3.5 21 2v9h-8V3.5ZM3 13h7.5v7L3 18.5V13ZM13 13h8v9l-8-1.5V13Z" /></svg>;
    case "github": return <svg {...c}><path d="M9 19c-4.3 1.4-4.3-2.5-6-3m12 5v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.6 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1.1-.3-3.5 1.3a12.3 12.3 0 0 0-6.2 0C6.5 2.8 5.4 3.1 5.4 3.1a4.2 4.2 0 0 0-.1 3.2A4.6 4.6 0 0 0 4 9.5c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21" /></svg>;
    case "spark": return <svg {...c}><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z" /></svg>;
    case "house": return <svg {...c}><path d="M3.5 11 12 4l8.5 7" /><path d="M5.5 9.5V20h13V9.5" /></svg>;
    case "book": return <svg {...c}><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5zM4 20.5A2.5 2.5 0 0 0 6.5 21H20" /></svg>;
    case "check": return <svg {...c}><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>;
    case "chart": return <svg {...c}><path d="M4 19h16M7 16V9M12 16V5M17 16v-4" /></svg>;
    case "sun": return <svg {...c}><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4" /></svg>;
    case "moon": return <svg {...c}><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z" /></svg>;
    case "image": return <svg {...c}><rect x="3" y="3" width="18" height="18" rx="3" /><circle cx="9" cy="9" r="1.6" /><path d="m4 18 5.5-5.5 4 4 2.5-2.5L21 19" /></svg>;
    case "file": return <svg {...c}><path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" /><path d="M14 3v5h5M9 13h6M9 17h4" /></svg>;
    case "terminal": return <svg {...c}><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="m7 9 3 3-3 3M12 15h5" /></svg>;
    case "x": return <svg {...c}><path d="m6.5 6.5 11 11M17.5 6.5l-11 11" /></svg>;
    case "down": return <svg {...c}><path d="M12 5v14M6 13l6 6 6-6" /></svg>;
    case "learn": return <svg {...c}><path d="M3 9l9-5 9 5-9 5z" /><path d="M7 11.2V16c0 1.5 2.2 3 5 3s5-1.5 5-3v-4.8M21 9v6" /></svg>;
    case "clock": return <svg {...c}><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>;
    case "branch": return <svg {...c}><circle cx="6" cy="5" r="2" /><circle cx="6" cy="19" r="2" /><circle cx="18" cy="8" r="2" /><path d="M6 7v10M18 10c0 4-6 3-11 7" /></svg>;
    default: return <svg {...c}><path d="M5 12h14M13 6l6 6-6 6" /></svg>;
  }
}

/** Echo's face drawn in CSS: white with dark eyes; teammates dark with white eyes. */
export function Face({ tone = "light", size, className = "" }: { tone?: "light" | "dark"; size?: number; className?: string }) {
  return (
    <span className={`face face-${tone} ${className}`} style={size === undefined ? undefined : { ["--s" as string]: `${size}px` }} aria-hidden="true">
      <i />
      <i />
    </span>
  );
}

/**
 * How to get EchoSpeak. Linux only until 12.0.0 (docs/release-gates-12.0.0.md): the one action is the Linux setup, and
 * Windows is shown as coming later, with nothing to download.
 */
export function PlatformActions({ linuxUrl = "/docs/getting-started" }: { linuxUrl?: string }) {
  const linuxLabel = <><Icon name="terminal" size={18} /><span className="btn-text"><strong>Set up on Linux</strong></span></>;
  return (
    <div className="platform-actions">
      {linuxUrl.startsWith("/") ? <Link className="btn btn-primary" to={linuxUrl}>{linuxLabel}</Link>
        : <a className="btn btn-primary" href={linuxUrl}>{linuxLabel}</a>}
      <WindowsLater />
    </div>
  );
}

export function WindowsLater() {
  return <span className="platform-soon"><Icon name="windows" size={16} /> Windows: coming later</span>;
}

/** Light or dark, shared with the app (same setting, same colours). */
export function ThemeToggle() {
  const { theme, setChoice } = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  // The new theme opens out of the button in Echo's shape.
  const change = (event: React.MouseEvent<HTMLButtonElement>) => {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || !document.startViewTransition) { setChoice(next); return; }
    const { left, top, width, height } = event.currentTarget.getBoundingClientRect();
    const x = left + width / 2, y = top + height / 2;
    const reach = Math.max(x, y, window.innerWidth - x, window.innerHeight - y) * 1.25;
    const square = (half: number) => `inset(${y - half}px ${window.innerWidth - x - half}px ${window.innerHeight - y - half}px ${x - half}px round ${half * 0.54}px)`;
    const root = document.documentElement;
    root.dataset.themeChange = "";
    const change = document.startViewTransition(() => flushSync(() => setChoice(next)));
    void change.ready.then(() => root.animate({ clipPath: [square(0), square(reach)] },
      { duration: 620, easing: "cubic-bezier(.4, 0, .2, 1)", pseudoElement: "::view-transition-new(root)" })).catch(() => undefined);
    void change.finished.finally(() => { delete root.dataset.themeChange; });
  };
  return (
    <button type="button" className="header-icon theme-toggle" onClick={change} aria-label={`Switch to ${next} mode`} title={`Switch to ${next} mode`}>
      <Icon name={theme === "dark" ? "sun" : "moon"} size={17} />
    </button>
  );
}

/** The blue opening of a list page, with Echo looking over its edge. */
export function PageHead({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <header className="p-head" data-field>
      <div className="shell"><h1>{title}</h1><p>{children}</p></div>
      <EchoPeek />
    </header>
  );
}

export function SiteHeader() {
  const [scrolled, setScrolled] = useState(false);
  // Over a coloured opening (an element with data-field), the header takes its colours.
  const [onField, setOnField] = useState(false);
  const [menu, setMenu] = useState(false);
  const menuToggle = useRef<HTMLButtonElement>(null);
  const { pathname, hash } = useLocation();
  useEffect(() => setMenu(false), [pathname, hash]);
  useEffect(() => {
    const onScroll = () => {
      setScrolled(window.scrollY > 8);
      setOnField((document.querySelector("[data-field]")?.getBoundingClientRect().bottom ?? 0) > 60);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [pathname]);
  return (
    <header className="site-header" data-scrolled={scrolled} data-on-field={onField} onKeyDown={(event) => {
      if (menu && event.key === "Escape") {
        setMenu(false);
        menuToggle.current?.focus();
      }
    }}>
      <Link className="site-skip" to={{ pathname, hash: "#main-content" }}>Skip to content</Link>
      <Link className="wordmark" to="/" aria-label="EchoSpeak home">
        <Face size={26} />
        <span>EchoSpeak</span>
      </Link>
      <nav aria-label="Main">
        <Link to={{ pathname: "/", hash: "#watch" }} aria-current={pathname === "/" && hash === "#watch" ? "location" : undefined}>See it work</Link>
        <NavLink to="/updates">Updates</NavLink>
        <NavLink to="/research">Research</NavLink>
        <NavLink to="/docs">Docs</NavLink>
      </nav>
      <div className="header-right">
        <button ref={menuToggle} type="button" className="header-icon menu-toggle" aria-expanded={menu} aria-controls={menu ? "site-menu" : undefined} aria-label={menu ? "Close menu" : "Open menu"} onClick={() => setMenu((m) => !m)}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">{menu ? <path d="M6 6l12 12M18 6 6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}</svg>
        </button>
        <ThemeToggle />
        <a className="header-icon header-github" href={GITHUB_URL} target="_blank" rel="noreferrer" aria-label="EchoSpeak on GitHub" title="GitHub">
          <Icon name="github" size={17} />
        </a>
        <Link className="header-download" to="/docs/getting-started" aria-label="Set up EchoSpeak on Linux">
          <Icon name="terminal" size={15} /> <span>Set up on Linux</span>
        </Link>
      </div>
      {menu ? (
        <nav id="site-menu" className="site-menu" aria-label="Menu">
          <Link to={{ pathname: "/", hash: "#watch" }} onClick={() => setMenu(false)}>See it work</Link>
          <NavLink to="/updates" onClick={() => setMenu(false)}>Updates</NavLink>
          <NavLink to="/research" onClick={() => setMenu(false)}>Research</NavLink>
          <NavLink to="/docs" onClick={() => setMenu(false)}>Docs</NavLink>
          <a href={GITHUB_URL} target="_blank" rel="noreferrer">GitHub</a>
        </nav>
      ) : null}
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="site-footer">
      <div className="site-footer-brand">
        <Link className="wordmark" to="/"><Face size={24} /><span>EchoSpeak</span></Link>
        <p>An open-source AI agent for your own computer.</p>
        <PixelToggle />
      </div>
      <nav aria-label="Footer">
        <div><b>Product</b><Link to={{ pathname: "/", hash: "#watch" }}>See it work</Link><Link to="/docs/companion">Companion</Link><Link to="/docs/getting-started">Set up on Linux</Link></div>
        <div><b>News</b><Link to="/updates">Updates</Link><Link to="/research">Research</Link><Link to="/echobench">EchoBench</Link><Link to="/research/research-methodology">How we test</Link></div>
        <div><b>Project</b><Link to="/docs">Docs</Link><Link to="/docs/privacy">Privacy</Link><a href={GITHUB_URL} target="_blank" rel="noreferrer">GitHub</a></div>
      </nav>
    </footer>
  );
}
