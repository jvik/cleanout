// A small NAS that only exists in memory, for development and tests. Never part of the build.
import type { Kind, LibraryFolder, TitleRequest, Torrent } from "../api/types.ts";

const DAY = 86_400_000;
const GB = 1e9;

export interface MockFile {
  id: string;
  titleId: string;
  size: number;
  main: boolean;
  season: number | null;
  episodes: number[];
  title: string | null;
  libraryPath: string | null;
  alsoIn: string[]; // Its other names in the library, in the extra folders
  symlink: boolean;
  downloads: { id: string; path: string }[];
  copy: boolean; // In the downloads, with the same content as a file in the library
  namesOutside: number;
}

export interface MockDownload {
  id: string;
  path: string;
  torrents: string[];
}

export interface MockTitle {
  id: string;
  kind: Kind;
  name: string;
  year: number | null;
  library: string | null;
  path: string;
  resolution: string | null;
  added: number | null;
  viewed: Viewed;
  by: string | null;
  plays: number;
  watchedEpisodes: Map<number, number>;
  arr: { app: "radarr" | "sonarr"; monitored: boolean; quality: string | null; ended: boolean | null } | null;
  related: string | null;
  requests: TitleRequest[];
  libraryTorrents: { hash: string; season: number | null }[]; // They seed straight from the library folder
  extraFolders: LibraryFolder[]; // With the same files as `path`
  cleanupProblem: string | null;
}

export interface World {
  libraries: { id: string; name: string; kind: Kind }[];
  titles: Map<string, MockTitle>;
  files: MockFile[];
  downloads: Map<string, MockDownload>;
  torrents: Map<string, Torrent>;
}

/** Days ago, never, or not known to Plex. */
type Viewed = number | "never" | "not_in_plex" | "unknown";

/** Ratio, days seeded, state. */
type TorrentSpec = [ratio: number, days: number, state?: Torrent["state"], tracker?: string | null]; // Null: none

/** Who, days ago, watched by them, and the seasons. */
type RequestSpec = [by: string, days: number, viewed: boolean | null, seasons?: number[]];

interface FilmSpec {
  requests?: RequestSpec[];
  viewed?: Viewed;
  by?: string;
  added?: number;
  res?: string;
  torrents?: TorrentSpec[]; // For a film that is only in the library, they seed from there
  monitored?: boolean | null; // Null: Radarr doesn't have it
  quality?: string;
  related?: string;
  outside?: number;
  symlink?: boolean;
  subtitles?: number;
  twiceIn?: string; // The library that has the same file in one more folder
  cleanupProblem?: string;
}

interface SeasonSpec {
  number: number;
  episodes: number;
  gb: number; // For one episode
  watched?: number;
  in: "library" | "linked" | "copied" | "downloads";
  torrents?: TorrentSpec; // For each torrent. Seeds from the library when the season is only there
  pack?: boolean; // One torrent for the season. Otherwise one for each episode
  alsoSingles?: number; // So many episodes also have a torrent of their own
  double?: boolean; // The last file has two episodes
  outOfTorrents?: number; // The last episodes are only in the library
  sameSize?: boolean; // Every episode has exactly the same size, but they are different files
}

interface SeriesSpec {
  requests?: RequestSpec[];
  titles?: boolean; // False: Plex doesn't know what the episodes are called
  unknown?: number; // So many files without an episode number in the name
  viewed?: Viewed;
  by?: string;
  added?: number;
  ended?: boolean | null;
  monitored?: boolean;
  onePack?: TorrentSpec; // One torrent for everything
  seasons: SeasonSpec[];
}

export const ALL_LIBRARIES: World["libraries"] = [
  { id: "movies", name: "Movies", kind: "movie" },
  { id: "kids", name: "Kids", kind: "movie" },
  { id: "concerts", name: "Concerts", kind: "movie" },
  { id: "uhd", name: "4K, on the archive disk", kind: "movie" },
  { id: "shows", name: "TV Shows", kind: "tv" },
  { id: "tv-kids", name: "TV Kids", kind: "tv" },
  { id: "anime", name: "Anime", kind: "tv" },
  { id: "courses", name: "Courses", kind: "other" },
];

