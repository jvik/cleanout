import type { Location, Title } from "../api/types.ts";
import { libraryIds } from "./duplicates.ts";
import { neverWatchedByThem } from "./requests.ts";
import { type Activity, activityOf, goalMet } from "./torrents.ts";

export type TorrentFilter = Activity | "none";

/** `never` and `months` together mean never, or longer ago than that. */
export type ViewedFilter = "not_in_plex" | { never: boolean; months: number | null };

export type RequestedFilter = "anyone" | "nobody" | { by: string };

export interface Filters {
  text: string;
  locations: Location[]; // Empty: all of them
  libraries: string[]; // IDs. Empty: all of them, and titles that are in none
  viewed: ViewedFilter | null;
  torrent: TorrentFilter | null;
  indexer: string | null; // That any of its torrents came from
  goalMet: boolean | null;
  minGb: number | null;
  addedMonths: number | null; // Added more than this long ago
  monitored: boolean | null;
  ended: boolean | null;
  requested: RequestedFilter | null;
  notWatchedByThem: boolean; // By whoever asked for it
  oldVersions: boolean;
  duplicates: boolean; // In several folders of the libraries
}

export const NO_FILTERS: Filters = {
  text: "",
  locations: [],
  libraries: [],
  viewed: null,
  torrent: null,
  indexer: null,
  goalMet: null,
  minGb: null,
  addedMonths: null,
  monitored: null,
  ended: null,
  requested: null,
  notWatchedByThem: false,
  oldVersions: false,
  duplicates: false,
};

/** Without accents and case, so that "amelie" finds "Amélie". */
export function searchable(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replaceAll("ø", "o")
    .replaceAll("æ", "ae");
}

const haystacks = new WeakMap<Title, string>();

function haystack(title: Title): string {
  let text = haystacks.get(title);
  if (text === undefined) {
    // Only the last part of the path: the folders above it would match almost everything.
    const paths = [title.path, ...title.folders.map(({ path }) => path)];
    const folders = paths.map((path) => path?.split("/").at(-1) ?? "");
    const torrents = title.torrents.map((torrent) => torrent.name);
    text = searchable([title.name, title.year, title.resolution, ...folders, ...torrents].join("\n"));
    haystacks.set(title, text);
  }
  return text;
}

export function monthsBefore(now: number, months: number): number {
  const date = new Date(now);
  date.setMonth(date.getMonth() - months);
  return date.getTime();
}

function viewedMatches(title: Title, filter: ViewedFilter, now: number): boolean {
  const { state, last_viewed_at } = title.watch;
  if (filter === "not_in_plex") return state === "not_in_plex";
  if (filter.never && state === "never") return true;
  if (filter.months === null || last_viewed_at === null) return false;
  return Date.parse(last_viewed_at) < monthsBefore(now, filter.months);
}

/** With both, it is about what that one person asked for and hasn't watched. */
function requestsMatch(title: Title, requested: RequestedFilter | null, notWatched: boolean): boolean {
  if (requested === "nobody") return title.requests.length === 0;
  const requests =
    requested === null || requested === "anyone" ? title.requests : title.requests.filter(({ by }) => by === requested.by);
  return requests.length > 0 && (!notWatched || neverWatchedByThem(requests));
}

/** `ignore` leaves out one filter, to show what each choice in that filter would give. */
export function makeFilter(filters: Filters, now: number, ignore?: "locations" | "indexer"): (title: Title) => boolean {
  const words = searchable(filters.text).split(/\s+/).filter(Boolean);
  const locations = ignore === "locations" ? [] : filters.locations;
  const indexer = ignore === "indexer" ? null : filters.indexer;
  const { libraries, torrent, viewed, requested, notWatchedByThem } = filters;
  const minSize = filters.minGb === null ? 0 : filters.minGb * 1e9;
  const addedBefore = filters.addedMonths === null ? null : monthsBefore(now, filters.addedMonths);

  return (title) => {
    if (locations.length > 0 && !locations.includes(title.location)) return false;
    if (libraries.length > 0 && !libraryIds(title).some((id) => libraries.includes(id))) return false;
    if (title.size < minSize) return false;
    if (filters.oldVersions && title.related_id === null) return false;
    if (filters.duplicates && title.folders.length === 0) return false;
    if (filters.goalMet !== null && goalMet(title) !== filters.goalMet) return false;
    if (torrent === "none" && title.torrents.length > 0) return false;
    if (torrent !== null && torrent !== "none" && !title.torrents.some((t) => activityOf(t) === torrent)) return false;
    if (indexer !== null && !title.torrents.some((t) => t.indexer === indexer)) return false;
    if (addedBefore !== null && (title.added_at === null || Date.parse(title.added_at) >= addedBefore)) return false;
    // What Radarr and Sonarr don't know is neither monitored nor ended.
    if (filters.monitored !== null && title.arr?.monitored !== filters.monitored) return false;
    if (filters.ended !== null && title.arr?.ended !== filters.ended) return false;
    if ((requested !== null || notWatchedByThem) && !requestsMatch(title, requested, notWatchedByThem)) return false;
    if (viewed !== null && !viewedMatches(title, viewed, now)) return false;
    return words.length === 0 || words.every((word) => haystack(title).includes(word));
  };
}

export function hasFilters(filters: Filters): boolean {
  return JSON.stringify({ ...filters, text: filters.text.trim() }) !== JSON.stringify(NO_FILTERS);
}

export interface Preset {
  label: string;
  patch: Partial<Filters>;
}

// Each preset changes one filter, so that they can be combined with each other and with the rest.
// The easy wins first: nobody would miss these.
export const PRESETS: Preset[] = [
  { label: "Only in downloads", patch: { locations: ["downloads"] } },
  { label: "Stored twice", patch: { locations: ["copied"] } },
  { label: "Old versions", patch: { oldVersions: true } },
  { label: "Duplicate folders", patch: { duplicates: true } },
  { label: "Never watched", patch: { viewed: { never: true, months: null } } },
  { label: "Not watched for a year", patch: { viewed: { never: true, months: 12 } } },
  { label: "Requested, never watched by them", patch: { notWatchedByThem: true } },
  { label: "Done seeding", patch: { goalMet: true } },
];

export function isPresetOn(preset: Preset, filters: Filters): boolean {
  return Object.entries(preset.patch).every(
    ([key, value]) => JSON.stringify(filters[key as keyof Filters]) === JSON.stringify(value),
  );
}

export function togglePreset(preset: Preset, filters: Filters): Filters {
  if (!isPresetOn(preset, filters)) return { ...filters, ...preset.patch };
  const off = Object.fromEntries(Object.keys(preset.patch).map((key) => [key, NO_FILTERS[key as keyof Filters]]));
  return { ...filters, ...off };
}

export function totalSize(titles: Pick<Title, "size">[]): number {
  return titles.reduce((sum, title) => sum + title.size, 0);
}
