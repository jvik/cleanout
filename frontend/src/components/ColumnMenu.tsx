import { useRef, useState } from "react";
import type { Sort, SortKey } from "../lib/sort.ts";
import { type ColumnSettings, withColumn, withMoved } from "../state/columnSettings.ts";
import type { Column } from "./columns.ts";
import { Icon } from "./Icon.tsx";
import { Popover } from "./Popover.tsx";
import { landing, useDrag } from "./useDrag.ts";

interface Props {
  columns: Column[]; // All there are in this view, in order
  automatic: SortKey[]; // What is shown when nobody has chosen and the details are closed
  cramped: boolean; // The details leave room for fewer than that
  scrolls: boolean;
  settings: ColumnSettings;
  sort: Sort;
}

export function ColumnMenu({ columns, automatic, cramped, scrolls, settings, sort }: Props) {
  const list = useRef<HTMLUListElement>(null);
  const [said, setSaid] = useState("");
  const [drag, setDrag] = useState<{ key: SortKey; to: number; marked: boolean } | null>(null);
  const { choice, order, changed } = settings;
  const listed = columns.filter(({ key }) => key !== "name");
  const keys = listed.map(({ key }) => key);
  const ticked = choice ?? automatic;

  function move(key: SortKey, to: number) {
    if (to < 0 || to >= keys.length || to === keys.indexOf(key)) return;
    settings.setOrder(withMoved(order, keys, key, to));
    setSaid(`${listed.find((column) => column.key === key)?.label} is now number ${to + 1} of ${keys.length}`);
  }

  function landsAt(key: SortKey, y: number) {
    const boxes = [...(list.current?.children ?? [])].map((item) => item.getBoundingClientRect());
    return landing(boxes.map((box) => ({ start: box.top, end: box.bottom })), keys.indexOf(key), y);
  }

  return (
    <Popover button="Columns" className="column-menu" align="end">
      <ul className="check-list" ref={list} aria-label="Columns in the table, in order">
        {listed.map(({ key, label }, index) => {
          // The line is above the one that it lands before, or below the last.
          const others = keys.filter((other) => other !== drag?.key);
          const before = drag?.marked && others[drag.to] === key;
          const last = drag?.marked && drag.to === others.length && others.at(-1) === key;
          return (
            <li key={key} className={`${drag?.key === key ? "is-moving" : ""} ${before ? "lands-before" : ""} ${last ? "lands-after" : ""}`}>
              <label>
                <input
                  type="checkbox"
                  checked={ticked.includes(key)}
                  onChange={(event) => settings.setChoice(withColumn(choice, automatic, key, event.target.checked))}
                />
                {label} {sort.key === key && <span className="quiet">Sorted by this</span>}
              </label>
              <Grip
                label={label}
                onStep={(by) => move(key, index + by)}
                onMoving={(y) => {
                  const { to, mark } = landsAt(key, y);
                  setDrag({ key, to, marked: mark !== null });
                }}
                onDrop={(y) => move(key, landsAt(key, y).to)}
                onEnd={() => setDrag(null)}
              />
            </li>
          );
        })}
      </ul>
      <p className="sr-only" role="status">
        {said}
      </p>
      {choice === null && <p className="quiet">As many as there is room for, until you change one.</p>}
      {choice === null && cramped && <p className="quiet">The details take up room now, so fewer are shown.</p>}
      {scrolls && <p className="quiet">These don’t all fit, so the table scrolls sideways.</p>}
      {changed && (
        <button
          type="button"
          className="text-button"
          title="Puts back which columns are shown, their order and their widths"
          onClick={() => {
            settings.reset();
            setSaid("The columns are reset");
            // This button goes away, and would take the focus with it.
            list.current?.querySelector("input")?.focus();
          }}
        >
          Reset columns, order and widths
        </button>
      )}
    </Popover>
  );
}

interface GripProps {
  label: string;
  onStep: (by: number) => void;
  onMoving: (y: number) => void;
  onDrop: (y: number) => void;
  onEnd: () => void;
}

function Grip({ label, onStep, onMoving, onDrop, onEnd }: GripProps) {
  const drag = useDrag({ distance: 3, onMove: (to) => onMoving(to.y), onDrop: (to) => onDrop(to.y), onEnd });
  return (
    <button
      type="button"
      className="grip"
      title="Drag, or use the arrow keys"
      aria-label={`Move ${label}. Use the arrow keys`}
      {...drag.handlers}
      onKeyDown={(event) => {
        if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
        event.preventDefault(); // Or the menu scrolls
        onStep(event.key === "ArrowUp" ? -1 : 1);
      }}
    >
      <Icon name="grip" />
    </button>
  );
}