// None of these exist. The last one has no name in Radarr or Sonarr.
const INDEXERS = new Map([
  ["tracker.nordbits.example", "NordBits"],
  ["announce.ferrywave.example", "Ferrywave"],
  ["t.tidebox.example", "Tidebox (API)"],
  ["open.lanternfish.example", "open.lanternfish.example"],
]);
const TRACKERS = [...INDEXERS.keys()];

export class Builder {
  world: World = { libraries: ALL_LIBRARIES, titles: new Map(), files: [], downloads: new Map(), torrents: new Map() };
  private counter = 0;
  private now: number;

  constructor(now: number) {
    this.now = now;
  }

  private id(prefix: string): string {
    this.counter += 1;
    return `${prefix}${this.counter.toString(36).padStart(4, "0")}`;
  }

  private ago(days: number): string {
    return new Date(this.now - days * DAY).toISOString();
  }

  private requests(specs: RequestSpec[] = []): TitleRequest[] {
    return specs.map(([by, days, viewed, seasons]) => ({ by, at: this.ago(days), seasons: seasons ?? null, viewed }));
  }

  private torrent(name: string, size: number, [ratio, days, state = "seeding", tracker]: TorrentSpec): string {
    this.counter += 1;
    const hash = (this.counter * 2_654_435_761).toString(16).padStart(40, "0").slice(-40);
    const host = tracker === undefined ? (TRACKERS[this.counter % TRACKERS.length] ?? "") : tracker;
    const progress = state === "downloading" ? 0.42 : 1;
    this.world.torrents.set(hash, {
      hash,
      name,
      state,
      error: state === "error" ? "Tracker gave an error: unregistered torrent" : null,
      progress,
      ratio,
      uploaded: ratio * size,
      size,
      seeding_seconds: days * 86_400,
      upload_rate: state === "seeding" && ratio > 2 ? 350_000 : 0,
      added_at: this.ago(days + 1),
      last_active_at: state === "stopped" ? this.ago(days / 2) : this.ago(0),
      trackers: host === null ? [] : [host],
      indexer: host === null ? null : (INDEXERS.get(host) ?? host),
      goal_met: progress === 1 && (ratio >= 1 || days >= 14),
    });
    return hash;
  }

  private download(path: string, size: number, torrents: TorrentSpec[]): MockDownload {
    const name = path.slice(path.lastIndexOf("/") + 1);
    const download = { id: this.id("d"), path, torrents: torrents.map((spec) => this.torrent(name, size, spec)) };
    this.world.downloads.set(download.id, download);
    return download;
  }

  private add(file: Partial<MockFile> & Pick<MockFile, "titleId" | "size">): MockFile {
    const full: MockFile = {
      id: this.id("f"),
      main: true,
      season: null,
      episodes: [],
      title: null,
      libraryPath: null,
      alsoIn: [],
      symlink: false,
      downloads: [],
      copy: false,
      namesOutside: 0,
      ...file,
    };
    this.world.files.push(full);
    return full;
  }

