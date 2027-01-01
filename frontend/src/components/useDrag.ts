import { type PointerEvent, useEffect, useRef, useState } from "react";

interface Point {
  x: number;
  y: number;
}

interface Drag {
  distance: number; // Less than this is a click that slipped
  onStart?: () => void;
  onMove: (to: Point, from: Point) => void;
  onDrop: (to: Point, from: Point) => void;
  /** After a drop, and also when Escape or the browser stopped it. */
  onEnd: () => void;
}

/** For a mouse, a pen and a finger. Spread `handlers` on the element, and give it `touch-action` in the CSS. */
export function useDrag(drag: Drag) {
  const latest = useRef(drag);
  latest.current = drag;

  const [tools] = useState(() => {
    let from: Point | null = null;
    let moving = false;
    let clickIsDrag = false;

    const end = () => {
      window.removeEventListener("keydown", onKey, true);
      const wasMoving = moving;
      from = null;
      moving = false;
      if (wasMoving) latest.current.onEnd();
    };
    // Before anything else hears it, or Escape would also close what is around it.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !moving) return;
      event.preventDefault();
      event.stopPropagation();
      end();
    };
    const pointOf = (event: PointerEvent): Point => ({ x: event.clientX, y: event.clientY });

    return {
      end,
      /** The browser sends a click after a drag too. One from the keyboard has no detail. */
      isDrag: (click: { detail: number }) => clickIsDrag && click.detail > 0,
      handlers: {
        onPointerDown(event: PointerEvent<HTMLElement>) {
          if (event.button !== 0 || !event.isPrimary) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          from = pointOf(event);
          clickIsDrag = false;
          window.addEventListener("keydown", onKey, true);
        },
        onPointerMove(event: PointerEvent<HTMLElement>) {
          if (!from) return;
          const to = pointOf(event);
          if (!moving) {
            if (Math.hypot(to.x - from.x, to.y - from.y) < latest.current.distance) return;
            moving = true;
            clickIsDrag = true;
            latest.current.onStart?.();
          }
          latest.current.onMove(to, from);
        },
        onPointerUp(event: PointerEvent<HTMLElement>) {
          if (from && moving) latest.current.onDrop(pointOf(event), from);
          end();
        },
        onPointerCancel: end,
        onLostPointerCapture: end,
      },
    };
  });

  useEffect(() => tools.end, [tools]);
  return tools;
}

/** Where something that is dragged along a row of others would land, and where to mark it. No mark if it stays. */
export function landing(boxes: { start: number; end: number }[], dragged: number, position: number): { to: number; mark: number | null } {
  const others = boxes.filter((_, index) => index !== dragged);
  const to = others.filter((box) => (box.start + box.end) / 2 < position).length;
  if (to === dragged) return { to, mark: null };
  return { to, mark: others[to]?.start ?? others.at(-1)?.end ?? null };
}
