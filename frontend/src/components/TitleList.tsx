import { type CSSProperties, memo, type Ref, type UIEvent, useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Title } from "../api/types.ts";
import { count } from "../lib/format.ts";
import { isSeasonSelected, type Selection, type Tick, tickOf } from "../lib/selection.ts";
import type { Sort, SortKey } from "../lib/sort.ts";
import type { TreeRow } from "../lib/tree.ts";
import { type Goal, ServerText } from "./bits.tsx";
import { cell, columnsOf, NarrowCells, rowName } from "./cells.tsx";
import { type Column, frozenWidth, gridTemplate, LOCATION_WORDS, limitWidth, scrollsSideways, tableWidth, withWidth } from "./columns.ts";
import { Heading } from "./Heading.tsx";
import { Icon } from "./Icon.tsx";
import { Scrollbar, setScrollbar } from "./Scrollbar.tsx";
import { landing } from "./useDrag.ts";

// Must match the heights in list.css
const ROW_HEIGHT = 34;
const NARROW_ROW_HEIGHT = 62;
const OVERSCAN = 10;
const SCROLL_EDGE = 48; // A heading that is dragged this near the edge scrolls the table

export interface ListHandle {
  /** Scrolls so that the row is clear of the sticky parts, and gives it the focus. */
  reveal(index: number): void;
  scrollToTop(): void;
}

interface Props {
  ref: Ref<ListHandle>;
  label: string;
  isTree: boolean; // Series can be opened. Films have nothing inside
  titles: Title[];
  rows: TreeRow[];
  columns: Column[];
  width: number;
  narrow: boolean;
  sort: Sort;
  onSort: (sort: Sort) => void;
  onColumnWidth: (key: SortKey, width: number) => void;
  onColumnMove: (key: SortKey, to: number) => void;
  selection: Selection;
  activeKey: string | null;
  openId: string | null;
  goal: Goal;
  now: number;
  onSelect: (row: TreeRow, range: boolean) => void;
  onSelectAll: () => void;
  onOpen: (id: string) => void;
  onToggle: (row: TreeRow) => void;
  onRetry: (id: string) => void;
  onFocusRow: (key: string) => void;
}

