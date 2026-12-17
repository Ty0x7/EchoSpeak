import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/**
 * Launch pages that are not published yet.
 *
 * A major release gets its own launch page (docs/publishing.md). Until the owner publishes it, the page lives in
 * ./drafts/ and follows the same rule as a research draft: it is not linked, has no address and is not in the built
 * site, even after its pull request merges. It is built only when the site is built with VITE_SITE_DRAFTS=1, which
 * the Website workflow never sets:
 *
 *   VITE_SITE_DRAFTS=1 npm run build:site    (or `npx vite --config vite.site.config.ts` with the same variable)
 *
 * Publishing, on the owner's yes, is moving the page out of ./drafts/ and giving it a route in SiteApp.tsx.
 * launchDrafts.test.ts checks that nothing else on the site reaches into ./drafts/.
 */
export const DRAFT_PAGES: { path: string; Page: LazyExoticComponent<ComponentType> }[] =
  import.meta.env.VITE_SITE_DRAFTS === "1"
    ? [{ path: "/releases/12.0.0", Page: lazy(() => import("./drafts/Launch12")) }]
    : [];
