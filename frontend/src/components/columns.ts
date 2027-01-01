import type { SortKey } from "../lib/sort.ts";
import type { ColumnChoice, ColumnWidths } from "../state/columnSettings.ts";

export interface Column {
  key: SortKey;
  label: string;
  width: number;
  number?: boolean; // Right-aligned
  compact?: boolean; // Only the symbol
}

export const NARROW = 680; // Below this, a row has two lines and no columns

const SELECT_WIDTH = 40; // Also in list.css, where the name stays beside it
const NAME_WIDTH = 260; // What the name needs before other columns get any room
const TREE_NAME_WIDTH = 320; // With room for what is inside, which is further to the right

interface Shown {
  series: boolean;
  library: boolean;
  resolution: boolean;
  watch: boolean;
  torrents: boolean;
  indexer: boolean;
  requests: boolean;
}

// The first to go when there is little room. The symbol for the location is explained right above the table,
// so its words go before columns that are nowhere else.
const LEAST_IMPORTANT: SortKey[] = ["library", "resolution", "added", "location", "watched", "requested", "indexer"];
const COMPACT_LOCATION = 48;
const CRAMPED_NAME = 280; // For a series. Then the state of the torrents goes too. The ratio stays, and the details have the rest
const CRAMPED_FILM_NAME = 220;

/** Every column that makes sense in this view, in the usual order. */
export function allColumns(shown: Shown): Column[] {
  const columns: (Column | false)[] = [
    { key: "name", label: "Name", width: 0 },
    shown.library && { key: "library", label: "Library", width: 128 },
    shown.resolution && { key: "resolution", label: "Quality", width: 72 },
    { key: "location", label: "Location", width: 152 },
    { key: "size", label: "Size", width: 92, number: true },
    shown.watch && { key: "viewed", label: "Last viewed", width: 156 },
    shown.watch && shown.series && { key: "watched", label: "Watched", width: 88, number: true },
    shown.requests && { key: "requested", label: "Requested by", width: 132 },
    shown.indexer && { key: "indexer", label: "Indexer", width: 128 },
    shown.torrents && { key: "torrents", label: "Torrents", width: 136 },
    shown.torrents && { key: "ratio", label: "Ratio", width: 76, number: true },
    { key: "added", label: "Added", width: 116, number: true },
  ];
  return columns.filter((column) => column !== false);
}

/** Without the name, unless it has a width of its own. */
export const tableWidth = (columns: Column[]) => columns.reduce((sum, column) => sum + column.width, SELECT_WIDTH);

const withoutWords = (location: Column): Column => ({ ...location, width: COMPACT_LOCATION, compact: true });

/** Libraries can have long names. They get some of what the name has no use for. */
function withSpareRoom(columns: Column[], width: number): Column[] {
  const spare = Math.min(80, Math.max(0, Math.floor((width - tableWidth(columns) - 380) / 2)));
  return spare > 0 ? columns.map((column) => (column.key === "library" ? { ...column, width: column.width + spare } : column)) : columns;
}

/** As many as there is room for. Importance decides, and not the order. */
export function fitColumns(columns: Column[], width: number, isTree: boolean): Column[] {
  const nameWidth = isTree ? TREE_NAME_WIDTH : NAME_WIDTH;
  let fitted = columns;
  const room = () => width - tableWidth(fitted);
  if (room() >= nameWidth) return withSpareRoom(columns, width);
  for (const key of LEAST_IMPORTANT) {
    if (room() >= nameWidth) break;
    fitted =
      key === "location"
        ? fitted.map((column) => (column.key === key ? withoutWords(column) : column))
        : fitted.filter((column) => column.key !== key);
  }
  if (isTree && room() < CRAMPED_NAME) fitted = fitted.filter((column) => column.key !== "torrents");
  // A wide column that went may have left enough to write the location out after all.
  const location = columns.find((column) => column.key === "location");
  if (!location || room() - (location.width - COMPACT_LOCATION) < nameWidth) return fitted;
  return fitted.map((column) => (column.key === "location" ? location : column));
}

/**
 * Columns that somebody chose, or gave a width, are all shown. To make room, the location loses its words and the name
 * gets narrower, unless they have a width of their own. When that isn't enough, the table scrolls sideways.
 */
export function fitChosen(columns: Column[], width: number, isTree: boolean, widths: ColumnWidths = {}): Column[] {
  const own = columns.map((column) => (widths[column.key] === undefined ? column : withWidth(column, widths[column.key] as number)));
  const namePreferred = widths.name === undefined ? (isTree ? TREE_NAME_WIDTH : NAME_WIDTH) : 0;
  if (width - tableWidth(own) >= namePreferred) {
    return widths.name === undefined && widths.library === undefined ? withSpareRoom(own, width) : own;
  }
  const fitted = own.map((column) => (column.key === "location" && widths.location === undefined ? withoutWords(column) : column));
  const smallest = isTree ? CRAMPED_NAME : CRAMPED_FILM_NAME;
  if (widths.name !== undefined || width - tableWidth(fitted) >= smallest) return fitted;
  return fitted.map((column) => (column.key === "name" ? { ...column, width: smallest } : column));
}

/**
 * The columns to show. Widths that somebody has set never decide which ones automatic shows, or a column would come
 * or go because another one was resized.
 */
export function layOut(columns: Column[], choice: ColumnChoice, widths: ColumnWidths, width: number, isTree: boolean): Column[] {
  const automatic = fitColumns(columns, width, isTree);
  if (!choice && Object.keys(widths).length === 0) return automatic;
  const keys = choice ?? automatic.map(({ key }) => key);
  return fitChosen(columns.filter(({ key }) => key === "name" || keys.includes(key)), width, isTree, widths);
}

/** Without a width, the name gets what is left and everything fits. */
export function scrollsSideways(columns: Column[], width: number): boolean {
  return tableWidth(columns) > width && columns.some((column) => column.key === "name" && column.width > 0);
}

// From where a column still says something, to where it has room for anything.
const LIMITS: Record<SortKey, [smallest: number, largest: number]> = {
  name: [160, 2000],
  library: [64, 400],
  resolution: [56, 240],
  location: [COMPACT_LOCATION, 320],
  size: [84, 240],
  viewed: [88, 400],
  watched: [64, 240],
  requested: [64, 400],
  indexer: [64, 400],
  torrents: [72, 400],
  ratio: [64, 240],
  added: [72, 300],
};

export const widthLimits = (key: SortKey) => LIMITS[key];

export function limitWidth(key: SortKey, width: number): number {
  const [smallest, largest] = LIMITS[key];
  return Math.round(Math.min(largest, Math.max(smallest, width)));
}

export const LOCATION_WORDS = 148; // What "Downloads only" needs, with the symbol

export function withWidth(column: Column, width: number): Column {
  const limited = limitWidth(column.key, width);
  return { ...column, width: limited, compact: column.key === "location" && limited < LOCATION_WORDS };
}

/**
 * What stays in place when the rest scrolls: the checkbox and the name. A name that leaves too little room for the
 * others stays with only a part of its width. Before the table scrolls, it is seen in full.
 */
export function frozenWidth(columns: Column[], width: number): number {
  const withName = tableWidth(columns.filter((column) => column.key === "name"));
  return Math.min(withName, Math.max(SELECT_WIDTH + LIMITS.name[0], width - 240));
}

export function gridTemplate(columns: Column[], contentOf?: SortKey): string {
  const track = ({ key, width }: Column) => (key === contentOf ? "max-content" : width ? `${width}px` : "minmax(0, 1fr)");
  return [`${SELECT_WIDTH}px`, ...columns.map(track)].join(" ");
}