/** Only the rows on the screen exist, so 3000 titles are as quick as 30. */
export function TitleList(props: Props) {
  const { ref, isTree, titles, rows, width, narrow, sort, onSort, selection, activeKey, openId, goal, now } = props;
  const rowHeight = narrow ? NARROW_ROW_HEIGHT : ROW_HEIGHT;
  const body = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const scrollbar = useRef<HTMLDivElement>(null);
  const bodyId = useId();
  const table = useRef<HTMLDivElement>(null);

  // While an edge is dragged, everything else keeps its width, also the name. The edge would not follow the pointer
  // if the name took or gave the room.
  const [resize, setResize] = useState<{ key: SortKey; width: number; from: Column[]; reach: number } | null>(null);
  const columns = resize ? resize.from.map((column) => (column.key === resize.key ? withWidth(column, resize.width) : column)) : props.columns;
  const total = Math.max(tableWidth(columns), resize?.reach ?? 0);
  const isWide = !narrow && (scrollsSideways(columns, width) || (resize !== null && total > width));
  const frozen = frozenWidth(columns, width);
  const shownWidth = (column: Column) => column.width || width - tableWidth(columns);
  // The rows get their widths from the CSS, so they only render again when there are other columns.
  const kinds = columns.map(({ key, compact }) => (compact ? `${key}, compact` : key)).join();
  const rowColumns = useMemo(() => columns, [kinds]);

  const [move, setMove] = useState<{ key: SortKey; mark: number | null } | null>(null);
  const pointer = useRef(0);
  const focusNext = useRef<string | null>(null);
  const [range, setRange] = useState({ start: 0, end: 40 });

  useLayoutEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      if (!body.current) return;
      const above = -body.current.getBoundingClientRect().top;
      const start = Math.max(0, Math.floor(above / rowHeight) - OVERSCAN);
      const end = Math.ceil((above + window.innerHeight) / rowHeight) + OVERSCAN;
      // Steps of a few rows, so that most scrolling renders nothing.
      const next = { start: start - (start % 5), end: end + (5 - (end % 5)) };
      setRange((old) => (old.start === next.start && old.end === next.end ? old : next));
    };
    const schedule = () => {
      if (frame === 0) frame = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [rowHeight, rows.length]);

  /**
   * The headings stick to the window, which they couldn't do inside a box that scrolls. So the headings and the rows
   * each scroll by themselves, and follow each other and the scrollbar.
   */
  const scrollSideways = (left: number) => {
    for (const part of [head.current, body.current]) {
      if (part && Math.abs(part.scrollLeft - left) >= 1) part.scrollLeft = left;
    }
    const scrolled = body.current?.scrollLeft ?? 0; // Which can be less than what was asked for
    setScrollbar(scrollbar.current, scrolled);
    table.current?.style.setProperty("--scrolled", String(scrolled));
  };
  const followScroll = isWide ? (event: UIEvent<HTMLElement>) => scrollSideways(event.currentTarget.scrollLeft) : undefined;

  // The browser moves them by itself when there is less to scroll, but not the scrollbar.
  useLayoutEffect(() => {
    if (body.current) scrollSideways(body.current.scrollLeft);
  }, [props.columns, width, resize, rows.length === 0]);

  function startResize(key: SortKey, to: number) {
    setResize((old) => {
      if (old) return { ...old, width: to };
      const from = columns.map((column) => ({ ...column, width: shownWidth(column) }));
      // When the table gets narrower, it must not scroll back, or the edge would move away from the pointer.
      const reach = isWide ? (body.current?.scrollLeft ?? 0) + width : 0;
      return { key, width: to, from, reach };
    });
  }

  /** To what the heading and the rows that exist need: those on the screen, and a few above and below. */
  function fitToContent(key: SortKey) {
    const at = columns.findIndex((column) => column.key === key) + 1;
    const lines = [head.current, ...(body.current?.querySelectorAll(".row:not(.is-message)") ?? [])].filter((line) => line !== null);
    table.current?.style.setProperty("--columns", gridTemplate(columns, key));
    const needed = lines.map((line) => Number.parseFloat(getComputedStyle(line).gridTemplateColumns.split(" ")[at] ?? "0"));
    table.current?.style.setProperty("--columns", gridTemplate(columns));
    const content = Math.ceil(Math.max(...needed));
    props.onColumnWidth(key, limitWidth(key, key === "location" ? Math.max(content, LOCATION_WORDS) : content));
  }

  /** Where the heading would land, and how far from the left of the table that is. */
  function landsAt(key: SortKey, x: number) {
    const frame = head.current?.getBoundingClientRect() ?? new DOMRect();
    const cells = [...(head.current?.querySelectorAll<HTMLElement>("[data-column]") ?? [])].slice(1); // Not the name
    const boxes = cells.map((element) => element.getBoundingClientRect()).map(({ left, right }) => ({ start: left, end: right }));
    const { to, mark } = landing(boxes, cells.findIndex((element) => element.dataset.column === key), x);
    return { to, mark: mark === null ? null : Math.round(Math.min(Math.max(mark - frame.left, isWide ? frozen : 0), frame.width)) };
  }

  function showLanding(key: SortKey) {
    const { mark } = landsAt(key, pointer.current);
    setMove((old) => (old?.key === key && old.mark === mark ? old : { key, mark }));
  }

  const moving = move?.key;
  useEffect(() => {
    if (!moving || !isWide) return;
    let request = requestAnimationFrame(function step() {
      request = requestAnimationFrame(step);
      if (!head.current || !body.current) return;
      const { left, right } = head.current.getBoundingClientRect();
      const before = Math.min(0, pointer.current - (left + frozen) - SCROLL_EDGE);
      const after = Math.max(0, pointer.current - right + SCROLL_EDGE);
      const by = Math.max(-12, Math.min(12, (before + after) / 4));
      if (by === 0) return;
      const old = body.current.scrollLeft;
      scrollSideways(old + Math.sign(by) * Math.ceil(Math.abs(by)));
      if (body.current.scrollLeft !== old) showLanding(moving);
    });
    return () => cancelAnimationFrame(request);
  }, [moving, isWide, frozen]);

  const stickyBottom = () => head.current?.getBoundingClientRect().height ?? 0;

  useImperativeHandle(ref, () => ({
    reveal(index) {
      const target = rows[index];
      if (!body.current || !target) return;
      const top = body.current.getBoundingClientRect().top + index * rowHeight;
      const highest = (head.current ? Number.parseFloat(getComputedStyle(head.current).top) || 0 : 0) + stickyBottom();
      const lowest = window.innerHeight - 64 - (scrollbar.current?.offsetHeight ?? 0); // Room for the selection bar
      if (top < highest) window.scrollBy(0, top - highest);
      else if (top + rowHeight > lowest) window.scrollBy(0, top + rowHeight - lowest);
      focusNext.current = target.key;
      const row = body.current.querySelector<HTMLElement>(`[data-key="${CSS.escape(target.key)}"]`);
      row?.focus({ preventScroll: true });
    },
    scrollToTop() {
      if (!head.current || !body.current) return;
      const stuckAt = Number.parseFloat(getComputedStyle(head.current).top) || 0;
      const top = body.current.getBoundingClientRect().top - stickyBottom() - stuckAt;
      if (top < 0) window.scrollBy(0, top);
    },
  }));

  // The row that should get the focus may not have existed when it was asked for.
  useLayoutEffect(() => {
    if (focusNext.current === null) return;
    const row = body.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(focusNext.current)}"]`);
    if (!row) return;
    focusNext.current = null;
    row.focus({ preventScroll: true });
  });

  const ticks = titles.map((title) => tickOf(selection, title.id));
  const allSelected = titles.length > 0 && ticks.every((tick) => tick === "all");

  const activeIndex = activeKey === null ? -1 : rows.findIndex((row) => row.key === activeKey);
  const shown: number[] = [];
  for (let index = range.start; index < Math.min(range.end, rows.length); index += 1) shown.push(index);
  // The row with the focus stays when it is scrolled away, or the focus would be lost.
  if (activeIndex !== -1 && !shown.includes(activeIndex)) shown.push(activeIndex);

  const selectAll = (
    <label className="select-all" title={allSelected ? "Select none" : "Select all that match"}>
      <Checkbox tick={allSelected ? "all" : ticks.some((tick) => tick !== "none") ? "some" : "none"} onChange={props.onSelectAll} disabled={titles.length === 0} />
      <span className={narrow ? undefined : "sr-only"}>Select all {count(titles.length)}</span>
    </label>
  );

  const sizes = {
    "--columns": gridTemplate(columns),
    "--table-width": `${total}px`,
    "--frozen-width": `${frozen}px`,
  } as CSSProperties;

  const list = (
    <div
      ref={table}
      role={isTree ? "treegrid" : "grid"}
      aria-label={props.label}
      aria-rowcount={rows.length + 1}
      aria-multiselectable="true"
      className={`list ${narrow ? "is-narrow" : ""} ${isTree ? "is-tree" : ""} ${isWide ? "is-wide" : ""}`}
      style={sizes}
    >
      <div role="row" aria-rowindex={1} className="list-head" ref={head} onScroll={followScroll}>
        <div role="columnheader">{selectAll}</div>
        {!narrow &&
          columns.map((column) => (
            <Heading
              key={column.key}
              column={column}
              width={shownWidth(column)}
              sort={sort}
              onSort={onSort}
              onResizing={startResize}
              onResizeEnd={() => setResize(null)}
              onWidth={props.onColumnWidth}
              onFit={fitToContent}
              isMoving={moving === column.key}
              onMoving={(key, x) => {
                pointer.current = x;
                showLanding(key);
              }}
              onMoveDrop={(key, x) => props.onColumnMove(key, landsAt(key, x).to)}
              onMoveEnd={() => setMove(null)}
            />
          ))}
      </div>
      <div
        ref={body}
        id={bodyId}
        role="rowgroup"
        className="list-body"
        style={{ height: rows.length * rowHeight }}
        onScroll={followScroll}
      >
        {shown.map((index) => {
          const row = rows[index] as TreeRow;
          const whole = tickOf(selection, row.titleId);
          const tick = row.season === null ? whole : isSeasonSelected(selection, row.titleId, row.season) ? "all" : "none";
          return (
            <Row
              key={row.key}
              row={row}
              index={index}
              top={index * rowHeight}
              columns={rowColumns}
              scrolls={isWide}
              narrow={narrow}
              // Only whole, for what has no season of its own
              tick={row.type === "title" || tick === "all" ? tick : "none"}
              tabStop={activeIndex === -1 ? index === 0 : index === activeIndex}
              shown={row.type === "title" && openId === row.titleId}
              goal={goal}
              now={now}
              onSelect={props.onSelect}
              onOpen={props.onOpen}
              onToggle={props.onToggle}
              onRetry={props.onRetry}
              onFocusRow={props.onFocusRow}
            />
          );
        })}
      </div>
    </div>
  );

  return (
    <div className="list-frame">
      {list}
      {move && move.mark !== null && <div className="list-mark" style={{ left: move.mark }} />}
      {isWide && rows.length > 0 && (
        <Scrollbar
          ref={scrollbar}
          controls={bodyId}
          total={total}
          width={width}
          getLeft={() => body.current?.scrollLeft ?? 0}
          onScroll={scrollSideways}
        />
      )}
    </div>
  );
}

