import React, { useRef } from "react";
import { useGaze } from "./useGaze";
import "./echo.css";

/** Echo looking over the edge of a panel. */
export function EchoPeek() {
  const box = useRef<HTMLDivElement>(null);
  useGaze(box);
  return <div className="ef-peek" ref={box} aria-hidden="true"><span /><span /><span /><span className="face face-light"><i /><i /></span></div>;
}
