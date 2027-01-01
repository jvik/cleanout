// Ready-made titles, torrents and plans for the tests.
import type { Episode, Plan, PlanPlace, Season, Title, TitleDetail, TitleFile, TitleRequest, Torrent } from "../api/types.ts";

export function torrent(patch: Partial<Torrent> = {}): Torrent {
  return {
    hash: "a",
    name: "A.Film.2019",
    state: "seeding",
    error: null,
    progress: 1,
    ratio: 1.5,
    uploaded: 15e9,
    size: 10e9,
    seeding_seconds: 30 * 86_400,
    upload_rate: 0,
    added_at: null,
    last_active_at: null,
    trackers: [],
    indexer: null,
    goal_met: true,
    ...patch,
  };
}

export function title(patch: Partial<Title> = {}): Title {
  const size = patch.size ?? 10e9;
  return {
    id: "t",
    kind: "movie",
    name: "A Film",
    year: 2019,
    sort_name: (patch.name ?? "film").toLowerCase(),
    library: { id: "movies", name: "Movies" },
    path: "/mnt/share/movies/A Film (2019)",
    location: "library",
    size,
    sizes: { library_only: size, linked: 0, downloads_only: 0, duplicate: 0 },
    file_count: 1,
    season_count: null,
    resolution: "1080p",
    added_at: "2024-01-01T00:00:00Z",
    watch: {
      state: "never",
      last_viewed_at: null,
      last_viewed_by: null,
      plays: 0,
      episodes_watched: null,
      episodes_total: null,
    },
    torrents: [],
    ratio: null,
    ratio_min: null,
    arr: null,
    requests: [],
    related_id: null,
    has_symlinks: false,
    folders: [],
    cleanup_problem: null,
    ...patch,
  };
}

export function viewed(at: string | null, patch: Partial<Title["watch"]> = {}): Title["watch"] {
  return { ...title().watch, state: at ? "watched" : "never", last_viewed_at: at, ...patch };
}

export function request(by: string, patch: Partial<TitleRequest> = {}): TitleRequest {
  return { by, at: "2026-01-01T00:00:00Z", seasons: null, viewed: null, ...patch };
}

export function episode(season: number | null, number: number, torrents: string[] = [], patch: Partial<Episode> = {}): Episode {
  return {
    file_id: `${season}x${number}`,
    season,
    episodes: [number],
    title: null,
    file_name: `A.Series.${season}x${number}.mkv`,
    size: 1e9,
    location: "linked",
    resolution: "1080p",
    watch: viewed(null),
    torrents,
    ...patch,
  };
}

/** A series with these episodes, and a season for each number among them. */
export function series(episodes: Episode[], patch: Partial<TitleDetail> = {}): TitleDetail {
  const numbers = [...new Set(episodes.map(({ season }) => season))].filter((number) => number !== null);
  const seasons = numbers.map((number): Season => {
    const inside = episodes.filter(({ season }) => season === number);
    return {
      number,
      size: inside.reduce((sum, { size }) => sum + size, 0),
      location: "linked",
      episode_count: inside.length,
      watch: viewed(null),
      ratio_min: null,
      torrent_count: 0,
    };
  });
  return { ...title({ kind: "tv", name: "A Series" }), files: [], downloads: [], episodes, seasons, ...patch };
}

export function file(path: string, patch: Partial<TitleFile> = {}): TitleFile {
  const inLibrary = !path.includes("/DL/");
  return {
    path,
    place: inLibrary ? "library" : "downloads",
    size: 1000,
    file_id: path, // A file of its own, unless the test says otherwise
    links: 1,
    state: inLibrary ? "library_only" : "downloads_only",
    main: true,
    season: null,
    download_id: inLibrary ? null : "d1",
    ...patch,
  };
}

export function place(patch: Partial<PlanPlace> = {}): PlanPlace {
  return { available: true, selected: true, forced: false, reason: null, count: 1, bytes: 0, frees_alone: 0, ...patch };
}

export function plan(places: Partial<Plan["places"]> = {}, patch: Partial<Plan> = {}): Plan {
  return {
    id: "p1",
    expires_at: "2027-01-01T00:10:00Z",
    title_count: 1,
    places: { library: place(), downloads: place(), torrents: place(), arr: place(), ...places },
    freed_bytes: 0,
    files: [],
    folders: [],
    torrents: [],
    shared: [],
    arr: [],
    messages: [],
    blockers: [],
    ...patch,
  };
}
