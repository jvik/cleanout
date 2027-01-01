import type {
  Download,
  Episode,
  Location,
  Place,
  Plan,
  PlanMessage,
  PlanPlace,
  PlanRequest,
  PlanTorrent,
  Season,
  Title,
  TitleDetail,
  TitleFile,
  Torrent,
  Watch,
} from "../api/types.ts";
import type { MockFile, MockTitle, World } from "./fixture.ts";

const DAY = 86_400_000;
const sum = (numbers: number[]) => numbers.reduce((total, number) => total + number, 0);

function index(world: World): Map<string, MockFile[]> {
  return Map.groupBy(world.files, (file) => file.titleId);
}

function locationOf(files: MockFile[]): Location {
  const main = files.some((file) => file.main) ? files.filter((file) => file.main) : files;
  const library = main.filter((file) => file.libraryPath);
  if (library.length === 0) return "downloads";
  if (main.some((file) => file.copy)) return "copied";
  const linked = library.filter((file) => file.downloads.length > 0).length;
  return linked === 0 ? "library" : linked === library.length ? "linked" : "partial";
}

function torrentsOf(world: World, files: MockFile[]): Torrent[] {
  const downloads = new Set(files.flatMap((file) => file.downloads.map((name) => name.id)));
  const hashes = new Set([...downloads].flatMap((id) => world.downloads.get(id)?.torrents ?? []));
  for (const hash of libraryTorrentsOf(world, files)) hashes.add(hash);
  return [...hashes].map((hash) => world.torrents.get(hash)).filter((torrent) => torrent !== undefined);
}

/** Those that seed straight from the library, from any of these files. */
function libraryTorrentsOf(world: World, files: MockFile[]): string[] {
  const inLibrary = files.filter((file) => file.libraryPath);
  return [...new Set(inLibrary.map((file) => file.titleId))]
    .flatMap((id) => world.titles.get(id)?.libraryTorrents ?? [])
    .filter(({ season }) => season === null || inLibrary.some((file) => file.season === season))
    .map(({ hash }) => hash);
}

function watchOf(title: MockTitle, now: number, episodes: number | null, watched: number | null): Watch {
  const empty = { last_viewed_at: null, last_viewed_by: null, plays: 0, episodes_watched: null, episodes_total: null };
  if (title.viewed === "not_in_plex" || title.viewed === "unknown") return { ...empty, state: title.viewed };
  const counts = { episodes_watched: watched, episodes_total: episodes };
  if (title.viewed === "never" || watched === 0) return { ...empty, ...counts, state: "never" };
  return {
    state: watched !== null && episodes !== null && watched < episodes ? "partial" : "watched",
    last_viewed_at: new Date(now - title.viewed * DAY - 3 * 3_600_000).toISOString(),
    last_viewed_by: title.by,
    plays: title.plays,
    ...counts,
  };
}

