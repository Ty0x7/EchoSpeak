import React, { useRef, useState } from "react";
import { Face } from "../Chrome";
import { useGaze } from "./useGaze";
import "./echo.css";

const RINGS = [8, 7, 6, 5, 4, 3, 2, 1];
const LINES = ["Hi, I’m Echo.", "Attach a folder.", "I’ll show my work.", "You can say no."];

/**
 * Echo, and the echo of its shape: rounded squares stepping outward from the face. They lean toward the pointer, and
 * a press on Echo sends a wave through them.
 */
export function EchoField() {
  const field = useRef<HTMLDivElement>(null);
  const [line, setLine] = useState(0);
  useGaze(field);

  const wave = () => {
    setLine((n) => (n + 1) % LINES.length);
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    field.current?.querySelectorAll<HTMLElement>(".ef-ring").forEach((ring) => {
      const n = Number(ring.dataset.ring);
      ring.animate([{ transform: "scale(1)" }, { transform: "scale(1.09)", offset: 0.35 }, { transform: "scale(1)" }],
        { duration: 900, delay: n * 65, easing: "cubic-bezier(.2,.7,.2,1)" });
    });
    field.current?.querySelector(".ef-face .face")?.animate(
      [{ transform: "none" }, { transform: "scale(.93, .88) translateY(6%)", offset: 0.25 }, { transform: "scale(1.03, 1.05) translateY(-7%)", offset: 0.55 }, { transform: "none" }],
      { duration: 620, easing: "cubic-bezier(.3,.8,.3,1)" });
  };

  return (
    <div className="ef" ref={field}>
      {RINGS.map((n) => <span key={n} className="ef-ring" data-ring={n} style={{ ["--n" as string]: n }} aria-hidden="true" />)}
      <button type="button" className="ef-face" onClick={wave} aria-label="Say hi to Echo"><Face /></button>
      <p className="ef-line" key={line} aria-live="polite">{LINES[line]}</p>
    </div>
  );
}

/** Echo looking over the edge of a panel. */
export function EchoPeek() {
  const box = useRef<HTMLDivElement>(null);
  useGaze(box);
  return <div className="ef-peek" ref={box} aria-hidden="true"><span /><span /><span /><Face /></div>;
}
