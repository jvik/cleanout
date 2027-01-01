import { type CSSProperties, type Ref, useRef } from "react";
import { useDrag } from "./useDrag.ts";

interface Props {
  ref: Ref<HTMLDivElement>;
  controls: string;
  total: number; // How wide what it scrolls is
  width: number; // How much of it is in sight, which is also the length of the scrollbar
  getLeft: () => number;
  onScroll: (left: number) => void;
}

/** Shows how far it is. Called for every step while scrolling, so it goes around React. */
export function setScrollbar(element: HTMLElement | null, left: number): void {
  element?.style.setProperty("--left", String(left));
  element?.setAttribute("aria-valuenow", String(Math.round(left)));
}

/**
 * The browser's own scrollbar would be below the last row, which can be thousands of rows away. This one is always in
 * sight, and works with the arrow keys.
 */
export function Scrollbar({ ref, controls, total, width, getLeft, onScroll }: Props) {
  const start = useRef(0);
  const drag = useDrag({
    distance: 1,
    onStart: () => {
      start.current = getLeft();
    },
    onMove: (to, from) => onScroll(start.current + ((to.x - from.x) * total) / width),
    onDrop: () => {},
    onEnd: () => {},
  });

  return (
    <div
      ref={ref}
      role="scrollbar"
      tabIndex={0}
      className="list-scrollbar"
      aria-label="Scroll the table sideways"
      aria-orientation="horizontal"
      aria-controls={controls}
      aria-valuemin={0}
      aria-valuemax={total - width}
      style={{ "--scale": width / total } as CSSProperties}
      // The focus stays in the table, where the keys move between the rows.
      onMouseDown={(event) => event.preventDefault()}
      {...drag.handlers}
      onClick={(event) => {
        if (drag.isDrag(event)) return;
        const box = event.currentTarget.getBoundingClientRect();
        const at = ((event.clientX - box.left) * total) / width;
        // Beside the handle, it goes one page.
        if (at < getLeft()) onScroll(getLeft() - width / 2);
        else if (at > getLeft() + width) onScroll(getLeft() + width / 2);
      }}
      onKeyDown={(event) => {
        const to = { ArrowLeft: getLeft() - 40, ArrowRight: getLeft() + 40, Home: 0, End: total }[event.key];
        if (to === undefined) return;
        event.preventDefault();
        onScroll(to);
      }}
    >
      <div />
    </div>
  );
}
