import type { Episode, Location, Title, TitleDetail, Torrent, Watch } from "../api/types.ts";

// The list as it is shown: every title, and under those that are open their seasons, episodes and torrents.
// One flat list, where every row is equally high, so that it can be drawn a screen at a time.

/** The torrents that have something in a row. */
export interface RowTorrents {
  all: Torrent[];
  // Those that also have episodes outside the row, with how many they have in all. What they have
  // uploaded can't be split, so their ratio says nothing about this row alone.
  packs: ReadonlyMap<string, number>;
}

interface Place {
  key: string; // A title's is its ID
  titleId: string;
  season: number | null; // The one it is in
  level: number;
  position: number; // Among its siblings, from 1
  siblings: number;
  open: boolean | null; // Null: there is nothing inside
}

export type TitleRow = Place & { type: "title"; title: Title };
export type SeasonRow = Place & { type: "season"; title: Title; content: SeasonNode };
export type EpisodeRow = Place & { type: "episode" } & EpisodeNode;
export type TorrentRow = Place & { type: "torrent"; torrent: Torrent; episodes: number };
export type MessageRow = Place & { type: "message"; state: "loading" | "error" | "empty"; text: string };
export type TreeRow = TitleRow | SeasonRow | EpisodeRow | TorrentRow | MessageRow;

export interface EpisodeNode {
  episode: Episode;
  torrents: RowTorrents;
  copyIn: "library" | "downloads" | null; // Which of the two a copied episode is, since they look the same
}

/** What is known about the inside of a title. An old detail stays when a new one can't be had. */
export interface DetailEntry {
  detail: TitleDetail | null;
  error: string | null;
}

export interface SeasonNode {
  number: number | null; // Null: couldn't be told. Those episodes only go with the whole series
  size: number;
  location: Location;
  episodeCount: number;
  watch: Watch;
  torrents: RowTorrents;
  episodes: EpisodeNode[];
}

const NOTHING_OPEN: ReadonlySet<string> = new Set();

export function flatten(
  titles: Title[],
  expanded: ReadonlySet<string> = NOTHING_OPEN,
  details: ReadonlyMap<string, DetailEntry> = new Map(),
): TreeRow[] {
  const rows: TreeRow[] = [];
  titles.forEach((title, index) => {
    const open = title.kind === "tv" ? expanded.has(title.id) : null;
    const place = { titleId: title.id, season: null, position: index + 1, siblings: titles.length };
    rows.push({ ...place, type: "title", key: title.id, level: 1, open, title });
    if (open) addInside(rows, title, expanded, details.get(title.id));
  });
  return rows;
}

function addInside(rows: TreeRow[], title: Title, expanded: ReadonlySet<string>, entry: DetailEntry | undefined): void {
  const seasons = entry?.detail ? seasonsOf(entry.detail) : [];
  const message = entry?.error
    ? ({ state: "error", text: entry.error } as const)
    : !entry?.detail
      ? ({ state: "loading", text: "Reading the episodes…" } as const)
      : seasons.length === 0
        ? ({ state: "empty", text: "No episodes among the files." } as const)
        : null;
  if (message) {
    const place = { titleId: title.id, season: null, level: 2, position: 1, siblings: 1, open: null };
    rows.push({ ...place, type: "message", key: `${title.id}/message`, ...message });
  }

  seasons.forEach((content, index) => {
    const key = `${title.id}/s${content.number ?? "?"}`;
    const open = content.episodes.length > 0 ? expanded.has(key) : null;
    const inSeason = { titleId: title.id, season: content.number };
    rows.push({ ...inSeason, type: "season", key, level: 2, position: index + 1, siblings: seasons.length, open, title, content });
    if (!open) return;
    content.episodes.forEach((node, index) => {
      const { episode, torrents } = node;
      // Never the number: a copied episode is two files with the same one.
      const key = `${title.id}/e${episode.file_id}`;
      // With one torrent, its state and ratio are in the row already.
      const open = torrents.all.length > 1 ? expanded.has(key) : null;
      const siblings = content.episodes.length;
      rows.push({ ...inSeason, type: "episode", key, level: 3, position: index + 1, siblings, open, ...node });
      if (!open) return;
      torrents.all.forEach((torrent, index) => {
        const place = { ...inSeason, level: 4, position: index + 1, siblings: torrents.all.length, open: null };
        rows.push({ ...place, type: "torrent", key: `${key}/${torrent.hash}`, torrent, episodes: torrents.packs.get(torrent.hash) ?? 1 });
      });
    });
  });
}

