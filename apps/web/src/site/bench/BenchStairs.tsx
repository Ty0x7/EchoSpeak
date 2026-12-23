import React, { useRef } from "react";
import { PixelSprite, useOwnEcho } from "../echo/PixelEcho";
import { usePlay } from "../scenes/usePlay";
import { LEVELS } from "./echobench";
import "./echobench.css";

/** The four levels as stairs. Pixel Echo stands at the foot and looks up: nobody has climbed them yet. */
export function BenchStairs() {
  const box = useRef<HTMLDivElement>(null);
  usePlay(box);
  useOwnEcho(box, "echobench-stairs");
  return (
    <div className="b-stairs" ref={box} aria-hidden="true">
      <span className="px b-climber"><i className="px-shadow" /><span className="px-jump"><PixelSprite /></span></span>
      {LEVELS.items.map(({ name }, i) => <i key={name} className="b-stair" style={{ "--i": i } as React.CSSProperties}><b>{name}</b></i>)}
    </div>
  );
}
