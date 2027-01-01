import { type ReactNode, useLayoutEffect, useRef } from "react";

interface Props {
  labelledBy: string;
  className?: string;
  onClose: () => void;
  locked?: boolean; // It can't be closed now
  children: ReactNode;
}

/** The browser's own dialog traps the focus, and gives it back on close(). */
export function Modal({ labelledBy, className, onClose, locked, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    dialog.showModal();
    // Otherwise the first button gets the focus, and Enter would press it.
    dialog.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => {
      dialog.close();
      // The row that had the focus can be deleted by now.
      if (document.activeElement === document.body) {
        document.querySelector<HTMLElement>('[role="grid"] [tabindex="0"]')?.focus({ preventScroll: true });
      }
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className={className}
      aria-labelledby={labelledBy}
      onKeyDown={(event) => {
        // Chrome closes a dialog the second time that Escape is pressed, whatever onCancel says.
        if (locked && event.key === "Escape") event.preventDefault();
      }}
      onCancel={(event) => {
        event.preventDefault();
        if (!locked) onClose();
      }}
      onMouseDown={(event) => {
        if (event.target === ref.current && !locked) onClose(); // The backdrop
      }}
    >
      <div className="dialog-body">{children}</div>
    </dialog>
  );
}
