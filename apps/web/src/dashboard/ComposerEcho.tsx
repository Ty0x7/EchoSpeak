import React, { useEffect, useRef } from "react";
import { PixelSprite } from "../site/echo/PixelEcho";
import { BoxSnow, SantaHat } from "./winter/WinterScene";
import { useWinter } from "./winter/season";
import "./newChat.css";

type Act = "rest" | "look" | "bounce" | "stroll" | "hop";
/** What Echo does next when nobody needs him: mostly small things, a hop now and then, never the same thing twice. */
export function nextAct(last: Act, dice: number): Act {
  const acts: Act[] = ["look", "bounce", "rest", "stroll", "look", "hop"];
  const act = acts[Math.min(acts.length - 1, Math.floor(dice * acts.length))];
  return act === last ? "rest" : act;
}

const NAP_AFTER = 45_000;

/**
 * The 8-bit Echo on the right end of the message box, on a new chat. He looks around, bounces, takes a few steps and
 * falls asleep when nothing happens; he reads along while you type. Only decoration: hidden from screen readers, and
 * nothing but his own square takes a click. With reduced motion he stands still.
 */
export function ComposerEcho({ text }: { text: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const winter = useWinter() === "on";
  const wake = useRef<(reading: boolean) => void>(() => undefined);

  useEffect(() => {
    const el = ref.current;
    if (!el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let timer = 0;
    let last: Act = "rest";
    let awakeAt = performance.now();
    const look = (x: number, y: number) => { el.style.setProperty("--lx", String(x)); el.style.setProperty("--ly", String(y)); };
    const steps = (away: number) => { el.style.setProperty("--walk", `${-4 * away}px`); };
    const later = (work: () => void, ms: number) => { window.clearTimeout(timer); timer = window.setTimeout(work, ms); };
    const settle = () => { el.dataset.mood = "rest"; delete el.dataset.hop; look(0, 0); };
    const idle = () => {
      settle();
      if (performance.now() - awakeAt > NAP_AFTER) { steps(0); el.dataset.mood = "sleep"; return; }
      later(act, 1400 + Math.random() * 2200);
    };
    const act = () => {
      last = nextAct(last, Math.random());
      if (last === "look") { look(Math.random() < 0.7 ? -1 : 1, Math.random() < 0.5 ? 1 : 0); later(idle, 1300); }
      else if (last === "bounce") { el.dataset.mood = "stand"; later(idle, 3680); }
      else if (last === "hop") { el.dataset.hop = ""; later(idle, 900); }
      else if (last === "stroll") {
        el.dataset.mood = "walk"; look(-1, 0); steps(9);
        later(() => {
          el.dataset.mood = "rest"; look(-1, 1);
          later(() => { el.dataset.mood = "walk"; look(1, 0); steps(0); later(idle, 1380); }, 1500);
        }, 1380);
      } else idle();
    };
    wake.current = (reading) => {
      const asleep = el.dataset.mood === "sleep";
      awakeAt = performance.now();
      if (reading) { settle(); look(-1, 1); later(idle, 1600); }
      else if (asleep) idle();
    };
    const onMove = () => wake.current(false);
    window.addEventListener("pointermove", onMove, { passive: true });
    later(act, 1200);
    return () => { window.clearTimeout(timer); window.removeEventListener("pointermove", onMove); wake.current = () => undefined; };
  }, []);

  const typed = useRef(text);
  useEffect(() => {
    if (typed.current === text) return;
    typed.current = text;
    wake.current(true);
  }, [text]);

  const hop = () => {
    const el = ref.current;
    if (!el || el.dataset.hop !== undefined || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    if (el.dataset.mood === "sleep") el.dataset.mood = "rest";
    el.dataset.hop = "";
    window.setTimeout(() => { delete el.dataset.hop; }, 900);
  };

  return <>
    {winter ? <BoxSnow /> : null}
    <span ref={ref} className="px composer-echo" data-mood="rest" aria-hidden="true" data-testid="composer-echo">
      <i className="px-ring" /><i className="px-ring" />
      <i className="px-shadow" /><span className="px-jump" onClick={hop}><PixelSprite />{winter ? <SantaHat /> : null}</span>
      <span className="px-zzz"><b>z</b><b>z</b></span>
    </span>
  </>;
}