function deriveTitle(world: World, title: MockTitle, files: MockFile[], now: number): Title {
  const torrents = torrentsOf(world, files);
  const only = (test: (file: MockFile) => boolean) => sum(files.filter(test).map((file) => file.size));
  const sizes = {
    library_only: only((file) => file.libraryPath !== null && file.downloads.length === 0),
    linked: only((file) => file.libraryPath !== null && file.downloads.length > 0),
    downloads_only: only((file) => file.libraryPath === null),
    duplicate: only((file) => file.copy),
  };
  const seasons = new Set(files.map((file) => file.season).filter((season) => season !== null));
  const main = files.filter((file) => file.main && !file.copy);
  const library = world.libraries.find((candidate) => candidate.id === title.library);
  const shown = library && files.some((file) => file.libraryPath) ? { id: library.id, name: library.name } : null;
  const noPlex = title.viewed === "unknown";
  const extra = title.extraFolders.map((folder) => ({ ...folder, in_plex: noPlex ? null : folder.in_plex }));
  const stays = { path: title.path, library: shown, app: title.arr?.app ?? null, in_plex: noPlex ? null : !extra.some((folder) => folder.in_plex) };
  return {
    id: title.id,
    kind: title.kind,
    name: title.name,
    year: title.year,
    sort_name: title.name.toLowerCase().replace(/^(the|a|an) /, ""),
    library: shown,
    path: title.path,
    location: locationOf(files),
    size: sizes.library_only + sizes.linked + sizes.downloads_only,
    sizes,
    file_count: files.length,
    season_count: title.kind === "tv" ? seasons.size : null,
    resolution: title.resolution,
    added_at: title.added === null ? null : new Date(now - title.added * DAY).toISOString(),
    watch: watchOf(
      title,
      now,
      title.kind === "tv" ? sum(main.map(episodesIn)) : null,
      title.kind === "tv" ? sum([...title.watchedEpisodes.values()]) : null,
    ),
    torrents,
    ratio: torrents.length ? sum(torrents.map((t) => t.uploaded)) / sum(torrents.map((t) => t.size)) : null,
    ratio_min: torrents.length ? Math.min(...torrents.map((t) => t.ratio)) : null,
    arr: title.arr,
    requests: title.requests,
    related_id: title.related !== null && world.titles.has(title.related) ? title.related : null,
    has_symlinks: files.some((file) => file.symlink),
    folders: extra.length > 0 ? [stays, ...extra] : [],
    cleanup_problem: title.cleanupProblem,
  };
}

export function deriveTitles(world: World, now: number): Title[] {
  const files = index(world);
  return [...world.titles.values()].map((title) => deriveTitle(world, title, files.get(title.id) ?? [], now));
}

export function deriveDetail(world: World, id: string, now: number): TitleDetail | null {
  const title = world.titles.get(id);
  if (!title) return null;
  const files = world.files.filter((file) => file.titleId === id);
  return {
    ...deriveTitle(world, title, files, now),
    files: files.flatMap(namesOf),
    episodes: title.kind === "tv" ? deriveEpisodes(world, title, files, now) : [],
    seasons: title.kind === "tv" ? deriveSeasons(world, title, files, now) : [],
    downloads: deriveDownloads(world, id, files),
  };
}

const inLibrary = (file: MockFile): string[] => (file.libraryPath ? [file.libraryPath, ...file.alsoIn] : []);

function namesOf(file: MockFile): TitleFile[] {
  const links = (file.symlink ? 0 : inLibrary(file).length) + file.downloads.length + file.namesOutside;
  const shared = { size: file.size, file_id: file.id, main: file.main, season: file.season };
  const names: TitleFile[] = [];
  for (const path of inLibrary(file)) {
    const state = file.symlink ? "symlink" : file.downloads.length > 0 ? "linked" : "library_only";
    names.push({ ...shared, path, place: "library", links: file.symlink ? 1 : links, state, download_id: null });
  }
  for (const { id, path } of file.downloads) {
    const state = file.copy ? "copy" : file.libraryPath ? "linked" : "downloads_only";
    names.push({ ...shared, path, place: "downloads", links, state, download_id: id });
  }
  return names;
}

/** A file without a number in its name is one episode. */
const episodesIn = (file: MockFile) => file.episodes.length || 1;

function deriveEpisodes(world: World, title: MockTitle, files: MockFile[], now: number): Episode[] {
  const order = (file: MockFile) => (file.season ?? 1000) * 1000 + (file.episodes[0] ?? 999);
  const isCopied = (file: MockFile) =>
    file.copy || files.some((other) => other.copy && other.season === file.season && other.episodes[0] === file.episodes[0]);
  return files
    .filter((file) => file.main)
    .sort((a, b) => order(a) - order(b))
    .map((file) => {
      const watched = file.season !== null && (file.episodes[0] ?? 0) <= (title.watchedEpisodes.get(file.season) ?? 0);
      // Plex has no idea of the one in the downloads.
      const watch = watchOf(file.copy ? { ...title, viewed: "not_in_plex" } : title, now, 1, Number(watched));
      const path = file.libraryPath ?? file.downloads[0]?.path ?? "";
      return {
        file_id: file.id,
        season: file.season,
        episodes: file.episodes,
        title: file.title,
        file_name: path.slice(path.lastIndexOf("/") + 1),
        size: file.size,
        location: isCopied(file) ? "copied" : !file.libraryPath ? "downloads" : file.downloads.length > 0 ? "linked" : "library",
        resolution: title.resolution,
        watch: { ...watch, plays: Number(watch.plays > 0), episodes_watched: null, episodes_total: null },
        torrents: torrentsOf(world, [file]).map((torrent) => torrent.hash),
      };
    });
}