  film(
    name: string,
    year: number,
    library: string | null,
    gb: number,
    place: "library" | "linked" | "copied" | "downloads",
    spec: FilmSpec = {},
  ): string {
    const id = this.id("t");
    const resolution = spec.res ?? "1080p";
    const size = Math.round(gb * GB) + this.counter * 7919;
    const label = `${name} (${year})`.replaceAll("/", "-");
    const folder = `/mnt/share/${library}/${label}`;
    const release = `${name.replace(/[^\p{L}\p{N}]+/gu, ".")}.${year}.${resolution}.BluRay.x264-GRP`;
    const libraryPath = library && place !== "downloads" ? `${folder}/${label} Bluray-${resolution}.mkv` : null;
    const downloads =
      place === "library"
        ? []
        : (spec.torrents && spec.torrents.length > 1 && !spec.symlink ? spec.torrents : [null]).map((torrent, index) =>
            this.download(
              `/mnt/share/DL/radarr/${release}${index > 0 ? `.cross${index}` : ""}`,
              size,
              torrent ? [torrent] : (spec.torrents ?? []),
            ),
          );
    const names = downloads.map((download) => ({ id: download.id, path: `${download.path}/${release.toLowerCase()}.mkv` }));
    const extra = spec.twiceIn && `/mnt/share/${spec.twiceIn}/${spec.twiceIn === library ? `${name} ${year}` : label}`;
    if (extra) this.add({ titleId: id, size: 8_214, main: false, libraryPath: `${extra}/movie.nfo` });

    if (place === "copied") {
      this.add({ titleId: id, size, libraryPath });
      this.add({ titleId: id, size, downloads: names, copy: true });
    } else {
      this.add({
        titleId: id,
        size,
        libraryPath,
        alsoIn: extra ? [`${extra}/${label}.mkv`] : [],
        downloads: names,
        symlink: spec.symlink ?? false,
        namesOutside: spec.outside ?? 0,
      });
    }
    for (let index = 0; index < (spec.subtitles ?? 1); index += 1) {
      const file = ["no.srt", "en.srt", "sv.srt", "da.srt"][index] ?? "nfo";
      if (libraryPath) this.add({ titleId: id, size: 61_204 + index * 977, main: false, libraryPath: `${folder}/${label}.${file}` });
    }

    this.world.titles.set(id, {
      id,
      kind: "movie",
      name,
      year,
      library: place === "downloads" ? null : library,
      path: libraryPath ? folder : (downloads[0]?.path ?? folder),
      resolution,
      added: spec.added ?? 400,
      viewed: place === "downloads" ? "not_in_plex" : (spec.viewed ?? "never"),
      by: typeof spec.viewed === "number" ? (spec.by ?? "jo") : null,
      plays: typeof spec.viewed === "number" ? 1 + (this.counter % 3) : 0,
      watchedEpisodes: new Map(),
      arr:
        place === "downloads" || spec.monitored === null
          ? null
          : {
              app: "radarr",
              monitored: spec.monitored ?? true,
              quality: spec.quality ?? `Bluray-${resolution}`,
              ended: null,
            },
      related: spec.related ?? null,
      requests: this.requests(spec.requests),
      libraryTorrents:
        place === "library" ? (spec.torrents ?? []).map((torrent) => ({ hash: this.torrent(label, size, torrent), season: null })) : [],
      extraFolders: extra
        ? [{ path: extra, library: ALL_LIBRARIES.find((other) => other.id === spec.twiceIn) ?? null, app: null, in_plex: true }]
        : [],
      cleanupProblem: spec.cleanupProblem ?? null,
    });
    return id;
  }

