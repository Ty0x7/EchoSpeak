import React, { useEffect, useRef } from "react";
import { drawLights, drawStill, ground, plan, type Light, type Place } from "./draw";
import { setWinterHidden, useWinter } from "./season";
import "./winter.css";

type Flake = { x: number; y: number; size: number; speed: number; sway: number; near: boolean };
const FRAME = 50;   // twenty small steps a second look soft, and cost little

/**
 * Snow, hills and a lit tree behind a new chat, from 1 December to 6 January. Only decoration: it is hidden from screen
 * readers and takes no clicks. It stops while it can't be seen, and stands still with reduced motion.
 */
export function WinterScene() {
  const winter = useWinter();
  if (winter === "none") return null;
  return (
    <div className="winter" data-testid="winter">
      {winter === "on" ? <Snowfall /> : null}
      <button type="button" className="winter-switch" onClick={() => setWinterHidden(winter === "on")}
        aria-label={winter === "on" ? "Hide the winter look" : "Show the winter look"} title={winter === "on" ? "Hide the winter look" : "Show the winter look"}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
          <path d="M12 2.500v19M3.800 7.200l16.400 9.600M3.800 16.800l16.400-9.600M9.500 4.500 12 7l2.500-2.500M9.500 19.500 12 17l2.500 2.500" />{winter === "on" ? null : <path d="M4 21 20 3" strokeWidth="2.400" />}
        </svg>
        {winter === "on" ? <span>Hide</span> : null}
      </button>
    </div>
  );
}

function Snowfall() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current, pen = canvas?.getContext("2d"), home = canvas?.parentElement;
    if (!canvas || !pen || !home) return;
    const still = document.createElement("canvas"), motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let place: Place | undefined, lights: Light[] = [], flakes: Flake[] = [], unit = 2, words = { left: 0, right: 0, top: 0, bottom: 0 };
    let timer = 0, frame = 0, seen = true, last = 0;

    const fall = (flake: Flake, seconds: number) => {
      if (!place) return;
      flake.y += flake.speed * seconds; flake.x += Math.sin(flake.y / 26 + flake.sway) * 5 * seconds;
      if (flake.y > place.h - ground(flake.x, unit)) { flake.y = -4; flake.x = Math.random() * place.w; }
    };
    const paint = (now: number) => {
      if (!place) return;
      pen.clearRect(0, 0, place.w, place.h);
      const snow = (near: boolean) => {
        for (const flake of flakes) {
          if (flake.near !== near) continue;
          const behindWords = flake.x > words.left && flake.x < words.right && flake.y > words.top && flake.y < words.bottom;
          pen.globalAlpha = (near ? 0.9 : 0.5) * (behindWords ? 0.3 : 1);
          pen.fillRect(Math.round(flake.x), Math.round(flake.y), flake.size, flake.size);
        }
        pen.globalAlpha = 1;
      };
      pen.fillStyle = place.dark ? "#dce8ff" : "#8db1f6"; snow(false);
      pen.drawImage(still, 0, 0); drawLights(pen, lights, now / 1000, place.dark);
      pen.fillStyle = place.dark ? "#f2f6ff" : "#a9c6fb"; snow(true);
    };
    const step = () => {
      const now = performance.now(); flakes.forEach(flake => fall(flake, Math.min(0.12, (now - last) / 1000))); last = now;
      paint(now); timer = window.setTimeout(() => { frame = requestAnimationFrame(step); }, FRAME);
    };
    const stop = () => { window.clearTimeout(timer); cancelAnimationFrame(frame); };
    const run = () => {
      stop();
      if (!place) return;
      if (motion.matches) paint(1000);
      else if (seen && !document.hidden) { last = performance.now(); step(); }
    };
    /** Where things are, in canvas pixels. Shares of the whole, so the app's own zoom doesn't matter. */
    const measure = () => {
      const all = home.getBoundingClientRect(), w = Math.round(home.clientWidth / 2), h = Math.round(home.clientHeight / 2);
      if (!w || !h || !all.width) { place = undefined; stop(); return; }
      const find = (what: string) => {
        const r = home.parentElement?.querySelector(what)?.getBoundingClientRect();
        return r ? { left: (r.left - all.left) / all.width * w, right: (r.right - all.left) / all.width * w, top: (r.top - all.top) / all.height * h, bottom: (r.bottom - all.top) / all.height * h } : undefined;
      };
      const box = find(".composer-card") || { left: w * 0.2, right: w * 0.8, top: h * 0.4, bottom: h * 0.55 };
      const text = find(".conversation-welcome") || box, middle = (text.left + text.right) / 2;
      words = { left: middle - 125, right: middle + 125, top: text.top - 6, bottom: text.bottom + 6 };
      if (!place || place.w !== w || place.h !== h) { canvas.width = still.width = w; canvas.height = still.height = h; }
      place = { w, h, boxLeft: box.left, boxRight: box.right, boxBottom: box.bottom, dark: document.documentElement.getAttribute("data-es-theme") !== "light" };
      unit = plan(place).unit;
      const many = Math.min(80, Math.round(w * h / 3400));
      while (flakes.length < many) {
        const near = flakes.length % 3 === 0;
        flakes.push({ x: Math.random() * w, y: Math.random() * h, size: near ? 2 : flakes.length % 3, speed: near ? 13 + Math.random() * 6 : 6 + Math.random() * 5, sway: Math.random() * 6, near });
      }
      flakes = flakes.slice(0, many); flakes.forEach(flake => { if (flake.x > w) flake.x = Math.random() * w; });
      const pencil = still.getContext("2d");
      if (pencil) { pencil.clearRect(0, 0, w, h); lights = drawStill(pencil, place); }
      run();
    };
    measure();
    const size = new ResizeObserver(measure); size.observe(home);
    const card = home.parentElement?.querySelector(".composer-card"); if (card) size.observe(card);
    const sight = new IntersectionObserver(([entry]) => { seen = entry.isIntersecting; run(); }); sight.observe(canvas);
    const theme = new MutationObserver(measure); theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-es-theme"] });
    document.addEventListener("visibilitychange", run); motion.addEventListener("change", run);
    return () => { stop(); size.disconnect(); sight.disconnect(); theme.disconnect(); document.removeEventListener("visibilitychange", run); motion.removeEventListener("change", run); };
  }, []);
  return <canvas ref={ref} aria-hidden="true" />;
}

