import React, { Suspense, useLayoutEffect } from "react";
import { HashRouter, Route, Routes, useLocation } from "react-router-dom";
import { EchoBench } from "./bench/EchoBench";
import { Docs } from "./Docs";
import { PixelEcho } from "./echo/PixelEcho";
import { Home } from "./Home";
import { DRAFT_PAGES } from "./launch/drafts";
import { ResearchIndex, ResearchPost } from "./research/Research";
import { UpdatePage, UpdatesIndex } from "./updates/Updates";

function ScrollToRoute() {
  const { pathname, hash, key } = useLocation();
  useLayoutEffect(() => {
    const anchor = hash.slice(1) || (pathname.startsWith("/docs/") ? `doc-${pathname.slice(6)}` : "");
    const target = anchor && document.getElementById(anchor);
    if (target) {
      target.scrollIntoView({ block: "start", behavior: "instant" });
      const focus = target.hasAttribute("tabindex") ? target : target.querySelector<HTMLElement>("h2[tabindex]");
      focus?.focus({ preventScroll: true });
    } else {
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  }, [pathname, hash, key]);
  return null;
}

function SiteRoutes() {
  return (
    <>
      <ScrollToRoute />
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/docs" element={<Docs />} />
        <Route path="/docs/:section" element={<Docs />} />
        <Route path="/updates" element={<UpdatesIndex />} />
        <Route path="/updates/:slug" element={<UpdatePage />} />
        <Route path="/research" element={<ResearchIndex />} />
        <Route path="/research/:slug" element={<ResearchPost />} />
        <Route path="/echobench" element={<EchoBench />} />
        {/* Unpublished launch pages: none unless the site is built with VITE_SITE_DRAFTS=1 (launch/drafts.ts). */}
        {DRAFT_PAGES.map(({ path, Page }) => (
          <Route key={path} path={path} element={<Suspense fallback={null}><Page /></Suspense>} />
        ))}
        <Route path="*" element={<Home />} />
      </Routes>
    </>
  );
}

/** The static website. Hash routes (#/docs) so GitHub Pages never 404s on a deep link. */
export function SiteApp() {
  // useTransitions off: a page change is applied at once, so a card's picture can grow into the article (Morph.tsx).
  return <HashRouter useTransitions={false}><SiteRoutes /><PixelEcho /></HashRouter>;
}
