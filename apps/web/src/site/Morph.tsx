import React from "react";
import { flushSync } from "react-dom";
import { Link, useNavigate, type LinkProps } from "react-router-dom";

/**
 * A link to an article whose picture on the card grows into the picture at the top of the article. Where that isn't
 * possible (an older browser, reduced motion, a new tab), it is an ordinary link.
 */
export function MorphLink({ to, onClick, ...rest }: LinkProps) {
  const navigate = useNavigate();
  const go = (event: React.MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const picture = event.currentTarget.closest("article, li")?.querySelector<HTMLElement>(".sc");
    if (!picture || !document.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    event.preventDefault();
    const root = document.documentElement;
    root.dataset.morph = "";
    picture.style.viewTransitionName = "picture";
    const change = document.startViewTransition(() => { flushSync(() => { void navigate(to); }); });
    void change.finished.finally(() => { delete root.dataset.morph; picture.style.viewTransitionName = ""; });
  };
  return <Link to={to} onClick={go} {...rest} />;
}
