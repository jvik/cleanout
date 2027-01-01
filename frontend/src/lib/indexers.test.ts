import { expect, it } from "vitest";
import { makeFilter, NO_FILTERS } from "./filter.ts";
import { indexersIn, indexersOfTitles, indexersText, otherHosts } from "./indexers.ts";
import { sortTitles } from "./sort.ts";
import { title, torrent } from "./testing.ts";

const from = (...names: (string | null)[]) => names.map((indexer) => torrent({ indexer }));
const plain = (text: string) => text.replaceAll("\u00a0", " ");

it("puts the one most torrents have first, and then by name", () => {
  expect(indexersIn(from("Tidebox", "NordBits", "Ferrywave", "NordBits", null))).toEqual([
    { name: "NordBits", amount: 2 },
    { name: "Ferrywave", amount: 1 },
    { name: "Tidebox", amount: 1 },
  ]);
  expect(indexersIn(from(null))).toEqual([]);
});

it("lists all of them, and those without", () => {
  expect(plain(indexersText(from("Tidebox", "NordBits", "NordBits", null)))).toBe(
    "NordBits: 2 torrents\nTidebox: 1 torrent\nNot known: 1 torrent",
  );
});

it("counts titles and not torrents, and keeps those that nothing matches", () => {
  const a = title({ torrents: from("NordBits", "NordBits", "Tidebox") });
  const b = title({ torrents: from("NordBits", null) });
  expect(indexersOfTitles([a, b], [b])).toEqual([
    { name: "NordBits", amount: 1 },
    { name: "Tidebox", amount: 0 },
  ]);
  expect(indexersOfTitles([a, b], [a, b])[0]).toEqual({ name: "NordBits", amount: 2 });
});

it("only mentions the hosts when they say something else", () => {
  expect(otherHosts({ indexer: "NordBits", trackers: ["a.example", "b.example"] })).toEqual(["a.example", "b.example"]);
  expect(otherHosts({ indexer: "a.example", trackers: ["a.example"] })).toEqual([]);
  expect(otherHosts({ indexer: null, trackers: [] })).toEqual([]);
});

const titles = [
  title({ id: "none" }),
  title({ id: "unknown", torrents: from(null) }),
  title({ id: "tidebox", torrents: from("Tidebox") }),
  title({ id: "both", torrents: from("NordBits", "NordBits", "Tidebox") }),
];

it("filters on any of the torrents", () => {
  const found = titles.filter(makeFilter({ ...NO_FILTERS, indexer: "Tidebox" }, 0));
  expect(found.map(({ id }) => id)).toEqual(["tidebox", "both"]);
  expect(titles.filter(makeFilter({ ...NO_FILTERS, indexer: "Tidebox" }, 0, "indexer"))).toHaveLength(4);
});

it("sorts by the one that is shown, with the unknown last both ways", () => {
  const ids = (direction: "asc" | "desc") => sortTitles(titles, { key: "indexer", direction }).map(({ id }) => id);
  expect(ids("asc").slice(0, 2)).toEqual(["both", "tidebox"]);
  expect(ids("desc").slice(0, 2)).toEqual(["tidebox", "both"]);
});
