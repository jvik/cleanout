import type { Title, Torrent } from "../api/types.ts";
import { plural } from "./format.ts";

export interface IndexerCount {
  name: string;
  amount: number;
}

/** Where the torrents came from, with the one most of them have first. */
export function indexersIn(torrents: Pick<Torrent, "indexer">[]): IndexerCount[] {
  return countNames(torrents.map((torrent) => torrent.indexer)).sort((a, b) => b.amount - a.amount || byName(a, b));
}

/** Every indexer in the list, and how many of the titles that match have it. */
export function indexersOfTitles(all: Title[], matching: Title[]): IndexerCount[] {
  const names = new Set(all.flatMap((title) => title.torrents.map((torrent) => torrent.indexer)));
  const counts = countNames(matching.flatMap((title) => [...new Set(title.torrents.map((torrent) => torrent.indexer))]));
  const amounts = new Map(counts.map(({ name, amount }) => [name, amount]));
  return [...names]
    .filter((name) => name !== null)
    .map((name) => ({ name, amount: amounts.get(name) ?? 0 }))
    .sort(byName);
}

/** "NordBits: 3 torrents", one on each line. */
export function indexersText(torrents: Pick<Torrent, "indexer">[]): string {
  const without = torrents.filter((torrent) => torrent.indexer === null).length;
  const lines = indexersIn(torrents).map(({ name, amount }) => `${name}: ${plural(amount, "torrent")}`);
  if (without > 0) lines.push(`Not known: ${plural(without, "torrent")}`);
  return lines.join("\n");
}

/** The hosts, when they say more than the indexer does. */
export function otherHosts({ indexer, trackers }: Pick<Torrent, "indexer" | "trackers">): string[] {
  return trackers.every((host) => host === indexer) ? [] : trackers;
}

function countNames(names: (string | null)[]): IndexerCount[] {
  const counts = new Map<string, number>();
  for (const name of names) if (name !== null) counts.set(name, (counts.get(name) ?? 0) + 1);
  return [...counts].map(([name, amount]) => ({ name, amount }));
}

function byName(a: IndexerCount, b: IndexerCount): number {
  return a.name.localeCompare(b.name, "en", { numeric: true, sensitivity: "base" });
}