interface RowProps
  extends Pick<Props, "columns" | "narrow" | "goal" | "now" | "onSelect" | "onOpen" | "onToggle" | "onRetry" | "onFocusRow"> {
  row: TreeRow;
  index: number;
  top: number;
  tick: Tick; // Of the row, or of the season it is in
  scrolls: boolean;
  tabStop: boolean;
  shown: boolean; // In the details panel
}

const focusRow = (inside: HTMLElement) => inside.closest<HTMLElement>('[role="row"]')?.focus({ preventScroll: true });

const Row = memo(function Row(props: RowProps) {
  const { row, index, top, columns, scrolls, narrow, tick, tabStop, shown, goal, now } = props;
  const canSelect = row.type === "title" || (row.type === "season" && row.season !== null);
  const common = {
    role: "row",
    "data-key": row.key,
    "aria-rowindex": index + 2,
    tabIndex: tabStop ? 0 : -1,
    onFocus: () => props.onFocusRow(row.key),
  };
  const style = { transform: `translateY(${top}px)`, "--level": row.level } as CSSProperties;

  if (row.type === "message") {
    return (
      <div {...common} aria-level={row.level} className="row is-inside is-message" style={style}>
        <div role="gridcell" aria-colspan={columns.length + 1}>
          {row.state === "error" ? (
            <span className="problem">
              <Icon name="warning" />
              <ServerText text={row.text} />{" "}
              <button type="button" className="link" tabIndex={-1} onClick={() => props.onRetry(row.titleId)}>
                Try again
              </button>
            </span>
          ) : (
            <span className={`quiet ${row.state}`}>{row.text}</span>
          )}
        </div>
      </div>
    );
  }

  const inTree = row.type !== "title" || row.open !== null;
  const expander = inTree && (
    <span className="expander-place">
      {row.open !== null && (
        <button
          type="button"
          className="expander"
          // The arrow keys do this from the row, so that Tab doesn't stop at every one.
          tabIndex={-1}
          aria-expanded={row.open}
          aria-label={`${{ title: "Seasons", season: "Episodes", episode: "Torrents", torrent: "" }[row.type]} of ${rowName(row)}`}
          onClick={(event) => {
            event.stopPropagation();
            focusRow(event.currentTarget);
            props.onToggle(row);
          }}
        >
          <Icon name="chevron" />
        </button>
      )}
    </span>
  );

  return (
    <div
      {...common}
      aria-level={inTree ? row.level : undefined}
      aria-posinset={inTree ? row.position : undefined}
      aria-setsize={inTree ? row.siblings : undefined}
      aria-expanded={row.open ?? undefined}
      aria-selected={canSelect ? tick === "all" : undefined}
      className={`row ${row.type === "title" ? "" : "is-inside"} ${tick === "all" ? "is-selected" : ""} ${shown ? "is-open" : ""}`}
      style={style}
      onClick={() => props.onOpen(row.titleId)}
    >
      {canSelect ? (
        // The whole cell is the target, and a click here must not open the title.
        <div
          role="gridcell"
          className="cell-select"
          onMouseDown={(event) => {
            if (event.shiftKey) event.preventDefault(); // Or the text in between is marked
          }}
          onClick={(event) => {
            event.stopPropagation();
            focusRow(event.currentTarget);
            props.onSelect(row, event.shiftKey);
          }}
        >
          <Checkbox tick={tick} tabIndex={-1} aria-label={`Select ${rowName(row)}`} />
        </div>
      ) : (
        <div role="gridcell" />
      )}
      {narrow ? (
        <div role="gridcell" className="cell-narrow">
          {expander}
          <NarrowCells row={row} goal={goal} now={now} columns={columns} />
        </div>
      ) : (
        columnsOf(row, columns, scrolls).map(({ column, span }) => (
          <div
            key={column.key}
            role="gridcell"
            className={`cell-${column.key}${column.number ? " is-number" : ""}`}
            aria-colspan={span > 1 ? span : undefined}
            style={span > 1 ? { gridColumn: `span ${span}` } : undefined}
          >
            {column.key === "name" && expander}
            {cell(column, row, { goal, now })}
          </div>
        ))
      )}
    </div>
  );
});

type CheckboxProps = { tick: Tick } & Omit<React.InputHTMLAttributes<HTMLInputElement>, "type" | "checked" | "ref">;

function Checkbox({ tick, ...rest }: CheckboxProps) {
  return (
    <input
      type="checkbox"
      checked={tick === "all"}
      readOnly={!rest.onChange}
      ref={(input) => {
        if (input) input.indeterminate = tick === "some";
      }}
      {...rest}
    />
  );
}
