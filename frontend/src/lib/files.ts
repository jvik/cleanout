import type { Download, Location, TitleDetail, TitleFile, Torrent } from "../api/types.ts";

/** One file on the disk with all the names we know for it. */
export interface FileEntry {
  key: string;
  size: number;
  season: number | null;
  main: boolean;
  names: TitleFile[]; // Library names first
  namesElsewhere: number; // Names we don't have here. Deleting ours frees nothing
  location: Location; // "copied": it is the copy in the downloads, and the one in the library has its own entry
  symlink: "ok" | "broken" | null;
}

export function fileName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

export function folderOf(path: string): string {
  return path.slice(0, path.lastIndexOf("/") + 1);
}

export function groupNames(files: TitleFile[]): FileEntry[] {
  // A broken symlink leads to no file, so it can't share one either.
  const groups = Map.groupBy(files, (file) => (file.state === "broken_symlink" ? file.path : file.file_id));
  return [...groups].map(([key, names]) => makeEntry(key, names));
}

function makeEntry(key: string, names: TitleFile[]): FileEntry {
  const ordered = [...names].sort((a, b) => Number(b.place === "library") - Number(a.place === "library"));
  const isSymlink = (file: TitleFile) => file.state === "symlink" || file.state === "broken_symlink";
  const real = names.filter((file) => !isSymlink(file));
  const first = ordered[0] as TitleFile;
  return {
    key,
    size: (real[0] ?? first).size,
    season: first.season,
    main: first.main,
    names: ordered,
    namesElsewhere: Math.max(0, ...real.map((file) => file.links - real.length)),
    location: entryLocation(names),
    symlink: names.some((file) => file.state === "broken_symlink") ? "broken" : names.some(isSymlink) ? "ok" : null,
  };
}

function entryLocation(names: TitleFile[]): Location {
  const inDownloads = names.some((file) => file.place === "downloads");
  if (names.some((file) => file.place === "library")) return inDownloads ? "linked" : "library";
  return names.some((file) => file.state === "copy") ? "copied" : "downloads";
}

/** Torrents that seed straight from a library folder aren't in any download. */
export function torrentsOutsideDownloads({ torrents, downloads }: Pick<TitleDetail, "torrents" | "downloads">): Torrent[] {
  const inDownloads = new Set(downloads.flatMap((download) => download.torrents));
  return torrents.filter((torrent) => !inDownloads.has(torrent.hash));
}

/** A download with the torrents that use it, in the season it belongs to. */
export interface DownloadEntry {
  download: Download;
  torrents: Torrent[];
}

export interface SeasonContent {
  number: number | null; // Null: covers several seasons, or none
  downloads: DownloadEntry[];
  files: FileEntry[];
}

/**
 * Puts downloads and files under their season. A season pack and twenty single episodes look the same here.
 * A download with files from more than one season goes under null.
 */
export function bySeason(detail: TitleDetail): Map<number | null, SeasonContent> {
  const content = new Map<number | null, SeasonContent>();
  const at = (number: number | null) => {
    const found = content.get(number) ?? { number, downloads: [], files: [] };
    content.set(number, found);
    return found;
  };

  const seasonsIn = new Map<string, Set<number>>();
  for (const file of detail.files) {
    if (file.download_id === null || file.season === null) continue;
    const seasons = seasonsIn.get(file.download_id) ?? new Set();
    seasonsIn.set(file.download_id, seasons.add(file.season));
  }
  const torrents = new Map(detail.torrents.map((torrent) => [torrent.hash, torrent]));
  for (const download of detail.downloads) {
    const seasons = [...(seasonsIn.get(download.id) ?? [])];
    at(seasons.length === 1 ? (seasons[0] ?? null) : null).downloads.push({
      download,
      torrents: download.torrents.map((hash) => torrents.get(hash)).filter((torrent) => torrent !== undefined),
    });
  }
  for (const entry of groupNames(detail.files)) at(entry.season).files.push(entry);

  for (const season of content.values()) {
    season.downloads.sort((a, b) => a.download.path.localeCompare(b.download.path, "en", { numeric: true }));
    season.files.sort(
      (a, b) =>
        Number(b.main) - Number(a.main) ||
        nameOf(a).localeCompare(nameOf(b), "en", { numeric: true, sensitivity: "base" }),
    );
  }
  return content;
}

function nameOf(entry: FileEntry): string {
  return fileName(entry.names[0]?.path ?? "");
}
