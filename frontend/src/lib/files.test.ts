import { describe, expect, it } from "vitest";
import type { Download, TitleDetail, TitleFile } from "../api/types.ts";
import { bySeason, groupNames, torrentsOutsideDownloads } from "./files.ts";
import { file, title, torrent } from "./testing.ts";

const linked = (file_id: string, links = 2) => ({ file_id, links, state: "linked" }) as const;
const paths = (files: TitleFile[]) => files.map((item) => item.path);

describe("names of the same file", () => {
  it("puts the library and the download together", () => {
    const entries = groupNames([file("/DL/film/film.mkv", linked("f1")), file("/movies/Film/Film.mkv", linked("f1"))]);
    expect(entries).toHaveLength(1);
    expect(paths(entries[0]?.names ?? [])).toEqual(["/movies/Film/Film.mkv", "/DL/film/film.mkv"]);
    expect(entries[0]).toMatchObject({ location: "linked", size: 1000, namesElsewhere: 0 });
  });

  it("keeps two episodes of exactly the same size apart, whatever they are called", () => {
    const entries = groupNames([
      file("/shows/S/S - S01E01 - One.mkv", linked("one")),
      file("/shows/S/S - S01E02 - Two.mkv", linked("two")),
      file("/DL/abc123.mkv", linked("two")),
      file("/DL/S.S01E02.mkv", linked("one")),
    ]);
    expect(entries.map((entry) => paths(entry.names))).toEqual([
      ["/shows/S/S - S01E01 - One.mkv", "/DL/S.S01E02.mkv"],
      ["/shows/S/S - S01E02 - Two.mkv", "/DL/abc123.mkv"],
    ]);
    expect(entries.map((entry) => entry.size)).toEqual([1000, 1000]);
  });

  it("shows a pack and a single episode as three names of one file", () => {
    const entries = groupNames([
      file("/shows/S/S01E01.mkv", linked("f1", 3)),
      file("/DL/S.S01/S01E01.mkv", linked("f1", 3)),
      file("/DL/S.S01E01.mkv", linked("f1", 3)),
    ]);
    expect(entries).toHaveLength(1);
    expect(entries[0]?.names).toHaveLength(3);
    expect(entries[0]).toMatchObject({ size: 1000, namesElsewhere: 0 });
  });

  it("warns about names it can't see", () => {
    const [entry] = groupNames([file("/movies/A/a.mkv", { links: 2 })]);
    expect(entry).toMatchObject({ location: "library", namesElsewhere: 1 });
    const [two] = groupNames([file("/movies/A/a.mkv", linked("f1", 3)), file("/DL/A/a.mkv", linked("f1", 3))]);
    expect(two).toMatchObject({ location: "linked", namesElsewhere: 1 });
  });

  it("shows a copy as a file of its own", () => {
    const copy = { file_id: "copy", state: "copy", links: 2 } as const;
    const entries = groupNames([file("/movies/A/a.mkv"), file("/DL/A/a.mkv", copy), file("/DL/A.cross/a.mkv", copy)]);
    expect(entries.map(({ location, names }) => [location, names.length])).toEqual([
      ["library", 1],
      ["copied", 2],
    ]);
  });

  it("puts a symlink with what it points to", () => {
    const symlink = file("/movies/A/a.mkv", { state: "symlink", file_id: "f1", size: 0 });
    const entries = groupNames([symlink, file("/DL/A/a.mkv", { file_id: "f1" })]);
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({ symlink: "ok", size: 1000, namesElsewhere: 0 });
  });

  it("knows that a symlink isn't one of the names a file has", () => {
    const symlink = file("/movies/A/a.mkv", { state: "symlink", file_id: "f1" });
    const [entry] = groupNames([symlink, file("/DL/A/a.mkv", { file_id: "f1", links: 2 })]);
    expect(entry?.namesElsewhere).toBe(1);
  });

  it("never joins broken symlinks", () => {
    const broken = { state: "broken_symlink", file_id: "" } as const;
    const entries = groupNames([file("/movies/A/a.mkv", broken), file("/movies/A/b.mkv", broken)]);
    expect(entries.map((entry) => entry.symlink)).toEqual(["broken", "broken"]);
  });
});

it("finds the torrents that seed straight from the library", () => {
  const torrents = [torrent({ hash: "h1" }), torrent({ hash: "h2" })];
  const download: Download = { id: "d", path: "/DL/d", size: 1, linked_size: 0, torrents: ["h1"], shared_with: [] };
  expect(torrentsOutsideDownloads({ torrents, downloads: [download] }).map(({ hash }) => hash)).toEqual(["h2"]);
  expect(torrentsOutsideDownloads({ torrents, downloads: [] })).toHaveLength(2);
});

it("puts packs and single episodes under their season, and the rest by itself", () => {
  const download = (id: string, hash: string): Download => ({
    id,
    path: `/DL/${id}`,
    size: 1000,
    linked_size: 1000,
    torrents: [hash, "gone"],
    shared_with: [],
  });
  const detail: TitleDetail = {
    ...title({ kind: "tv", torrents: [torrent({ hash: "h1" }), torrent({ hash: "h2" }), torrent({ hash: "h3" })] }),
    episodes: [],
    seasons: [],
    downloads: [download("pack", "h1"), download("single", "h2"), download("both", "h3")],
    files: [
      file("/DL/pack/S01E01.mkv", { season: 1, download_id: "pack" }),
      file("/DL/single.S01E02.mkv", { season: 1, download_id: "single" }),
      file("/DL/both/S01E03.mkv", { season: 1, download_id: "both" }),
      file("/DL/both/S02E01.mkv", { season: 2, download_id: "both" }),
    ],
  };
  const content = bySeason(detail);
  expect(content.get(1)?.downloads.map(({ download }) => download.id)).toEqual(["pack", "single"]);
  expect(content.get(1)?.downloads[0]?.torrents.map(({ hash }) => hash)).toEqual(["h1"]);
  expect(content.get(1)?.files).toHaveLength(3);
  expect(content.get(2)?.downloads).toEqual([]);
  expect(content.get(null)?.downloads.map(({ download }) => download.id)).toEqual(["both"]);
});
