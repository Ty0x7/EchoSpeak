import React, { useEffect, useRef, useSyncExternalStore } from "react";
import "./pixel.css";

/**
 * Pixel Echo: Echo as a small square of big pixels that bounces along the bottom of the window. It follows the pointer
 * and stops beside it, follows the scroll position on touch screens and ducks when the page is still, hops when pressed and falls asleep when nothing
 * happens. It is only decoration: hidden from screen readers, and it can be sent away from the footer (PixelToggle).
 * With reduced motion it stands still in the corner.
 */
export function PixelSprite() {
  return (
    <svg className="px-sprite" viewBox="0 0 12 12" shapeRendering="crispEdges" aria-hidden="true">
      <rect className="px-o" width="12" height="12" /><rect className="px-w" x="1" y="1" width="10" height="10" />
      <g className="px-eyes"><rect x="3" y="4" width="2" height="4" /><rect x="7" y="4" width="2" height="4" /></g>
      <g className="px-shut"><rect x="2" y="6" width="3" height="1" /><rect x="7" y="6" width="3" height="1" /></g>
      <path className="px-happy" d="M3 5h1v1H3zM2 6h1v1H2zM4 6h1v1H4zM8 5h1v1H8zM7 6h1v1H7zM9 6h1v1H9z" />
    </svg>
  );
}

const KEY = "echospeak.pixel";
const listeners = new Set<() => void>();
let away: boolean | undefined;
function isAway() {
  if (away === undefined) {
    try { away = localStorage.getItem(KEY) === "off"; } catch { away = false; }
  }
  return away;
}
function setAway(value: boolean) {
  away = value;
  try { localStorage.setItem(KEY, value ? "off" : "on"); } catch { /* the choice then lasts until the page is closed */ }
  listeners.forEach((tell) => tell());
}
const subscribe = (tell: () => void) => { listeners.add(tell); return () => { listeners.delete(tell); }; };
const useAway = () => useSyncExternalStore(subscribe, isAway, () => false);

/** The footer's switch. */
export function PixelToggle() {
  const gone = useAway();
  return (
    <button type="button" className="px-toggle" onClick={() => setAway(!gone)}>
      <PixelSprite />{gone ? "Bring pixel Echo back" : "Hide pixel Echo"}
    </button>
  );
}

const hosts = new Set<string>();
/** A section that has a pixel Echo of its own (Abilities.tsx, Terminal.tsx) calls this one over while it is on screen. */
export function setVisiting(host: string, here: boolean) {
  if (hosts.has(host) === here) return;
  if (here) hosts.add(host); else hosts.delete(host);
  listeners.forEach((tell) => tell());
}
/** The same, for a component: while `ref` is on screen, the follower steps aside. */
export function useOwnEcho(ref: React.RefObject<HTMLElement>, host: string) {
  useEffect(() => {
    if (!ref.current) return;
    const watch = new IntersectionObserver(([entry]) => setVisiting(host, entry.isIntersecting));
    watch.observe(ref.current);
    return () => { watch.disconnect(); setVisiting(host, false); };
  }, [ref, host]);
}
const useVisiting = () => useSyncExternalStore(subscribe, () => hosts.size > 0, () => false);

const WIDTH = 48; // 12 pixels of 4
const STEP = 4; // it moves in whole pixels of its own size
const TICK = 55;
const BESIDE = 78; // how far from the pointer it stops
const NAP_AFTER = 7000;

export function PixelEcho() {
  return useAway() ? null : <Walker />;
}

function Walker() {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const touch = window.matchMedia("(hover: none)").matches;
    const room = () => document.documentElement.clientWidth - WIDTH;
    let x = -WIDTH;
    let goal = touch ? room() / 2 : 32;
    let pointer: { x: number; y: number } | undefined;
    let timer = 0;
    let last = performance.now();

    const look = (dx: number, dy: number) => {
      el.style.setProperty("--lx", String(dx));
      el.style.setProperty("--ly", String(dy));
    };
    const tick = () => {
      timer = 0;
      const far = Math.max(0, Math.min(room(), goal)) - x;
      if (Math.abs(far) >= STEP) {
        // It goes faster when it is a long way behind.
        const stride = Math.abs(far) > 520 ? 5 : Math.abs(far) > 220 ? 3 : 2;
        x += Math.sign(far) * Math.min(stride * STEP, Math.floor(Math.abs(far) / STEP) * STEP);
        el.dataset.mood = "walk";
        delete el.dataset.peek;
        el.style.transform = `translateX(${x}px)`;
        look(Math.sign(far), 0);
        last = performance.now();
      } else {
        el.dataset.mood = "stand";
        // On a phone it would stand on the text, so once the page is still only its eyes look over the edge.
        if (touch && performance.now() - last > 700) el.dataset.peek = "";
        if (pointer) {
          const dx = pointer.x - (x + WIDTH / 2);
          look(Math.abs(dx) < 24 ? 0 : Math.sign(dx), window.innerHeight - pointer.y > 120 ? -1 : 0);
        } else look(0, 0);
        if (performance.now() - last > NAP_AFTER) { el.dataset.mood = "sleep"; return; }
      }
      timer = window.setTimeout(tick, el.dataset.mood === "walk" ? TICK : 160);
    };
    const wake = () => { last = performance.now(); if (!timer) timer = window.setTimeout(tick, TICK); };

    const onMove = (event: PointerEvent) => {
      if (touch || event.pointerType === "touch") return;
      pointer = { x: event.clientX, y: event.clientY };
      const middle = x + WIDTH / 2;
      // Near the bottom edge it waits where it is, so it can be reached and never runs under the pointer.
      if (window.innerHeight - event.clientY > 90 && Math.abs(event.clientX - middle) > BESIDE + 24) {
        const side = event.clientX > middle ? -1 : 1;
        const beside = event.clientX + side * BESIDE - WIDTH / 2;
        goal = beside < 0 || beside > room() ? event.clientX - side * BESIDE - WIDTH / 2 : beside;
      }
      wake();
    };
    const onScroll = () => {
      if (touch) {
        const length = document.documentElement.scrollHeight - window.innerHeight;
        // On the right half, where a phone's lines of text usually end.
        goal = room() * (0.5 + 0.46 * Math.max(0, Math.min(1, length > 0 ? window.scrollY / length : 0)));
      }
      wake();
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", wake);
    wake();
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", wake);
    };
  }, []);

  const hop = () => {
    const el = ref.current;
    if (!el || el.dataset.hop !== undefined || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    if (el.dataset.mood === "sleep") el.dataset.mood = "stand";
    el.dataset.hop = "";
    window.setTimeout(() => { delete el.dataset.hop; }, 900);
  };

  return (
    <div ref={ref} className="px px-echo" data-gone={useVisiting() ? "" : undefined} data-mood="stand" aria-hidden="true" onClick={hop}>
      <i className="px-ring" /><i className="px-ring" />
      <i className="px-shadow" /><span className="px-jump"><PixelSprite /></span>
      <span className="px-zzz"><b>z</b><b>z</b></span>
    </div>
  );
}
