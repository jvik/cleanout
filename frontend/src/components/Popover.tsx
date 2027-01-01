import { type ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Icon } from "./Icon.tsx";

interface Props {
  button: ReactNode;
  title?: string;
  className?: string;
  align?: "start" | "end";
  children: ReactNode;
}

export function Popover({ button, title, className = "", align = "start", children }: Props) {
  const [open, setOpen] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();

  // Where the button is depends on how the filters wrap, so the panel moves in when it would be cut off.
  useLayoutEffect(() => {
    const box = panel.current?.getBoundingClientRect();
    const page = panel.current?.closest(".page")?.getBoundingClientRect();
    if (!open || !panel.current || !box || !page) return;
    panel.current.style.maxHeight = `${Math.max(240, window.innerHeight - box.top - 12)}px`;
    const over = box.right - (page.right - 16);
    if (over > 0) panel.current.style.translate = `${-over}px 0`;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  return (
    <div
      ref={wrapper}
      className={`popover ${className}`}
      onKeyDown={(event) => {
        if (open && event.key === "Escape") {
          event.preventDefault(); // Or Escape would close the side panel as well
          setOpen(false);
          trigger.current?.focus();
        }
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !wrapper.current?.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="popover-button"
        title={title}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      >
        {button}
        <Icon name="chevron" />
      </button>
      {open && (
        <div ref={panel} id={id} className={`popover-panel is-${align}`}>
          {children}
        </div>
      )}
    </div>
  );
}
