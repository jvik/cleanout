import { type RefObject, useEffect, useState } from "react";

// Long enough that a double click on the button that brings the list up can't also confirm it.
const SEEN_AFTER_MS = 500;
const ENOUGH_PX = 120; // The first lines, and not only the heading. `.goes` is never lower than this

/** Whether the list of this plan is in view, and whether it has been for a moment. A new plan starts again. */
export function useSeen(list: RefObject<HTMLElement | null>, planId: string | undefined): { inView: boolean; seen: boolean } {
  const [inView, setInView] = useState(false);
  const [seenId, setSeenId] = useState<string>();

  useEffect(() => {
    const element = list.current;
    if (!element || planId === undefined) return;
    const root = element.parentElement;
    // In a very low window there isn't room for that much, and the button would never work.
    const enough = Math.min(ENOUGH_PX, (root?.clientHeight ?? 0) / 3);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.at(-1)?.isIntersecting ?? false;
        setInView(visible);
        clearTimeout(timer);
        if (visible) timer = setTimeout(() => setSeenId(planId), SEEN_AFTER_MS);
      },
      { root, rootMargin: `0px 0px -${enough}px 0px` },
    );
    observer.observe(element);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [list, planId]);

  return { inView, seen: planId !== undefined && seenId === planId };
}
