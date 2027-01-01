import type { Kind, Location } from "../api/types.ts";
import { type Filters, NO_FILTERS, type RequestedFilter, type TorrentFilter, type ViewedFilter } from "./filter.ts";
import { DEFAULT_SORT, type Sort, SORT_KEYS } from "./sort.ts";
import { LOCATIONS } from "./words.ts";

// Everything that decides what is on the page is in the address, so that it survives reload, the back
// button and bookmarks. The selection is not: a bookmark must never select something to delete.

export const VIEWS = ["films", "series", "other", "history"] as const;
export type View = (typeof VIEWS)[number];

export const VIEW_KIND: Record<Exclude<View, "history">, Kind> = { films: "movie", series: "tv", other: "other" };
export const KIND_VIEW: Record<Kind, View> = { movie: "films", tv: "series", other: "other" };

export interface PageState {
  view: View;
  filters: Filters;
  sort: Sort;
  open: string | null; // The title shown in the side panel
}

const TORRENT_FILTERS: TorrentFilter[] = ["seeding", "stopped", "error", "downloading", "none"];

export function parsePage(search: string): PageState {
  const params = new URLSearchParams(search);
  const key = params.get("sort");
  const view = params.get("view");
  const torrent = params.get("torrent");
  return {
    view: isOneOf(view, VIEWS) ? view : "films",
    filters: {
      text: params.get("q") ?? "",
      locations: list(params.get("location")).filter((value): value is Location => isOneOf(value, LOCATIONS)),
      libraries: params.getAll("library"),
      viewed: parseViewed(params.get("viewed")),
      torrent: isOneOf(torrent, TORRENT_FILTERS) ? torrent : null,
      indexer: params.get("indexer") || null,
      goalMet: yesOrNo(params.get("goal_met")),
      minGb: positive(params.get("min_gb")),
      addedMonths: positive(params.get("added_months")),
      monitored: yesOrNo(params.get("monitored")),
      ended: yesOrNo(params.get("ended")),
      requested: parseRequested(params.get("requested")),
      notWatchedByThem: params.get("not_watched_by_them") === "yes",
      oldVersions: params.get("old_versions") === "yes",
      duplicates: params.get("duplicates") === "yes",
    },
    sort: isOneOf(key, SORT_KEYS) ? { key, direction: params.get("dir") === "asc" ? "asc" : "desc" } : DEFAULT_SORT,
    open: params.get("open"),
  };
}

/** Leaves out everything that is as usual, so that addresses stay short. */
export function formatPage(page: PageState): string {
  const { filters, sort } = page;
  const params = new URLSearchParams();
  if (page.view !== "films") params.set("view", page.view);
  if (filters.text.trim()) params.set("q", filters.text);
  if (filters.locations.length > 0) params.set("location", filters.locations.join(","));
  for (const id of filters.libraries) params.append("library", id);
  if (filters.viewed !== null) params.set("viewed", formatViewed(filters.viewed));
  if (filters.torrent !== null) params.set("torrent", filters.torrent);
  if (filters.indexer !== null) params.set("indexer", filters.indexer);
  if (filters.goalMet !== null) params.set("goal_met", filters.goalMet ? "yes" : "no");
  if (filters.minGb !== null) params.set("min_gb", String(filters.minGb));
  if (filters.addedMonths !== null) params.set("added_months", String(filters.addedMonths));
  if (filters.monitored !== null) params.set("monitored", filters.monitored ? "yes" : "no");
  if (filters.ended !== null) params.set("ended", filters.ended ? "yes" : "no");
  if (filters.requested !== null) params.set("requested", formatRequested(filters.requested));
  if (filters.notWatchedByThem) params.set("not_watched_by_them", "yes");
  if (filters.oldVersions) params.set("old_versions", "yes");
  if (filters.duplicates) params.set("duplicates", "yes");
  if (sort.key !== DEFAULT_SORT.key || sort.direction !== DEFAULT_SORT.direction) {
    params.set("sort", sort.key);
    params.set("dir", sort.direction);
  }
  if (page.open !== null) params.set("open", page.open);
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** "never", "over-12", "never-or-over-12" or "not-in-plex". The drop-down uses the same values. */
export function formatViewed(viewed: ViewedFilter): string {
  if (viewed === "not_in_plex") return "not-in-plex";
  if (viewed.months === null) return "never";
  return `${viewed.never ? "never-or-" : ""}over-${viewed.months}`;
}

export function parseViewed(value: string | null): ViewedFilter | null {
  if (value === "not-in-plex") return "not_in_plex";
  if (value === "never") return { never: true, months: null };
  const match = /^(never-or-)?over-(\d{1,3})$/.exec(value ?? "");
  return match ? { never: match[1] !== undefined, months: Number(match[2]) } : null;
}

/** "anyone", "nobody" or "by-maren", since a person can have any name. The drop-down uses the same values. */
export function formatRequested(requested: RequestedFilter): string {
  return typeof requested === "string" ? requested : `by-${requested.by}`;
}

export function parseRequested(value: string | null): RequestedFilter | null {
  if (value === "anyone" || value === "nobody") return value;
  return value?.startsWith("by-") && value.length > 3 ? { by: value.slice(3) } : null;
}

/** Another view starts without filters, but keeps the sorting when it has that column. */
export function pageFor(view: View, sort: Sort): PageState {
  const keep = sort.key !== "watched" || view === "series";
  return { view, filters: NO_FILTERS, sort: keep ? sort : DEFAULT_SORT, open: null };
}

function list(value: string | null): string[] {
  return value ? value.split(",") : [];
}

function yesOrNo(value: string | null): boolean | null {
  return value === "yes" ? true : value === "no" ? false : null;
}

function positive(value: string | null): number | null {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : null;
}

function isOneOf<T extends string>(value: string | null, allowed: readonly T[]): value is T {
  return allowed.includes(value as T);
}
