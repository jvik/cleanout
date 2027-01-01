import type { Title, Torrent } from "../api/types.ts";
import type { RowTorrents } from "./tree.ts";
import { TORRENT_STATE } from "./words.ts";

export type Activity = "seeding" | "stopped" | "error" | "downloading";

/** Transmission has more states than the filter needs. A queued or checked torrent is on its way to one of these. */
export function activityOf(torrent: Torrent): Activity {
  if (torrent.state === "queued" || torrent.state === "checking") {
    return torrent.progress < 1 ? "downloading" : "seeding";
  }
  return torrent.state;
}

/** Null without torrents. Every torrent must have met its goal, since deleting the files ends all of them. */
export function goalMet(title: Pick<Title, "torrents">): boolean | null {
  if (title.torrents.length === 0) return null;
  return title.torrents.every((torrent) => torrent.goal_met);
}

const WORST_FIRST: Torrent["state"][] = ["error", "downloading", "checking", "seeding", "queued", "stopped"];

/** As `torrentSummary`, for a row that may have only a part of what the torrent has. */
export function rowTorrentSummary({ all, packs }: RowTorrents): string {
  const text = torrentSummary(all);
  const [only] = all;
  return all.length === 1 && only && packs.has(only.hash) ? `Pack, ${text.toLowerCase()}` : text;
}

/** "Seeding", "3 seeding", "2 of 3 seeding". An error or a download that isn't finished is mentioned instead of the rest. */
export function torrentSummary(torrents: Torrent[]): string {
  const only = torrents[0];
  if (!only) return "";
  if (torrents.length === 1) {
    return only.state === "downloading"
      ? `Downloading ${Math.floor(only.progress * 100)}%`
      : TORRENT_STATE[only.state];
  }
  const state = WORST_FIRST.find((candidate) => torrents.some((torrent) => torrent.state === candidate)) ?? only.state;
  const amount = torrents.filter((torrent) => torrent.state === state).length;
  const share = amount === torrents.length ? `${amount}` : `${amount} of ${torrents.length}`;
  return state === "error" ? `Error in ${share}` : `${share} ${TORRENT_STATE[state].toLowerCase()}`;
}
