import { useSyncExternalStore } from "react";

/** 1 December to 6 January, by the clock of this computer. */
export const isWinter = (day = new Date()) => day.getMonth() === 11 || (day.getMonth() === 0 && day.getDate() <= 6);

const KEY = "echospeak.winter";
const listeners = new Set<() => void>();
let hidden: boolean | undefined;
function isHidden() {
  if (hidden === undefined) {
    try { hidden = localStorage.getItem(KEY) === "off"; } catch { hidden = false; }
  }
  return hidden;
}
export function setWinterHidden(value: boolean) {
  hidden = value;
  try { localStorage.setItem(KEY, value ? "off" : "on"); } catch { /* the choice then lasts until the window is closed */ }
  listeners.forEach(tell => tell());
}
const subscribe = (tell: () => void) => { listeners.add(tell); return () => { listeners.delete(tell); }; };

/** "none" outside the season, "off" when the owner turned the winter look off. */
export function useWinter(): "on" | "off" | "none" {
  const off = useSyncExternalStore(subscribe, isHidden, () => false);
  return !isWinter() ? "none" : off ? "off" : "on";
}
