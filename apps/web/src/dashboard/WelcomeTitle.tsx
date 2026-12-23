import React, { useEffect, useState } from "react";

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** One key press closer to `text`: takes letters away until the rest matches, then types on. */
export function nextTyped(shown: string, text: string): string {
  return text.startsWith(shown) ? text.slice(0, shown.length + 1) : shown.slice(0, -1);
}

/**
 * The question on an empty chat, typed out. Choosing someone else to answer takes back the name and types the new one.
 * `onTyped` tells the line below when it is its turn, so there is one cursor on the screen.
 */
export function WelcomeTitle({ text, onTyped }: { text: string; onTyped?(done: boolean): void }) {
  const [shown, setShown] = useState(() => (reducedMotion() ? text : ""));
  const done = shown === text;
  useEffect(() => {
    if (done) return;
    if (reducedMotion()) { setShown(text); return; }
    const typing = text.startsWith(shown);
    const timer = window.setTimeout(() => setShown(value => nextTyped(value, text)), !shown ? 260 : typing ? 46 : 24);
    return () => window.clearTimeout(timer);
  }, [shown, text, done]);
  useEffect(() => { onTyped?.(done); }, [done]); // eslint-disable-line react-hooks/exhaustive-deps
  return <h1 className="welcome-title" aria-label={text}><span aria-hidden="true">{shown || "\u200b"}{done ? null : <i className="welcome-caret" />}</span></h1>;
}
