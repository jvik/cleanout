import type { Kind, Location, Place, Title, Torrent } from "../api/types.ts";
import { listOf, plural } from "./format.ts";

// From one end to the other: only in the library, in both, only in the downloads.
export const LOCATIONS: Location[] = ["library", "partial", "linked", "copied", "downloads"];

export const LOCATION_LABEL: Record<Location, string> = {
  library: "Library only",
  partial: "Partly linked",
  linked: "Linked",
  copied: "Copied",
  downloads: "Downloads only",
};

export const LOCATION_HELP: Record<Location, string> = {
  library: "In the library, and not in the downloads.",
  partial: "Some files are also in the downloads, as the same file. The others are only in the library.",
  linked: "The same file, with a name in the library and one in the downloads. It takes up space once.",
  copied: "In the library and in the downloads as separate files. It takes up space twice.",
  downloads: "In the downloads, and not in the library.",
};

export const TORRENT_STATE: Record<Torrent["state"], string> = {
  seeding: "Seeding",
  queued: "Queued",
  downloading: "Downloading",
  checking: "Checking",
  stopped: "Stopped",
  error: "Error",
};

export const APP_NAME = { radarr: "Radarr", sonarr: "Sonarr", plex: "Plex", transmission: "Transmission", seerr: "Seerr" } as const;

export function kindNoun(kind: Kind, amount: number): string {
  if (kind === "movie") return plural(amount, "film");
  if (kind === "tv") return plural(amount, "series", "series");
  return plural(amount, "title");
}

/** "3 films", or "3 titles" when they are of several kinds. */
export function titlesNoun(titles: Pick<Title, "kind">[]): string {
  const first = titles[0]?.kind ?? "other";
  return kindNoun(titles.every((title) => title.kind === first) ? first : "other", titles.length);
}

export function nameWithYear(title: Pick<Title, "name" | "year">): string {
  return title.year ? `${title.name} (${title.year})` : title.name;
}

export function seasonsText(amount: number): string {
  return plural(amount, "season");
}

export function seasonName(number: number): string {
  return number === 0 ? "Specials" : `Season ${number}`;
}

/** "S01E03", "S01E01-E03", or "" when neither is known. */
export function episodeCode(season: number | null, episodes: number[]): string {
  const two = (number: number) => String(number).padStart(2, "0");
  const [first] = episodes;
  const last = episodes.at(-1);
  const inARow = episodes.every((episode, index) => index === 0 || episode === (episodes[index - 1] ?? 0) + 1);
  const numbers =
    first === undefined || last === undefined
      ? ""
      : inARow && first !== last
        ? `E${two(first)}-E${two(last)}`
        : episodes.map((episode) => `E${two(episode)}`).join("");
  return `${season === null ? "" : `S${two(season)}`}${numbers}`;
}

/** "season 1", "seasons 1, 2 and 5", "the specials and season 3". */
export function seasonsPhrase(numbers: readonly number[]): string {
  const sorted = [...numbers].sort((a, b) => a - b);
  const regular = sorted.filter((number) => number !== 0);
  const parts = [];
  if (sorted.includes(0)) parts.push("the specials");
  if (regular.length > 0) parts.push(`season${regular.length > 1 ? "s" : ""} ${listOf(regular)}`);
  return parts.join(" and ");
}

export function arrName(apps: Iterable<"radarr" | "sonarr">): string {
  return [...new Set(apps)]
    .sort()
    .map((app) => APP_NAME[app])
    .join(" and ");
}

export function placeLabel(place: Place, arr: string): string {
  return { library: "Library", downloads: "Downloads", torrents: "Transmission", arr }[place];
}