  series(name: string, year: number | null, library: string | null, spec: SeriesSpec): string {
    const id = this.id("t");
    const label = year ? `${name} (${year})` : name;
    const folder = `/mnt/share/${library}/${label}`;
    const release = name.replace(/[^\p{L}\p{N}]+/gu, ".");
    const whole = spec.onePack
      ? this.download(
          `/mnt/share/DL/sonarr/${release}.Complete.1080p.WEB-DL-GRP`,
          spec.seasons.reduce((sum, season) => sum + season.episodes * season.gb * GB, 0),
          [spec.onePack],
        )
      : null;

    for (const season of spec.seasons) {
      const tag = `S${String(season.number).padStart(2, "0")}`;
      const seasonFolder = season.number === 0 ? "Specials" : `Season ${String(season.number).padStart(2, "0")}`;
      const pack =
        whole ??
        (season.pack && season.in !== "library"
          ? this.download(
              `/mnt/share/DL/sonarr/${release}.${tag}.1080p.WEB-DL-GRP`,
              season.episodes * season.gb * GB,
              season.torrents ? [season.torrents] : [],
            )
          : null);
      for (let episode = 1; episode <= season.episodes; episode += 1) {
        const episodes = season.double && episode === season.episodes ? [episode, episode + 1] : [episode];
        const code = tag + episodes.map((number) => `E${String(number).padStart(2, "0")}`).join("");
        const title =
          season.in === "downloads" || spec.titles === false
            ? null
            : episodes.map((number) => episodeTitle(season.number, number)).join(" / ");
        const hasDownload = season.in !== "library" && episode <= season.episodes - (season.outOfTorrents ?? 0);
        const size = Math.round(season.gb * GB) + (season.sameSize ? 0 : (episode * 7_368_787) % 90_000_000);
        const libraryPath =
          library && season.in !== "downloads" ? `${folder}/${seasonFolder}/${label} - ${code}${title ? ` - ${title.replaceAll(" / ", " + ")}` : ""}.mkv` : null;
        const names = [];
        if (pack && hasDownload) names.push({ id: pack.id, path: `${pack.path}/${release}.${code}.1080p.WEB-DL-GRP.mkv` });
        if (hasDownload && (!pack || episode <= (season.alsoSingles ?? 0))) {
          const single = this.download(
            `/mnt/share/DL/sonarr/${release}.${code}.1080p.WEB.h264-GRP.mkv`,
            size,
            season.torrents ? [season.torrents] : [],
          );
          names.push({ id: single.id, path: single.path });
        }
        const shared = { titleId: id, size, season: season.number, episodes, title };
        if (season.in === "copied") {
          this.add({ ...shared, libraryPath });
          this.add({ ...shared, title: null, downloads: names, copy: true });
        } else {
          this.add({ ...shared, libraryPath, downloads: names });
        }
      }
    }

    for (let index = 1; index <= (spec.unknown ?? 0); index += 1) {
      const name = `${release}.extra.part.${index}.mkv`;
      const loose = this.download(`/mnt/share/DL/sonarr/${name}`, 0.8 * GB, index === 1 ? [[0.3, 25]] : []);
      const libraryPath = library ? `${folder}/${name}` : null;
      this.add({ titleId: id, size: 0.8 * GB + index * 1e6, libraryPath, downloads: [{ id: loose.id, path: loose.path }] });
    }

    const inLibrary = spec.seasons.some((season) => season.in !== "downloads");
    this.world.titles.set(id, {
      id,
      kind: "tv",
      name,
      year,
      library: inLibrary ? library : null,
      path: inLibrary ? folder : (whole?.path ?? `/mnt/share/DL/sonarr/${release}`),
      resolution: "1080p",
      added: spec.added ?? 700,
      viewed: inLibrary ? (spec.viewed ?? "never") : "not_in_plex",
      by: typeof spec.viewed === "number" ? (spec.by ?? "jo") : null,
      plays: spec.seasons.reduce((sum, season) => sum + (season.watched ?? 0), 0),
      watchedEpisodes: new Map(spec.seasons.map((season) => [season.number, season.watched ?? 0])),
      arr: inLibrary
        ? { app: "sonarr", monitored: spec.monitored ?? true, quality: "WEBDL-1080p", ended: spec.ended ?? null }
        : null,
      related: null,
      requests: this.requests(spec.requests),
      libraryTorrents: spec.seasons.flatMap((season) =>
        season.in === "library" && season.torrents
          ? [{ hash: this.torrent(`${label} season ${season.number}`, season.episodes * season.gb * GB, season.torrents), season: season.number }]
          : [],
      ),
      extraFolders: [],
      cleanupProblem: null,
    });
    return id;
  }

  other(name: string, gb: number, library: string | null, torrents: TorrentSpec[] = [], added = 200): string {
    const id = this.id("t");
    const size = Math.round(gb * GB) + this.counter * 7919;
    const path = library ? `/mnt/share/${library}/${name}` : `/mnt/share/DL/${name}`;
    const download = library ? null : this.download(path, size, torrents);
    for (let part = 1; part <= 3; part += 1) {
      const file = `${path}/Part ${part}.${library ? "mp4" : "bin"}`;
      this.add({
        titleId: id,
        size: Math.round(size / 3) + part,
        libraryPath: library ? file : null,
        downloads: download ? [{ id: download.id, path: file }] : [],
      });
    }
    this.world.titles.set(id, {
      id,
      kind: "other",
      name,
      year: null,
      library,
      path,
      resolution: null,
      added,
      viewed: "not_in_plex",
      by: null,
      plays: 0,
      watchedEpisodes: new Map(),
      arr: null,
      related: null,
      requests: [],
      libraryTorrents: [],
      extraFolders: [],
      cleanupProblem: null,
    });
    return id;
  }