const known = new WeakMap<TitleDetail, SeasonNode[]>();

/** The seasons with their episodes and torrents. Episodes of an unknown season come last, as one of their own. */
export function seasonsOf(detail: TitleDetail): SeasonNode[] {
  const found = known.get(detail);
  if (found) return found;

  const torrents = new Map(detail.torrents.map((torrent) => [torrent.hash, torrent]));
  const reach = countHashes(detail.episodes);
  const bySeason = Map.groupBy(detail.episodes, (episode) => episode.season);
  const torrentsOf = (episodes: Episode[]): RowTorrents => {
    const inside = countHashes(episodes);
    const all = [...inside.keys()].map((hash) => torrents.get(hash)).filter((torrent) => torrent !== undefined);
    const beyond = [...inside].filter(([hash, amount]) => (reach.get(hash) ?? 0) > amount);
    return { all, packs: new Map(beyond.map(([hash]) => [hash, reach.get(hash) ?? 0])) };
  };
  const inLibrary = new Set(detail.files.filter((file) => file.place === "library").map((file) => file.file_id));
  const inside = (episodes: Episode[]) => ({
    torrents: torrentsOf(episodes),
    episodes: episodes.map((episode) => ({
      episode,
      torrents: torrentsOf([episode]),
      copyIn: episode.location !== "copied" ? null : inLibrary.has(episode.file_id) ? ("library" as const) : ("downloads" as const),
    })),
  });

  const content: SeasonNode[] = detail.seasons.map(({ number, size, location, episode_count, watch }) => ({
    number,
    size,
    location,
    episodeCount: episode_count,
    watch,
    ...inside(bySeason.get(number) ?? []),
  }));
  const loose = bySeason.get(null);
  if (loose) content.push({ ...summaryOf(loose), ...inside(loose) });
  known.set(detail, content);
  return content;
}

function countHashes(episodes: Episode[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const { torrents } of episodes) for (const hash of torrents) counts.set(hash, (counts.get(hash) ?? 0) + 1);
  return counts;
}

/** The server only sums up seasons with a number. */
function summaryOf(episodes: Episode[]) {
  const locations = new Set(episodes.map((episode) => episode.location));
  const [only = "library"] = locations;
  const latest = episodes.map(({ watch }) => watch).sort((a, b) => time(b) - time(a))[0] as Watch;
  const plays = episodes.reduce((sum, { watch }) => sum + watch.plays, 0);
  return {
    number: null,
    size: episodes.reduce((sum, episode) => sum + episode.size, 0),
    location: locations.size === 1 ? only : locations.has("copied") ? "copied" : ("partial" as Location),
    episodeCount: episodes.length,
    watch: { ...latest, plays },
  };
}

function time(watch: Watch): number {
  return watch.last_viewed_at === null ? 0 : Date.parse(watch.last_viewed_at);
}

/** The torrent with the lowest ratio, which is the one that is furthest from being done. */
export function lowestRatio({ all, packs }: RowTorrents): Torrent | undefined {
  // When a pack is as low as a torrent for just this, the latter says more.
  return [...all].sort((a, b) => a.ratio - b.ratio || Number(packs.has(a.hash)) - Number(packs.has(b.hash)))[0];
}

/** The index of the row that this one is inside, or -1. */
export function parentOf(rows: TreeRow[], index: number): number {
  const level = rows[index]?.level ?? 1;
  for (let above = index - 1; above >= 0; above -= 1) {
    if ((rows[above]?.level ?? 1) < level) return above;
  }
  return -1;
}
