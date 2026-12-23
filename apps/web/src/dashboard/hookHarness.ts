/** Test only: runs a hook without a DOM (this package has no jsdom). Use with
 *  `vi.mock("react", async () => (await import("./hookHarness")).react)`. */
type Cell = { value?: any; deps?: unknown[]; cleanup?: (() => void) | void };
let cells: Cell[] = [];
let cursor = 0;
let render = () => {};
let queued = false;
let effects: (() => void)[] = [];

const sameDeps = (a?: unknown[], b?: unknown[]) =>
  Boolean(a && b && a.length === b.length && a.every((value, index) => Object.is(value, b[index])));
const cell = (create: () => Cell) => (cells[cursor] ??= create(), cells[cursor++]);

const useState = (initial: any) => {
  const own = cell(() => ({ value: typeof initial === "function" ? initial() : initial }));
  return [own.value, (next: any) => {
    const value = typeof next === "function" ? next(own.value) : next;
    if (Object.is(value, own.value)) return;
    own.value = value;
    if (queued) return;
    queued = true;
    queueMicrotask(() => { queued = false; render(); });
  }];
};
const useRef = (initial: any) => cell(() => ({ value: { current: initial } })).value;
const useMemo = (create: () => any, deps?: unknown[]) => {
  const own = cell(() => ({}));
  if (!sameDeps(own.deps, deps)) { own.value = create(); own.deps = deps; }
  return own.value;
};
const useCallback = (callback: any, deps?: unknown[]) => useMemo(() => callback, deps);
const useEffect = (effect: () => (() => void) | void, deps?: unknown[]) => {
  const own = cell(() => ({}));
  if (sameDeps(own.deps, deps)) return;
  effects.push(() => { own.cleanup?.(); own.deps = deps; own.cleanup = effect(); });
};

const hooks = { useState, useRef, useMemo, useCallback, useEffect, useLayoutEffect: useEffect };
export const react = { ...hooks, default: hooks };

/** Mount a hook; `current` is what its latest render returned. */
export function mountHook<T>(hook: () => T) {
  const result = { current: undefined as T, rerender: () => render() };
  cells = [];
  render = () => {
    cursor = 0;
    effects = [];
    result.current = hook();
    const run = effects;
    effects = [];
    run.forEach((effect) => effect());
  };
  render();
  return result;
}