  /** One torrent with several films in it, of which some are in the library. */
  trilogy(names: [string, number][], inLibrary: number): void {
    const path = "/mnt/share/DL/radarr/The.Lantern.Trilogy.2001-2007.1080p.BluRay-GRP";
    const download = this.download(path, 31 * GB, [[0.64, 9]]);
    names.forEach(([name, year], index) => {
      if (index < inLibrary) {
        const id = this.film(name, year, "movies", 9 + index, "library", { viewed: 500 + index * 30, added: 900 });
        const main = this.world.files.find((file) => file.titleId === id && file.main);
        main?.downloads.push({ id: download.id, path: `${path}/${name.replaceAll(" ", ".")}.${year}.mkv` });
      } else {
        const id = this.film(name, year, "movies", 9 + index, "downloads", { added: 900 });
        const main = this.world.files.find((file) => file.titleId === id && file.main);
        for (const name of main?.downloads ?? []) this.world.downloads.delete(name.id);
        if (main) main.downloads = [{ id: download.id, path: `${path}/${name.replaceAll(" ", ".")}.${year}.mkv` }];
        const title = this.world.titles.get(id);
        if (title) title.path = path;
      }
    });
  }
}

const EPISODE_TITLES = ["Arrivals", "The Wrong Key", "A Quiet Word", "Low Water", "What Was Left in the Car", "Two Chairs", "Northbound", "The Inventory", "No Forwarding Address", "Long Shadows", "Half the Truth", "Homecoming"];

function episodeTitle(season: number, episode: number): string {
  return EPISODE_TITLES[(season * 5 + episode * 7) % EPISODE_TITLES.length] ?? "";
}