function deriveSeasons(world: World, title: MockTitle, files: MockFile[], now: number): Season[] {
  const seasons = Map.groupBy(files, (file) => file.season);
  return [...seasons.entries()]
    .filter((entry): entry is [number, MockFile[]] => entry[0] !== null)
    .sort(([a], [b]) => a - b)
    .map(([number, inSeason]) => {
      const torrents = torrentsOf(world, inSeason);
      const episodes = sum(inSeason.filter((file) => file.main && !file.copy).map(episodesIn));
      return {
        number,
        size: sum(inSeason.map((file) => file.size)),
        location: locationOf(inSeason),
        episode_count: episodes,
        watch: watchOf(title, now, episodes, title.watchedEpisodes.get(number) ?? 0),
        ratio_min: torrents.length ? Math.min(...torrents.map((t) => t.ratio)) : null,
        torrent_count: torrents.length,
      };
    });
}

function deriveDownloads(world: World, titleId: string, files: MockFile[]): Download[] {
  const ids = new Set(files.flatMap((file) => file.downloads.map((name) => name.id)));
  return [...ids].map((id) => {
    const inside = world.files.filter((file) => file.downloads.some((name) => name.id === id));
    const others = new Set(inside.map((file) => file.titleId).filter((other) => other !== titleId));
    const download = world.downloads.get(id);
    return {
      id,
      path: download?.path ?? "",
      size: sum(inside.map((file) => file.size)),
      linked_size: sum(inside.filter((file) => file.libraryPath).map((file) => file.size)),
      torrents: download?.torrents ?? [],
      shared_with: [...others].map((other) => ({ id: other, name: world.titles.get(other)?.name ?? "" })),
    };
  });
}

/** What a plan would delete, so that the imitation can carry it out as well. */
export interface PlannedWork {
  plan: Plan;
  downloads: string[];
  torrents: string[];
  arrTitles: string[];
}

export interface PlanOptions {
  torrentsDown: boolean;
  radarrDown: boolean;
  shareAway: boolean;
}

