import { useEffect, type RefObject } from "react";

/**
 * Lets an element look at the pointer. Sets --gx and --gy on it, from -1 to 1, easing toward the pointer; without a
 * pointer (touch) it looks around slowly by itself. It runs only while the element is on screen, and not at all with
 * reduced motion, where both stay 0. --away goes from 0 to 1 as the element's top scrolls off the screen.
 */
export function useGaze(ref: RefObject<HTMLElement>) {
  useEffect(() => {
    const el = ref.current;
    if (!el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const touch = window.matchMedia("(hover: none)").matches;
    const now = { x: 0, y: 0 };
    const goal = { x: 0, y: 0 };
    let frame = 0;
    let visible = false;

    const step = (time: number) => {
      if (touch) {
        goal.x = Math.sin(time / 1900) * 0.55;
        goal.y = Math.sin(time / 2700) * 0.4;
      }
      now.x += (goal.x - now.x) * 0.09;
      now.y += (goal.y - now.y) * 0.09;
      el.style.setProperty("--gx", now.x.toFixed(4));
      el.style.setProperty("--gy", now.y.toFixed(4));
      const settled = !touch && Math.abs(goal.x - now.x) + Math.abs(goal.y - now.y) < 0.002;
      frame = visible && !settled ? requestAnimationFrame(step) : 0;
    };
    const wake = () => { if (visible && !frame) frame = requestAnimationFrame(step); };
    const onMove = (event: PointerEvent) => {
      if (touch || !visible) return;
      const box = el.getBoundingClientRect();
      const clamp = (n: number) => Math.max(-1, Math.min(1, n));
      goal.x = clamp((event.clientX - (box.left + box.width / 2)) / (window.innerWidth * 0.55));
      goal.y = clamp((event.clientY - (box.top + box.height / 2)) / (window.innerHeight * 0.55));
      wake();
    };
    const onScroll = () => {
      if (visible) el.style.setProperty("--away", Math.max(0, Math.min(1, -el.getBoundingClientRect().top / (el.offsetHeight || 1))).toFixed(3));
    };
    const seen = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; wake(); });
    seen.observe(el);
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      seen.disconnect();
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("scroll", onScroll);
      cancelAnimationFrame(frame);
    };
  }, [ref]);
}