export function buildWorld(now: number): Builder {
  const b = new Builder(now);

  b.film("The Cartographer's Last Winter", 2019, "uhd", 84.2, "linked", { res: "2160p", viewed: 610, torrents: [[2.31, 410], [0.88, 390]], added: 640, subtitles: 4 });
  b.film("Harbour Lights", 2021, "uhd", 71.9, "linked", { res: "2160p", viewed: 42, by: "maren", torrents: [[0.21, 2], [0.04, 1]], added: 44, requests: [["maren", 45, true]] });
  b.film("Meridian", 2014, "movies", 58.4, "copied", { res: "2160p", viewed: 980, torrents: [[1.12, 800]], added: 1000 });
  const glass = b.film("A Room Made of Glass", 2016, "movies", 48.7, "linked", { res: "2160p", viewed: 130, torrents: [[0.92, 31]], added: 131 });
  b.film("A Room Made of Glass", 2016, null, 14.1, "downloads", { torrents: [[3.4, 1200]], related: glass, added: 1300 });
  b.film("Nine Crossings", 2018, "movies", 42.3, "linked", {
    viewed: 365,
    added: 1100,
    torrents: [
      [4.2, 900], [2.8, 820], [1.9, 700], [1.4, 650], [0.8, 400], [0.6, 300],
      [0.31, 12], [0.12, 6, "stopped"], [0, 3, "error", "tracker.gone.example"],
    ],
  });
  b.film("Salt and Iron", 2009, "movies", 38.9, "library", { viewed: "never", added: 1500, requests: [["yuki", 1510, false]] });
  b.film(
    "The Extraordinarily Long and Mostly True Account of Professor Aldous Wetherby-Finch and the Expedition That Never Quite Arrived",
    2012, "movies", 33.1, "linked", { viewed: "never", torrents: [[1.7, 1400]], added: 1400 },
  );
  b.film("東京の静かな夜", 2017, "movies", 29.8, "linked", { viewed: 75, by: "yuki", torrents: [[5.61, 760, "seeding", TRACKERS[0]], [2.2, 700, "seeding", TRACKERS[1]], [1.05, 320, "seeding", TRACKERS[2]]], added: 800 });
  b.film("Blåbærskogen", 2020, "movies", 27.5, "library", { viewed: 20, by: "maren", added: 300, requests: [["yuki", 290, false], ["maren", 302, true]], torrents: [[1.84, 290], [0.37, 12]] });
  b.film('"Heroes" & Other Lies: 100% True?', 2011, "movies", 26.2, "copied", { viewed: "never", torrents: [[0.44, 8]], added: 9, requests: [["Bestefar & Bestemor (TV-stua)", 10, null]] });
  b.film("Concerto for an Empty Hall", 2015, "concerts", 24.9, "library", { viewed: 1300, added: 1400, monitored: null });
  b.film("Live at the Old Foundry", 2022, "concerts", 22.0, "linked", { viewed: "never", torrents: [[0.05, 1, "downloading"]], added: 1, monitored: null });
  b.film("The Paper Kite", 2013, "kids", 19.7, "linked", { viewed: 3, by: "maren", torrents: [[1.01, 20], [0.6, 19]], added: 2000 });
  b.film("Otter and Crow", 2018, "kids", 17.4, "library", { viewed: 1, by: "maren", added: 1900 });
  b.film("The Clockmaker's Dog", 2019, "kids", 15.3, "linked", { viewed: 240, by: "maren", torrents: [[0.7, 13, "stopped"]], added: 260 });
  b.film("Low Tide", 2010, "movies", 14.8, "linked", { viewed: 700, added: 1700 });
  b.film("Under Another Name", 2008, "movies", 13.6, "linked", { viewed: "never", torrents: [[1.3, 500]], outside: 1, added: 1700 });
  b.film("Signal Fires", 2005, "movies", 12.9, "linked", { viewed: 90, torrents: [[2.2, 600]], symlink: true, added: 1600 });
  b.trilogy([["The Lantern", 2001], ["The Lantern Returns", 2004], ["The Lantern at Rest", 2007]], 2);
  b.film("Quiet Engines", 2003, "movies", 11.2, "library", { viewed: "never", added: 30, monitored: false });
  b.film("Fjellet", 1997, "movies", 10.8, "library", { viewed: 410, added: 2100, res: "720p", monitored: false });
  b.film("Dust on the Lens", 1999, "movies", 9.9, "linked", { viewed: 1900, torrents: [[8.15, 1800], [3.3, 1100]], added: 2000 });
  b.film("Interval", 2023, null, 9.1, "downloads", { torrents: [[0.0, 0, "downloading"]], added: 0 });
  b.film("Second Harvest", 2002, null, 8.3, "downloads", { torrents: [[1.9, 340, "seeding", null]], added: 345 });
  b.film("Carbon Copy", 2006, null, 7.9, "downloads", { added: 700 });
  b.film("The Ferryman's Ledger", 1994, "movies", 7.4, "library", { viewed: 15, added: 2300, res: "720p" });
  b.film("Small Hours", 1988, "movies", 6.1, "library", { viewed: 2400, added: 2400, res: "576p", monitored: null });
  b.film("Orchard Street", 1976, "movies", 4.2, "linked", { viewed: "not_in_plex", torrents: [[0.9, 60, "stopped"]], added: 80, res: "720p" });
  b.film("Snow Line", 2024, "uhd", 63.5, "linked", { res: "2160p", viewed: "never", torrents: [[0.34, 5]], added: 6, requests: [["maren", 6, false], ["yuki", 7, false]] });
  b.film("The Weight of Water Lilies", 2021, "movies", 21.1, "library", { viewed: 55, by: "yuki", added: 420 });
  b.film("Night Ferry", 1991, "movies", 3.1, "library", { viewed: 800, added: 2500, res: "480p" });
  b.film("Pinocchio's Workshop", 2000, "kids", 2.2, "library", { viewed: "never", added: 2500, res: "480p" });

  const all = (seasons: number, season: Omit<SeasonSpec, "number">): SeasonSpec[] =>
    Array.from({ length: seasons }, (_, index) => ({ ...season, number: index + 1 }));

  b.series("The Long Watch", 2004, "shows", {
    viewed: 220, ended: true, added: 2600, requests: [["yuki", 200, false, [11, 12]], ["maren", 420, true, [9]]],
    seasons: [
      { number: 0, episodes: 3, gb: 1.1, in: "library" },
      ...all(12, { episodes: 10, gb: 2.6, in: "library", watched: 10 }).map((season): SeasonSpec =>
        season.number > 8
          ? { ...season, in: "linked", pack: true, torrents: [season.number / 6, season.number * 20], watched: season.number === 9 ? 4 : 0 }
          : season,
      ),
    ],
  });
  b.series("Daily Dispatch", 2022, "shows", {
    viewed: 2, ended: false, added: 300, requests: [["maren", 301, true]],
    seasons: all(4, { episodes: 20, gb: 1.3, in: "linked", torrents: [0.7, 40], watched: 12 }),
  });
  b.series("Copper Valley", 2015, "shows", {
    viewed: 380, ended: true, added: 1200, requests: [["yuki", 1190, false]],
    seasons: [
      { number: 1, episodes: 8, gb: 3.2, in: "linked", pack: true, torrents: [1.8, 900], watched: 8 },
      { number: 2, episodes: 8, gb: 3.1, in: "linked", torrents: [0.4, 10], watched: 8, sameSize: true },
      { number: 3, episodes: 8, gb: 3.4, in: "linked", pack: true, alsoSingles: 3, torrents: [0.6, 11], watched: 2 },
      { number: 4, episodes: 6, gb: 3.3, in: "linked", pack: true, alsoSingles: 2, outOfTorrents: 1, double: true, torrents: [0.9, 12] },
    ],
  });
  b.series("Norrland", 2018, "shows", {
    viewed: 30, by: "maren", ended: true, added: 1400,
    onePack: [1.2, 900],
    seasons: all(3, { episodes: 8, gb: 4.1, in: "linked", watched: 8 }),
  });
  b.series("Glasshouse", 2020, "shows", { ended: true, added: 1000, seasons: all(2, { episodes: 10, gb: 5.5, in: "library", torrents: [0.9, 500] }) });
  b.series("The Understudies", 2011, "shows", {
    viewed: 1500, ended: true, added: 2000, titles: false, unknown: 3,
    seasons: all(5, { episodes: 22, gb: 0.9, in: "library", watched: 22 }),
  });
  b.series("Ordinary Rivers", 2023, "shows", {
    viewed: 8, ended: false, added: 90,
    seasons: [{ number: 1, episodes: 6, gb: 6.2, in: "copied", pack: true, torrents: [1.5, 80], watched: 6 }],
  });
  b.series("風の記録", 2016, "anime", { viewed: 95, by: "yuki", ended: true, added: 1100, seasons: all(2, { episodes: 24, gb: 1.4, in: "linked", pack: true, torrents: [3.3, 1000], watched: 24 }) });
  b.series("Moth Season", 2019, "anime", { ended: false, monitored: false, added: 800, requests: [["yuki", 810, null]], seasons: all(1, { episodes: 12, gb: 1.2, in: "library" }) });
  b.series("Tugboat Tales", 2008, "tv-kids", { viewed: 1, by: "maren", ended: true, added: 1800, seasons: all(6, { episodes: 26, gb: 0.35, in: "library", watched: 21 }) });
  b.series("The Hedgehog Post", 2017, "tv-kids", { viewed: 500, by: "maren", ended: true, added: 1500, seasons: all(2, { episodes: 13, gb: 0.5, in: "linked", torrents: [1.1, 400], watched: 13 }) });
  b.series("Backwater", null, null, {
    added: 60,
    seasons: [
      { number: 1, episodes: 8, gb: 2.1, in: "downloads", pack: true, torrents: [0.5, 30] },
      { number: 2, episodes: 3, gb: 2.2, in: "downloads", torrents: [0.2, 4] },
    ],
  });
  b.series("Old Coast Road", 2001, "shows", { viewed: 2100, ended: true, added: 2500, seasons: all(3, { episodes: 10, gb: 0.7, in: "library", watched: 10 }) });

  b.other("Woodworking for beginners", 12.4, "courses", [], 500);
  b.other("Introduction to Norwegian (audio and video)", 6.7, "courses", [], 900);
  b.other("Fedora-Workstation-Live-44-1.1.x86_64", 2.9, null, [[24.7, 200]], 201);
  b.other("Collected.Field.Recordings.FLAC", 4.4, null, [[0.8, 100, "stopped"]], 120);
  b.other("Photos from the old phone", 9.8, null, [], 1100);
  b.other("open-map-tiles-europe", 88.1, null, [[0.02, 1]], 2);

  b.film("The Lighthouse Twins", 2019, "kids", 30.6, "linked", { viewed: 33, by: "maren", torrents: [[1.4, 500]], added: 520, twiceIn: "kids" });
  b.film("Borrowed Time", 2012, "movies", 25.8, "library", { viewed: 12, added: 900, twiceIn: "kids" });
  b.film("Two of a Kind", 1998, "movies", 23.4, "library", {
    viewed: "never", added: 1000, twiceIn: "kids",
    cleanupProblem: "“Two of a Kind (1998) Bluray-2160p.mkv” is only in “/mnt/share/kids/Two of a Kind (1998)”, and not in the folder that would stay.",
  });
  return b;
}

