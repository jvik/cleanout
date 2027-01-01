import type { Title } from "../api/types.ts";
import { indexersIn } from "./indexers.ts";
import { LOCATIONS } from "./words.ts";

export const SORT_KEYS = [
  "name",
  "library",
  "resolution",
  "location",
  "size",
  "viewed",
  "watched",
  "requested",
  "indexer",
  "torrents",
  "ratio",
  "added",
] as const;

export type SortKey = (typeof SORT_KEYS)[number];

export interface Sort {
  key: SortKey;
  direction: "asc" | "desc";
}

export const DEFAULT_SORT: Sort = { key: "size", direction: "desc" };

// What the first click on a column gives: what you most likely look for in this tool.
const FIRST_DIRECTION: Record<SortKey, Sort["direction"]> = {
  name: "asc",
  library: "asc",
  resolution: "desc",
  location: "asc",
  size: "desc",
  viewed: "asc",
  watched: "asc",
  requested: "asc",
  indexer: "asc",
  torrents: "desc",
  ratio: "desc",
  added: "asc",
};

export function nextSort(current: Sort, key: SortKey): Sort {
  if (current.key !== key) return { key, direction: FIRST_DIRECTION[key] };
  return { key, direction: current.direction === "asc" ? "desc" : "asc" };
}

const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

/** Null means unknown, and always comes last. */
function sortValue(title: Title, key: SortKey): number | string | null {
  switch (key) {
    case "name":
      return title.sort_name;
    case "library":
      return title.library?.name ?? null;
    case "resolution":
      return title.resolution === null ? null : Number.parseInt(title.resolution, 10) || 0;
    case "location":
      return LOCATIONS.indexOf(title.location);
    case "size":
      return title.size;
    case "viewed":
      // Never is longer ago than any date.
      if (title.watch.state === "never") return 0;
      return title.watch.last_viewed_at === null ? null : Date.parse(title.watch.last_viewed_at);
    case "watched": {
      const { episodes_watched, episodes_total } = title.watch;
      return episodes_watched === null || !episodes_total ? null : episodes_watched / episodes_total;
    }
    case "requested":
      return title.requests[0]?.by ?? null;
    case "indexer":
      return indexersIn(title.torrents)[0]?.name ?? null;
    case "torrents":
      return title.torrents.length || null;
    case "ratio":
      return title.ratio;
    case "added":
      return title.added_at === null ? null : Date.parse(title.added_at);
  }
}

export function sortTitles(titles: Title[], sort: Sort): Title[] {
  const factor = sort.direction === "asc" ? 1 : -1;
  return titles
    .map((title) => ({ title, value: sortValue(title, sort.key) }))
    .sort((a, b) => compare(a.value, b.value, factor) || b.title.size - a.title.size || byName(a.title, b.title))
    .map(({ title }) => title);
}

function compare(a: number | string | null, b: number | string | null, factor: number): number {
  if (a === null || b === null) return Number(a === null) - Number(b === null);
  if (typeof a === "string" || typeof b === "string") return factor * collator.compare(String(a), String(b));
  return factor * (a - b);
}

function byName(a: Title, b: Title): number {
  return collator.compare(a.sort_name, b.sort_name);
}