const HAT = ["....rrrr.....", "...rrrrrrr...", "..rrrrrrrRRww", "..rrrrrrr.Rww", ".rrrrrrrrr...", "wwwwwwwwwwwww", "wwwwwwwwwwwww"];
const DRIFTS = [[0, 1, 1, 2, 2, 3, 3, 3, 2, 3, 2, 2, 2, 1, 1, 1, 2, 2, 1, 1, 1, 0], [0, 1, 1, 2, 1, 1, 2, 2, 2, 1, 1, 0], [0, 1, 1, 1, 2, 2, 3, 2, 2, 3, 3, 3, 2, 2, 2, 1, 1, 1]];

/** A hat for the 8-bit Echo on the message box. */
export function SantaHat() {
  return (
    <svg className="winter-hat" viewBox={`0 0 ${HAT[0].length} ${HAT.length}`} shapeRendering="crispEdges" aria-hidden="true">
      {HAT.flatMap((row, y) => [...row].map((c, x) => c === "." ? null : <rect key={`${x}-${y}`} className={c === "R" ? "winter-shade" : c === "w" ? "winter-trim" : "winter-r"} x={x} y={y} width="1" height="1" />))}
    </svg>
  );
}
/** A little snow that settles on the upper edge of the message box. */
export function BoxSnow() {
  return (
    <span className="winter-drifts" aria-hidden="true">
      {DRIFTS.map((heights, n) => (
        <svg key={n} viewBox={`0 0 ${heights.length} 4`} style={{ width: heights.length * 4 }} shapeRendering="crispEdges">
          {heights.map((tall, x) => tall ? <React.Fragment key={x}><rect className="winter-line" x={x} y={3 - tall} width="1" height={tall + 1} /><rect className="winter-w" x={x} y={4 - tall} width="1" height={tall} /></React.Fragment> : null)}
        </svg>
      ))}
    </span>
  );
}