export function makePlan(world: World, request: PlanRequest, options: PlanOptions, id: string, now: number): PlannedWork {
  if (request.only_duplicates) return makeCleanup(world, request, options, id, now);
  const chosen = new Map(request.items.map((item) => [item.id, item.seasons]));
  const selected = world.files.filter((file) => {
    const seasons = chosen.get(file.titleId);
    return seasons !== undefined && (seasons === null || (file.season !== null && seasons.includes(file.season)));
  });
  const isSelected = new Set(selected);
  const byDownload = new Map<string, MockFile[]>();
  for (const file of world.files) {
    for (const { id: download } of file.downloads) byDownload.set(download, [...(byDownload.get(download) ?? []), file]);
  }

  const attached = [...new Set(selected.flatMap((file) => file.downloads.map((name) => name.id)))];
  const isShared = (download: string) => (byDownload.get(download) ?? []).some((file) => !isSelected.has(file));
  const taken = attached.filter((download) => request.include_shared || !isShared(download));
  const downloadTorrents = [...new Set(taken.flatMap((download) => world.downloads.get(download)?.torrents ?? []))];
  const libraryFiles = selected.filter((file) => file.libraryPath);
  const libraryTorrents = libraryTorrentsOf(world, libraryFiles);
  const allTorrents = [...downloadTorrents, ...libraryTorrents];
  const downloadFiles = [...new Set(taken.flatMap((download) => byDownload.get(download) ?? []))];
  const arrTitles = request.items.map((item) => item.id).filter((title) => world.titles.get(title)?.arr);

  const wants = (place: Place) => request.places.includes(place);
  const hasDownloads = downloadFiles.length > 0;
  const arrDown = options.radarrDown && arrTitles.some((title) => world.titles.get(title)?.arr?.app === "radarr");
  const canArr = arrTitles.length > 0 && !arrDown;
  const downloadsOn = wants("downloads") && hasDownloads;
  // Without the download, they would point to nothing. Nobody has chosen to delete the rest of the library.
  const symlinks = downloadsOn ? libraryFiles.filter((file) => file.symlink && file.downloads.some(({ id }) => taken.includes(id))) : [];
  const onlySymlinks = symlinks.length > 0 && !wants("library");
  const fromLibrary = onlySymlinks ? symlinks : wants("library") ? libraryFiles : [];
  const libraryOn = fromLibrary.length > 0;
  const withTheirFiles = [...(downloadsOn ? downloadTorrents : []), ...(libraryOn && !onlySymlinks ? libraryTorrents : [])];
  const torrentsForced = withTheirFiles.length > 0 && !wants("torrents");
  const takenTorrents = wants("torrents") ? allTorrents : withTheirFiles;
  const torrentsOn = takenTorrents.length > 0;
  const forcedBy =
    downloadsOn && downloadTorrents.length > 0
      ? "A torrent whose files are gone is an error forever, so it is removed too."
      : `"${world.torrents.get(libraryTorrents[0] ?? "")?.name}" seeds straight from the library.`;
  const arrOn = wants("arr") && canArr;

  const frees = (file: MockFile, library: boolean, downloads: boolean) =>
    file.namesOutside === 0 &&
    (library ? isSelected.has(file) || !file.libraryPath : !file.libraryPath || file.symlink) &&
    (downloads ? file.downloads.every((name) => taken.includes(name.id)) : file.downloads.length === 0);
  const freedBy = (library: boolean, downloads: boolean) =>
    sum(
      [...new Set([...(library ? libraryFiles : []), ...(downloads ? downloadFiles : [])])]
        .filter((file) => frees(file, library, downloads))
        .map((file) => file.size),
    );

  const down = "Transmission doesn't answer.";
  const arrDownReason = "Radarr doesn't answer.";
  const place = (available: boolean, on: boolean, count: number, bytes: number, alone: number, reason: string | null, forced = false): PlanPlace => ({
    available,
    selected: on,
    forced,
    reason,
    count,
    bytes,
    frees_alone: alone,
  });
  const places: Plan["places"] = {
    library: place(
      libraryFiles.length > 0,
      libraryOn,
      (onlySymlinks ? symlinks : libraryFiles).flatMap(inLibrary).length,
      sum((onlySymlinks ? [] : libraryFiles.filter((file) => !file.symlink)).map((file) => file.size)),
      freedBy(true, false),
      onlySymlinks
        ? `In the library, "${world.titles.get(symlinks[0]?.titleId ?? "")?.name}" has a symlink to the download.`
        : libraryFiles.length === 0
          ? "Nothing in the library."
          : null,
      onlySymlinks,
    ),
    downloads: place(
      // What is chosen but can't be done now stays chosen, and blocks the plan
      hasDownloads && !options.torrentsDown,
      downloadsOn,
      downloadFiles.length,
      sum(downloadFiles.map((file) => file.size)),
      freedBy(false, true),
      options.torrentsDown
        ? `${down} Without it, nobody knows what is being seeded.`
        : hasDownloads
          ? null
          : attached.length > 0
            ? "The download is shared with something that isn't selected."
            : "Nothing in the downloads.",
    ),
    torrents: place(
      allTorrents.length > 0 && !options.torrentsDown,
      torrentsOn,
      allTorrents.length,
      0,
      0,
      options.torrentsDown ? down : torrentsForced ? forcedBy : allTorrents.length > 0 ? null : "No torrents.",
      torrentsForced,
    ),
    arr: place(
      canArr,
      wants("arr") && arrTitles.length > 0,
      arrTitles.length,
      0,
      0,
      canArr ? null : arrDown ? arrDownReason : "Not in Radarr or Sonarr.",
    ),
  };

  const planTorrent = (hash: string): PlanTorrent => {
    const torrent = world.torrents.get(hash) as Torrent;
    return {
      hash,
      name: torrent.name,
      ratio: torrent.ratio,
      seeding_seconds: torrent.seeding_seconds,
      goal_met: torrent.goal_met,
      state: torrent.state,
    };
  };

  const torrents = takenTorrents.map(planTorrent);
  const blockers: string[] = [];
  if (options.shareAway) blockers.push("The share can't be read, so nothing can be deleted now.");
  if (options.torrentsDown && (downloadsOn || torrentsOn)) {
    blockers.push(`${down} Downloads and torrents can't be deleted until it answers.`);
  }
  if (wants("arr") && arrDown) blockers.push(arrDownReason);
  const messages: PlanMessage[] = [];
  const add = (code: string, level: PlanMessage["level"], message: string, title_id: string | null = null) =>
    messages.push({ code, level, message, title_id });
  for (const torrent of torrents) {
    if (torrent.state === "downloading") add("torrent_downloading", "warning", `"${torrent.name}" is still downloading.`);
    else if (!torrent.goal_met) {
      add("goal_not_met", "warning", `"${torrent.name}" hasn't met its seeding goal: ratio ${torrent.ratio.toFixed(2)} after ${Math.floor(torrent.seeding_seconds / 86_400)} days.`);
    }
  }
  if (libraryOn && !arrOn) {
    for (const title of arrTitles.map((arr) => world.titles.get(arr))) {
      if (title?.arr?.monitored) {
        add("still_monitored", "warning", `${title.name} is still monitored in ${title.arr.app === "radarr" ? "Radarr" : "Sonarr"}, and will be downloaded again.`, title.id);
      }
    }
  }
  for (const item of request.items) {
    const title = world.titles.get(item.id);
    for (const { by, at, seasons, viewed } of title?.requests ?? []) {
      if (item.seasons && seasons && !seasons.some((season) => item.seasons?.includes(season))) continue;
      const when = at ? ` ${Math.round((now - Date.parse(at)) / DAY)} days ago` : "";
      const watched = viewed === false ? ", and hasn't watched it" : "";
      add("requested", "info", `${by} asked for ${title?.name}${when}${watched}.`, item.id);
    }
  }
  if (onlySymlinks) {
    for (const [titleId, files] of Map.groupBy(symlinks, (file) => file.titleId)) {
      const what = files.length === 1 ? "1 file in the library too, which is a symlink" : `${files.length} files in the library too, which are symlinks`;
      add("symlink_forced", "warning", `"${world.titles.get(titleId)?.name}" loses ${what} to what is deleted.`, titleId);
    }
  }
  const outside = [...libraryFiles, ...downloadFiles].filter((file) => file.namesOutside > 0);
  if (outside.length > 0) {
    add("names_outside", "warning", `${outside.length === 1 ? "One file has" : `${outside.length} files have`} a name outside the folders that are read, so deleting it frees nothing.`);
  }

  const shared = attached.filter(isShared).map((download) => ({
    download_path: world.downloads.get(download)?.path ?? "",
    size: sum((byDownload.get(download) ?? []).map((file) => file.size)),
    torrents: (world.downloads.get(download)?.torrents ?? []).map(planTorrent),
    titles: [
      ...new Set(
        (byDownload.get(download) ?? [])
          .filter((file) => !isSelected.has(file))
          .map((file) => {
            const name = world.titles.get(file.titleId)?.name ?? "";
            return chosen.has(file.titleId) ? `${name}, season ${file.season}` : name;
          }),
      ),
    ],
    included: request.include_shared,
  }));
  if (shared.length > 0 && (wants("downloads") || wants("torrents"))) {
    add(
      request.include_shared ? "shared_included" : "shared_kept",
      request.include_shared ? "warning" : "info",
      request.include_shared
        ? "Shared downloads are deleted too. What is in the library of the other titles stays."
        : `${shared.length === 1 ? "One download is" : `${shared.length} downloads are`} kept, because other titles or seasons use it.`,
    );
  }

  const files: Plan["files"] = [];
  for (const file of fromLibrary) {
    const size = file.symlink ? 0 : file.size;
    for (const path of inLibrary(file)) {
      files.push({ path, size, place: "library", frees: !file.symlink && frees(file, true, downloadsOn), symlink: file.symlink });
    }
  }
  if (downloadsOn) {
    for (const file of downloadFiles) {
      for (const name of file.downloads.filter((name) => taken.includes(name.id))) {
        files.push({ path: name.path, size: file.size, place: "downloads", frees: frees(file, wants("library"), true), symlink: false });
      }
    }
  }

  const plan: Plan = {
    id,
    expires_at: new Date(now + 600_000).toISOString(),
    title_count: request.items.length,
    places,
    freed_bytes: freedBy(wants("library"), downloadsOn),
    files,
    folders: foldersThatGo(world, files, [
      ...request.items.flatMap((item) => {
        const title = world.titles.get(item.id);
        return title ? [title.path, ...title.extraFolders.map(({ path }) => path)] : [];
      }),
      ...taken.map((download) => world.downloads.get(download)?.path ?? ""),
    ]),
    torrents,
    shared,
    arr: arrOn
      ? arrTitles.map((arr) => {
          const title = world.titles.get(arr) as MockTitle;
          const seasons = chosen.get(arr) ?? null;
          return { app: title.arr?.app ?? "radarr", title: title.name, year: title.year, action: seasons ? "unmonitor" : "remove", seasons };
        })
      : [],
    messages,
    blockers,
  };
  return {
    plan,
    downloads: downloadsOn ? taken : [],
    torrents: takenTorrents,
    arrTitles: arrOn ? arrTitles.filter((arr) => chosen.get(arr) === null) : [],
  };
}