const ADJECTIVES = ["Silent", "Broken", "Golden", "Distant", "Hidden", "Last", "Crooked", "Blue", "Winter", "Hollow", "Second", "Burning"];
const NOUNS = ["River", "Garden", "Signal", "Harbour", "Empire", "Letter", "Mountain", "Station", "Mirror", "Orchard", "Witness", "Voyage"];

/** The same numbers every time. */
function createRandom() {
  let seed = 42;
  const random = () => {
    seed = (seed * 1_103_515_245 + 12_345) % 2_147_483_648;
    return seed / 2_147_483_648;
  };
  const pick = <T,>(items: T[]): T => items[Math.floor(random() * items.length)] as T;
  return { random, pick };
}

/** One series that is as long as they come. */
export function addHuge(b: Builder): void {
  const seasons = Array.from({ length: 30 }, (_, index): SeasonSpec => ({
    number: index + 1,
    episodes: index < 10 ? 24 : 23,
    gb: 1.1,
    watched: index < 20 ? 23 : 0,
    in: index % 3 === 0 ? "library" : "linked",
    pack: index % 3 === 1,
    alsoSingles: index % 3 === 1 ? 5 : 0,
    torrents: index % 3 === 0 ? undefined : [0.3 + index / 10, 5 + index * 4],
  }));
  b.series("The Everlasting Street", 1995, "shows", { viewed: 12, ended: false, added: 2500, seasons });
}

