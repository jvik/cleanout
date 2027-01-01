import { describe, expect, it } from "vitest";
import type { TitleDetail } from "../api/types.ts";
import { episode, file, series, title, torrent } from "./testing.ts";
import { rowTorrentSummary } from "./torrents.ts";
import { type DetailEntry, flatten, lowestRatio, parentOf, seasonsOf, type TreeRow } from "./tree.ts";

const pack = torrent({ hash: "pack", ratio: 0.6, goal_met: false });
const single = torrent({ hash: "single", ratio: 0.2 });
const everything = torrent({ hash: "everything", ratio: 3 });

const detail = series(
  [
    episode(1, 1, ["pack", "single"]),
    episode(1, 2, ["pack"]),
    episode(1, 3),
    episode(2, 1, ["everything"]),
    episode(3, 1, ["everything"]),
    episode(null, 1, [], { file_id: "loose", episodes: [] }),
  ],
  { torrents: [pack, single, everything] },
);

const entries = (entry: Partial<DetailEntry>) => new Map([["t", { detail: null, error: null, ...entry }]]);
const keys = (rows: TreeRow[]) => rows.map((row) => row.key);
const open = (...expanded: string[]) => flatten([detail], new Set(expanded), entries({ detail }));

describe("the rows", () => {
  it("are only the titles until something is opened", () => {
    expect(flatten([title(), detail]).map((row) => [row.level, row.open])).toEqual([
      [1, null],
      [1, false],
    ]);
  });

  it("has seasons, episodes and torrents under each other", () => {
    expect(keys(open("t"))).toEqual(["t", "t/s1", "t/s2", "t/s3", "t/s?"]);
    const rows = open("t", "t/s1", "t/e1x1");
    expect(keys(rows)).toEqual(["t", "t/s1", "t/e1x1", "t/e1x1/pack", "t/e1x1/single", "t/e1x2", "t/e1x3", "t/s2", "t/s3", "t/s?"]);
    expect(rows.map((row) => row.level)).toEqual([1, 2, 3, 4, 4, 3, 3, 2, 2, 2]);
    expect(rows[5]).toMatchObject({ position: 2, siblings: 3, open: null });
    expect([4, 5, 7, 0].map((index) => parentOf(rows, index))).toEqual([2, 1, 0, -1]);
  });

  it("ignores what is open inside a closed series", () => {
    expect(keys(open("t/s1", "t/e1x1"))).toEqual(["t"]);
  });

  it("says that it is reading, and what went wrong", () => {
    expect(flatten([detail], new Set(["t"]))[1]).toMatchObject({ type: "message", state: "loading" });
    expect(flatten([detail], new Set(["t"]), entries({ error: "No answer" }))[1]).toMatchObject({ state: "error", text: "No answer" });
  });

  it("keeps the old episodes when new ones can't be had", () => {
    const rows = flatten([detail], new Set(["t"]), entries({ detail, error: "No answer" }));
    expect(keys(rows)).toEqual(["t", "t/message", "t/s1", "t/s2", "t/s3", "t/s?"]);
  });

  it("says when there are no episodes", () => {
    const empty = series([]);
    expect(flatten([empty], new Set(["t"]), entries({ detail: empty }))[1]).toMatchObject({ state: "empty" });
  });
});

describe("torrents", () => {
  const [first, second, , unknown] = seasonsOf(detail);

  it("knows a pack from a torrent for one episode", () => {
    const [both, onlyPack] = first?.episodes ?? [];
    expect([...(both?.torrents.packs ?? [])]).toEqual([["pack", 2]]);
    expect(rowTorrentSummary(both?.torrents ?? { all: [], packs: new Map() })).toBe("2 seeding");
    expect(rowTorrentSummary(onlyPack?.torrents ?? { all: [], packs: new Map() })).toBe("Pack, seeding");
    expect(both && lowestRatio(both.torrents)?.hash).toBe("single");
  });

  it("doesn't call it a pack on the season it is for, but does when it has more seasons", () => {
    expect(first?.torrents.packs.size).toBe(0);
    expect([...(second?.torrents.packs ?? [])]).toEqual([["everything", 2]]);
  });

  it("puts episodes without a season last, and sums them up", () => {
    expect(unknown).toMatchObject({ number: null, episodeCount: 1, size: 1e9, location: "linked" });
  });
});

it("tells the two files of a copied episode apart", () => {
  const copied: TitleDetail = series(
    [
      episode(1, 1, [], { file_id: "a", location: "copied", title: "Arrivals" }),
      episode(1, 1, ["pack"], { file_id: "b", location: "copied" }),
    ],
    { torrents: [pack], files: [file("/share/shows/a.mkv", { file_id: "a" }), file("/share/DL/b.mkv", { file_id: "b", state: "copy" })] },
  );
  const rows = flatten([copied], new Set(["t", "t/s1"]), entries({ detail: copied }));
  expect(keys(rows)).toEqual(["t", "t/s1", "t/ea", "t/eb"]);
  expect(seasonsOf(copied)[0]?.episodes.map(({ copyIn }) => copyIn)).toEqual(["library", "downloads"]);
});