/** Only the extra folders go. */
function makeCleanup(world: World, request: PlanRequest, options: PlanOptions, id: string, now: number): PlannedWork {
  const titles = request.items.flatMap((item) => world.titles.get(item.id) ?? []);
  const extra = titles.flatMap((title) => title.extraFolders.map(({ path }) => path));
  const files: Plan["files"] = world.files.flatMap((file) => {
    const going = inLibrary(file).filter((path) => extra.some((folder) => path.startsWith(`${folder}/`)));
    const frees = going.length === inLibrary(file).length && file.downloads.length + file.namesOutside === 0;
    return going.map((path) => ({ path, size: file.size, place: "library" as const, frees, symlink: false }));
  });
  const freed = sum(files.filter((file) => file.frees).map((file) => file.size));
  const nothing: PlanPlace = { available: false, selected: false, forced: false, reason: null, count: 0, bytes: 0, frees_alone: 0 };
  const any = files.length > 0;
  const bytes = sum(files.map((file) => file.size));
  const messages = titles.flatMap((title): PlanMessage[] => {
    const name = `“${title.name} (${title.year})”`;
    const kept: PlanMessage = {
      code: "duplicate_kept",
      level: "info",
      message: `${name} stays in “${title.path}” with the same files, and so do its downloads and torrents.`,
      title_id: title.id,
    };
    const moves: PlanMessage = {
      code: "plex_uses_duplicate",
      level: "warning",
      message: `Plex shows ${name} from the extra folder. It is asked to look in the folder that stays, and until it has done that, the title can be missing there.`,
      title_id: title.id,
    };
    return title.extraFolders.some((folder) => folder.in_plex) ? [moves, kept] : [kept];
  });
  const plan: Plan = {
    id,
    expires_at: new Date(now + 600_000).toISOString(),
    title_count: request.items.length,
    places: {
      library: { ...nothing, available: any, selected: any, count: files.length, bytes, frees_alone: freed },
      downloads: nothing,
      torrents: nothing,
      arr: nothing,
    },
    freed_bytes: freed,
    files,
    folders: foldersThatGo(world, files, extra),
    torrents: [],
    shared: [],
    arr: [],
    messages,
    blockers: [
      ...(options.shareAway ? ["The share can't be read, so nothing can be deleted now."] : []),
      ...titles.flatMap((title) => title.cleanupProblem ?? []),
    ],
  };
  return { plan, downloads: [], torrents: [], arrTitles: [] };
}

