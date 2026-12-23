import { useEffect, type RefObject } from "react";

/** Marks an element while it is on screen (data-play), and from the first time it was (data-seen). CSS does the rest. */
export function usePlay(ref: RefObject<HTMLElement>, key?: string) {
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const watch = new IntersectionObserver(([entry]) => {
      el.dataset.play = String(entry.isIntersecting);
      if (entry.isIntersecting) el.dataset.seen = "true";
    }, { threshold: 0.2 });
    watch.observe(el);
    return () => watch.disconnect();
  }, [ref, key]);
}
