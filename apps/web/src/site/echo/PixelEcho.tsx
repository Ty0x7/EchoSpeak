import React, { useEffect, useRef, useSyncExternalStore } from "react";
import "./pixel.css";

/**
 * Pixel Echo: Echo's face as a small 8-bit character that walks along the bottom of the window. It follows the pointer
 * and stops beside it, follows the scroll position on touch screens, hops when pressed and falls asleep when nothing
 * happens. It is only decoration: hidden from screen readers, and it can be sent away from the footer (PixelToggle).
 * With reduced motion it stands still in the corner.
 */
const BODY = [
  "..oooooooooo..",
  ".owwwwwwwwwwo.",
  "owwwwwwwwwwwwo",
  "owwwwwwwwwwwwo",
  "owwwwwwwwwwwwo",
  "owwwwwwwwwwwwo",
  "owwwwwwwwwwwwo",
  "owwwwwwwwwwwso",
  "osswwwwwwwwsso",
  ".osssssssssso.",
  "..oooooooooo..",
];
/** Each row as runs of one colour, so the whole body is a few dozen rectangles. */
const RUNS = BODY.flatMap((row, y) => [...row.matchAll(/o+|w+|s+/g)].map((run) => ({ x: run.index ?? 0, y, w: run[0].length, c: run[0][0] })));

export function PixelSprite() {
  return (
    <svg className="px-sprite" viewBox="0 0 14 13" shapeRendering="crispEdges" aria-hidden="true">
      <g className="px-feet"><rect x="3" y="10" width="3" height="3" /><rect x="8" y="10" width="3" height="3" /></g>
      <g className="px-body">
        {RUNS.map(({ x, y, w, c }) => <rect key={`${x}-${y}`} className={`px-${c}`} x={x} y={y} width={w} height={1} />)}
        <g className="px-eyes"><rect x="4" y="4" width="2" height="3" /><rect x="8" y="4" width="2" height="3" /></g>
        <g className="px-shut"><rect x="3" y="6" width="3" height="1" /><rect x="8" y="6" width="3" height="1" /></g>
      </g>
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

let visiting = false;
/** The terminal section calls pixel Echo over while it is on screen. */
export function setVisiting(value: boolean) {
  if (visiting === value) return;
  visiting = value;
  listeners.forEach((tell) => tell());
}
const useVisiting = () => useSyncExternalStore(subscribe, () => visiting, () => false);

const WIDTH = 56; // 14 pixels of 4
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
    let goal = touch ? 16 : 32;
    let pointer: { x: number; y: number } | undefined;
    let step = 0;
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
        // It walks, and runs when it is a long way behind.
        const stride = Math.abs(far) > 520 ? 5 : Math.abs(far) > 220 ? 3 : 2;
        x += Math.sign(far) * Math.min(stride * STEP, Math.floor(Math.abs(far) / STEP) * STEP);
        step += 1;
        el.dataset.step = String(Math.floor(step / 2) % 2);
        el.dataset.mood = "walk";
        el.style.transform = `translateX(${x}px)`;
        look(Math.sign(far) * 2, 0);
        last = performance.now();
      } else {
        el.dataset.mood = "stand";
        delete el.dataset.step;
        if (pointer) {
          const dx = pointer.x - (x + WIDTH / 2);
          look(Math.abs(dx) < 24 ? 0 : Math.sign(dx) * (Math.abs(dx) > 60 ? 2 : 1), window.innerHeight - pointer.y > 120 ? -1 : 0);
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
        goal = 16 + (room() - 32) * Math.max(0, Math.min(1, length > 0 ? window.scrollY / length : 0));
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
      <span className="px-jump"><PixelSprite /></span>
      <span className="px-zzz"><b>z</b><b>z</b></span>
    </div>
  );
}