/** The folders of the titles and the downloads, and those in them, when nothing else is left there. Deepest first. */
function foldersThatGo(world: World, files: Plan["files"], tops: string[]): string[] {
  const inside = new Set(tops);
  const around = (path: string) => {
    const found: string[] = [];
    for (let at = path; at.includes("/"); ) {
      at = at.slice(0, at.lastIndexOf("/"));
      found.push(at);
      if (inside.has(at)) return found;
    }
    return [];
  };
  const going = new Set(files.map((file) => file.path));
  const folders = new Set(files.flatMap((file) => around(file.path)));
  for (const file of world.files) {
    for (const path of [...inLibrary(file), ...file.downloads.map((name) => name.path)]) {
      if (!going.has(path)) for (const folder of around(path)) folders.delete(folder);
    }
  }
  const depth = (path: string) => path.split("/").length;
  return [...folders].sort((a, b) => depth(b) - depth(a) || a.localeCompare(b));
}

/** What `next` would do that `old` wouldn't, or the other way around. The same question as the server asks. */
export function difference(old: Plan, next: Plan): string | null {
  const [mine, theirs] = [old, next].map((plan) => new Map(plan.files.map((file) => [file.path, file])));
  for (const path of new Set([...(mine?.keys() ?? []), ...(theirs?.keys() ?? [])])) {
    const [before, after] = [mine?.get(path), theirs?.get(path)];
    if (!before) return `"${path}" would be deleted too.`;
    if (!after) return `"${path}" wouldn't be deleted any more.`;
    if (before.size !== after.size) return `"${path}" has changed.`;
    if (before.frees !== after.frees) return `Deleting "${path}" would free ${after.frees ? "more" : "less"} than it said.`;
  }
  const hashes = (plan: Plan) => plan.torrents.map(({ hash }) => hash).sort().join();
  return hashes(old) === hashes(next) ? null : "Other torrents would be removed.";
}

