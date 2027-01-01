/** Title IDs with the seasons that are selected, or null for the whole title. */
export type Selection = ReadonlyMap<string, readonly number[] | null>;
export type Tick = "all" | "some" | "none";

export const NOTHING_SELECTED: Selection = new Map();

export function tickOf(selection: Selection, id: string): Tick {
  const seasons = selection.get(id);
  return seasons === undefined ? "none" : seasons === null ? "all" : "some";
}

/** True too when the whole title is selected. */
export function isSeasonSelected(selection: Selection, id: string, season: number): boolean {
  const seasons = selection.get(id);
  return seasons === null || (seasons?.includes(season) ?? false);
}

/** The whole title, or nothing of it. */
export function toggle(selection: Selection, id: string): Selection {
  return setTitles(selection, [id], tickOf(selection, id) !== "all");
}

/**
 * Ticking every season isn't the same as the whole title, which also takes what has no season and removes
 * the series from Sonarr. So the title is never selected as a side effect.
 */
export function toggleSeason(selection: Selection, id: string, season: number, all: number[]): Selection {
  return setSeasons(selection, id, [season], !isSeasonSelected(selection, id, season), all);
}

/** Sets everything from `anchor` to `target`, in the order shown, to what the anchor is. */
export function selectRange(selection: Selection, order: string[], anchor: string | null, target: string): Selection {
  const ids = between(order, anchor, target);
  // The anchor can be gone, after a filter or a delete.
  if (ids === null || anchor === null) return toggle(selection, target);
  return setTitles(selection, ids, tickOf(selection, anchor) === "all");
}

export function selectSeasonRange(selection: Selection, id: string, all: number[], anchor: number, target: number): Selection {
  const seasons = between(all, anchor, target);
  if (seasons === null) return toggleSeason(selection, id, target, all);
  return setSeasons(selection, id, seasons, isSeasonSelected(selection, id, anchor), all);
}

/** Selects all of them, or none when all are selected already. What is selected elsewhere stays. */
export function toggleAll(selection: Selection, ids: string[]): Selection {
  return setTitles(selection, ids, !ids.every((id) => tickOf(selection, id) === "all"));
}

export function setTitles(selection: Selection, ids: string[], on: boolean): Selection {
  const next = new Map(selection);
  for (const id of ids) {
    if (on) next.set(id, null);
    else next.delete(id);
  }
  return next;
}

export function setSeasons(selection: Selection, id: string, seasons: number[], on: boolean, all: number[]): Selection {
  const before = selection.get(id);
  if (before === null && on) return selection;
  const chosen = new Set(before === null ? all : before);
  for (const season of seasons) {
    if (on) chosen.add(season);
    else chosen.delete(season);
  }
  const next = new Map(selection);
  if (chosen.size > 0) next.set(id, [...chosen].sort((a, b) => a - b));
  else next.delete(id);
  return next;
}

/** Drops what no longer exists. `seasonsOf` is undefined when they aren't known. Returns the same map when nothing goes. */
export function keepExisting(
  selection: Selection,
  exists: (id: string) => boolean,
  seasonsOf: (id: string) => number[] | undefined,
): Selection {
  const next = new Map<string, readonly number[] | null>();
  let changed = false;
  for (const [id, seasons] of selection) {
    const known = seasonsOf(id);
    const kept = seasons && known ? seasons.filter((season) => known.includes(season)) : seasons;
    if (!exists(id) || kept?.length === 0) changed = true;
    else {
      next.set(id, kept);
      if (kept?.length !== seasons?.length) changed = true;
    }
  }
  return changed ? next : selection;
}

function between<T>(order: T[], anchor: T | null, target: T): T[] | null {
  const to = order.indexOf(target);
  const from = anchor === null ? -1 : order.indexOf(anchor);
  return from === -1 || to === -1 ? null : order.slice(Math.min(from, to), Math.max(from, to) + 1);
}
