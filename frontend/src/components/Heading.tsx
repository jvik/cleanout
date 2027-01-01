import { useRef } from "react";
import { nextSort, type Sort, type SortKey } from "../lib/sort.ts";
import { type Column, limitWidth, widthLimits } from "./columns.ts";
import { Icon } from "./Icon.tsx";
import { useDrag } from "./useDrag.ts";

export interface ResizeHandlers {
  onResizing: (key: SortKey, width: number) => void;
  onResizeEnd: () => void;
  onWidth: (key: SortKey, width: number) => void;
  onFit: (key: SortKey) => void;
}

interface Props extends ResizeHandlers {
  column: Column;
  width: number;
  sort: Sort;
  onSort: (sort: Sort) => void;
  isMoving: boolean;
  onMoving: (key: SortKey, x: number) => void;
  onMoveDrop: (key: SortKey, x: number) => void;
  onMoveEnd: () => void;
}

/** A click sorts, and a drag moves the column. The name stays where it is. */
export function Heading({ column, width, sort, onSort, isMoving, onMoving, onMoveDrop, onMoveEnd, ...resize }: Props) {
  const sorted = sort.key === column.key;
  const canMove = column.key !== "name";
  const drag = useDrag({
    distance: 6,
    onMove: (to) => onMoving(column.key, to.x),
    onDrop: (to) => onMoveDrop(column.key, to.x),
    onEnd: onMoveEnd,
  });

  return (
    <div
      role="columnheader"
      data-column={column.key}
      className={`head-${column.key} ${column.number ? "is-number" : ""} ${canMove ? "can-move" : ""} ${isMoving ? "is-moving" : ""}`}
      aria-sort={sorted ? (sort.direction === "asc" ? "ascending" : "descending") : undefined}
    >
      <button
        type="button"
        title={column.compact ? column.label : undefined}
        onClick={(event) => {
          if (!drag.isDrag(event)) onSort(nextSort(sort, column.key));
        }}
        {...(canMove ? drag.handlers : undefined)}
      >
        <span className={column.compact ? "sr-only" : "head-label"}>{column.label}</span>
        {sorted && <Icon name={sort.direction === "asc" ? "up" : "down"} />}
        {column.compact && !sorted && <Icon name="chevron" />}
      </button>
      <Resizer column={column} width={width} {...resize} />
    </div>
  );
}

/** The edge after a column. */
function Resizer({ column, width, onResizing, onResizeEnd, onWidth, onFit }: ResizeHandlers & { column: Column; width: number }) {
  const { key, label } = column;
  const startWidth = useRef(width);
  const [smallest, largest] = widthLimits(key);
  const drag = useDrag({
    distance: 3,
    onStart: () => {
      startWidth.current = width;
    },
    onMove: (to, from) => onResizing(key, limitWidth(key, startWidth.current + to.x - from.x)),
    onDrop: (to, from) => onWidth(key, limitWidth(key, startWidth.current + to.x - from.x)),
    onEnd: onResizeEnd,
  });

  return (
    <div
      role="separator"
      tabIndex={0}
      className="resizer"
      title="Drag to resize, double-click to fit"
      aria-orientation="vertical"
      aria-label={`Width of ${label}`}
      aria-valuenow={Math.round(width)}
      aria-valuemin={smallest}
      aria-valuemax={largest}
      {...drag.handlers}
      onDoubleClick={() => onFit(key)}
      onKeyDown={(event) => {
        const step = event.shiftKey ? 40 : 8;
        if (event.key === "ArrowLeft") onWidth(key, limitWidth(key, width - step));
        else if (event.key === "ArrowRight") onWidth(key, limitWidth(key, width + step));
        else if (event.key === "Enter") onFit(key);
        else return;
        event.preventDefault(); // In the table, the arrows open and close the rows
      }}
    />
  );
}