/** Generated films and series. About as many are linked as are only in the library. */
export function addMany(b: Builder, amount: number): void {
  const { random, pick } = createRandom();
  const torrent = (): TorrentSpec => [random() * 3, Math.floor(random() * 300), pick(["seeding", "seeding", "stopped"] as const)];
  for (let index = 0; index < amount; index += 1) {
    const place = pick(["library", "library", "library", "library", "linked", "linked", "linked", "linked", "copied", "downloads"] as const);
    const seeds = place === "library" ? random() < 0.05 : random() < 0.9;
    b.film(`${pick(ADJECTIVES)} ${pick(NOUNS)} ${index + 1}`, 1970 + Math.floor(random() * 57), pick(["movies", "kids", "uhd"]), 1 + random() ** 3 * 80, place, {
      res: pick(["2160p", "1080p", "1080p", "720p"]),
      viewed: random() < 0.3 ? "never" : Math.floor(random() * 2000),
      by: pick(["jo", "maren", "yuki"]),
      added: Math.floor(random() * 2500),
      torrents: seeds ? Array.from({ length: pick([1, 1, 2, 3]) }, torrent) : [],
      monitored: random() < 0.8,
    });
    if (index % 8 === 0) {
      const from = pick(["library", "linked"] as const);
      b.series(`The ${pick(NOUNS)} ${pick(NOUNS)} ${index + 1}`, 1990 + Math.floor(random() * 37), pick(["shows", "tv-kids", "anime"]), {
        viewed: random() < 0.3 ? "never" : Math.floor(random() * 2000),
        ended: random() < 0.6,
        added: Math.floor(random() * 2500),
        seasons: [{ number: 1, episodes: 10, gb: 0.5 + random() * 3, in: from, pack: true, torrents: from === "linked" ? torrent() : undefined, watched: Math.floor(random() * 11) }],
      });
    }
  }
}

/** Generated books and records, which only are in the downloads. */
export function addOthers(b: Builder, amount: number): void {
  const { random, pick } = createRandom();
  for (let index = 0; index < amount; index += 1) {
    const isBook = random() < 0.6;
    const name = `${pick(ADJECTIVES)} ${pick(NOUNS)} - The ${pick(ADJECTIVES)} ${pick(NOUNS)} ${index + 1} (${1960 + Math.floor(random() * 67)})`;
    const torrents: TorrentSpec[] = random() < 0.9 ? [[random() * 4, Math.floor(random() * 900), pick(["seeding", "seeding", "seeding", "stopped"] as const)]] : [];
    b.other(`${name} [${isBook ? "EPUB" : "FLAC"}]`, isBook ? 0.002 + random() * 0.06 : 0.2 + random() * 1.4, null, torrents, Math.floor(random() * 2500));
  }
}