export function carryOut(world: World, work: PlannedWork): void {
  const gone = new Set(work.downloads);
  const removed = new Set(work.torrents);
  const paths = new Set(work.plan.files.map((file) => file.path));
  for (const file of world.files) {
    const [first = null, ...others] = inLibrary(file).filter((path) => !paths.has(path));
    file.libraryPath = first;
    file.alsoIn = others;
  }
  for (const file of world.files) file.downloads = file.downloads.filter((name) => !gone.has(name.id));
  for (const id of gone) world.downloads.delete(id);
  for (const hash of removed) world.torrents.delete(hash);
  for (const download of world.downloads.values()) download.torrents = download.torrents.filter((hash) => !removed.has(hash));
  world.files = world.files.filter((file) => file.libraryPath || file.downloads.length > 0);
  for (const file of world.files) {
    if (file.copy && !world.files.some((other) => other !== file && other.size === file.size && other.libraryPath)) file.copy = false;
  }
  for (const id of work.arrTitles) {
    const title = world.titles.get(id);
    if (title) title.arr = null;
  }
  const left = index(world);
  for (const [id, title] of world.titles) {
    const files = left.get(id);
    if (!files) world.titles.delete(id);
    const stillThere = (folder: string) => files?.some((file) => inLibrary(file).some((path) => path.startsWith(`${folder}/`)));
    title.extraFolders = title.extraFolders.filter(({ path }) => stillThere(path));
    title.libraryTorrents = title.libraryTorrents.filter(({ hash }) => !removed.has(hash));
    for (const season of title.watchedEpisodes.keys()) {
      if (!files?.some((file) => file.season === season)) title.watchedEpisodes.delete(season);
    }
  }
}
