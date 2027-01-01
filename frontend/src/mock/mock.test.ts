import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api/api.ts";
import type { Place, TitleDetail } from "../api/types.ts";
import { bySeason, type FileEntry } from "../lib/files.ts";
import { deriveDetail } from "./derive.ts";
import { addHuge, buildWorld } from "./fixture.ts";
import { startMock } from "./server.ts";

const now = Date.parse("2027-01-01T12:00:00Z");
const builder = buildWorld(now);
addHuge(builder);
const { world } = builder;

function detailOf(name: string): TitleDetail {
  const title = [...world.titles.values()].find((candidate) => candidate.name === name);
  return deriveDetail(world, title?.id ?? "", now) as TitleDetail;
}

const videos = (name: string, season: number | null = null) =>
  (bySeason(detailOf(name)).get(season)?.files ?? []).filter((entry) => entry.main);
const namesIn = (entries: FileEntry[]) => entries.map((entry) => entry.names.length);

it("has episodes of exactly the same size that are different files", () => {
  const episodes = videos("Copper Valley", 2);
  expect(new Set(episodes.map((entry) => entry.size)).size).toBe(1);
  expect(namesIn(episodes)).toEqual([2, 2, 2, 2, 2, 2, 2, 2]);
});

it("has files with three names, from a pack and a single episode", () => {
  expect(namesIn(videos("Copper Valley", 3))).toEqual([3, 3, 3, 2, 2, 2, 2, 2]);
});

it("has a copy, a symlink and a file with a name elsewhere", () => {
  expect(videos("Meridian").map((entry) => entry.location)).toEqual(["library", "copied"]);
  expect(videos("Signal Fires")).toMatchObject([{ symlink: "ok", location: "linked", namesElsewhere: 0 }]);
  expect(videos("Under Another Name")).toMatchObject([{ location: "linked", namesElsewhere: 1 }]);
});

it("has an episode in a pack and a single, one only in the pack, and one in no torrent", () => {
  const season = detailOf("Copper Valley").episodes.filter((episode) => episode.season === 4);
  expect(season.map((episode) => episode.torrents.length)).toEqual([2, 2, 1, 1, 1, 0]);
  expect(season.at(-1)).toMatchObject({ location: "library", episodes: [6, 7],title: expect.stringContaining(" / ") });
});

it("has two entries for a copied episode, and only Plex's has a name", () => {
  const [inLibrary, copy] = detailOf("Ordinary Rivers").episodes;
  expect(inLibrary).toMatchObject({ episodes: [1], location: "copied", watch: { state: "watched" } });
  expect(copy).toMatchObject({ episodes: [1], location: "copied", title: null, watch: { state: "not_in_plex" } });
});

it("has episodes without a season, which are in no season", () => {
  const { episodes, seasons } = detailOf("The Understudies");
  expect(episodes.filter((episode) => episode.season === null)).toHaveLength(3);
  expect(seasons).toHaveLength(5);
});

it("has a series as long as they come", () => {
  const { episodes, seasons } = detailOf("The Everlasting Street");
  expect([seasons.length, episodes.length]).toEqual([30, 700]);
});

it("has a title with three indexers, one without, and a host without a name", () => {
  expect(new Set(detailOf("東京の静かな夜").torrents.map((torrent) => torrent.indexer)).size).toBe(3);
  expect(detailOf("Second Harvest").torrents).toMatchObject([{ indexer: null, trackers: [] }]);
  expect([...world.torrents.values()].some((torrent) => torrent.indexer === "open.lanternfish.example")).toBe(true);
});

describe("deleting", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const EVERYWHERE: Place[] = ["library", "downloads", "torrents", "arr"];

  /** The answer, or the error as text, after the time that it takes. */
  async function answer<T>(promise: Promise<T>, ms = 10_000): Promise<T | string> {
    const settled = promise.catch((error: Error & { status: number }) => `${error.status} ${error.message}`);
    await vi.advanceTimersByTimeAsync(ms);
    return settled;
  }

  async function find(api: Api, name: string) {
    const { titles } = (await answer(api.titles())) as Awaited<ReturnType<Api["titles"]>>;
    return titles.find((title) => title.name === name);
  }

  async function planFor(api: Api, name: string, places = EVERYWHERE, only_duplicates = false) {
    const id = (await find(api, name))?.id ?? "";
    return (await answer(api.plan({ items: [{ id, seasons: null }], places, include_shared: false, only_duplicates }))) as Awaited<ReturnType<Api["plan"]>>;
  }

  it("takes its time before it answers", async () => {
    const api = startMock("#slow-delete");
    const { id } = await planFor(api, "Low Tide");
    const started = vi.fn();
    void api.delete(id).then(started);
    await vi.advanceTimersByTimeAsync(6000);
    expect(started).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2000);
    expect(started).toHaveBeenCalledWith(expect.objectContaining({ state: "running" }));
  });

  it("deletes nothing when a file has changed, and the next plan is right", async () => {
    const api = startMock("#changed");
    const old = await planFor(api, "Low Tide");
    expect(await answer(api.delete(old.id))).toMatch(/^409 Something has changed.*has changed\. Nothing was deleted\.$/);
    const next = await planFor(api, "Low Tide");
    expect(next.freed_bytes).toBeGreaterThan(old.freed_bytes + 1.1e9);
    const paths = (plan: typeof old) => plan.files.map((file) => file.path);
    expect(paths(next).filter((path) => !paths(old).includes(path))).toEqual([expect.stringMatching(/fi\.srt$/)]);
    expect(await answer(api.delete(next.id))).toMatchObject({ titles: ["Low Tide (2010)"] });
  });

  it("drops the other plans when a job starts, and runs one job at a time", async () => {
    const api = startMock("#");
    const [first, second] = [await planFor(api, "Low Tide"), await planFor(api, "Interval")];
    expect(await answer(api.delete(first.id), 2000)).toMatchObject({ state: "running" });
    expect(await answer(api.delete(second.id), 100)).toMatch(/^409 This plan has been used/);
    const started = startMock("#");
    const one = await planFor(started, "Low Tide");
    void started.delete(one.id);
    await vi.advanceTimersByTimeAsync(1500);
    const request = { items: [], places: EVERYWHERE, include_shared: false, only_duplicates: false };
    const next = (await answer(started.plan(request), 300)) as { id: string };
    expect(await answer(started.delete(next.id), 100)).toMatch(/^409 Another delete is still running/);
  });

  it("takes only the symlink from the library when the download goes", async () => {
    const api = startMock("#");
    const all = await planFor(api, "Signal Fires");
    const { places, files, folders } = await planFor(api, "Signal Fires", ["downloads"]);
    expect(places.library).toMatchObject({ selected: true, forced: true, count: 1, bytes: 0 });
    expect(files.map((file) => [file.place, file.size > 0])).toEqual([["library", false], ["downloads", true]]);
    expect(all.places.library).toMatchObject({ forced: false, count: 2 });
    expect(all.files.map((file) => file.symlink)).toEqual([true, false, false]);
    // A folder goes when nothing is left in it. The subtitles are, when only the download goes.
    expect(all.folders).toEqual([expect.stringContaining("/DL/radarr/Signal.Fires"), "/mnt/share/movies/Signal Fires (2005)"]);
    expect(folders).toEqual([expect.stringContaining("/DL/radarr/Signal.Fires")]);
  });

  it("takes only the extra folder of a duplicate, and then it isn't one any more", async () => {
    const api = startMock("#");
    const name = "The Lighthouse Twins";
    expect((await find(api, name))?.folders).toMatchObject([{ app: "radarr", in_plex: false }, { app: null, in_plex: true }]);
    const plan = await planFor(api, name, ["library"], true);
    const extra = "/mnt/share/kids/The Lighthouse Twins 2019";
    expect(plan).toMatchObject({ folders: [extra], torrents: [], arr: [], blockers: [] });
    expect(plan.files.map(({ path, frees }) => [path, frees])).toEqual([
      [`${extra}/movie.nfo`, true],
      [`${extra}/The Lighthouse Twins (2019).mkv`, false],
    ]);
    const job = await answer(api.delete(plan.id));
    expect(job).toMatchObject({ titles: ["extra folder of The Lighthouse Twins (2019)"] });
    await answer(api.job((job as { id: string }).id));
    expect(await find(api, name)).toMatchObject({ folders: [], location: "linked", library: { id: "kids" } });
  });

  it("takes every folder when a duplicate is deleted, and can't clean up one that has more", async () => {
    const api = startMock("#");
    const { folders, files } = await planFor(api, "Borrowed Time");
    expect(folders).toEqual(["/mnt/share/kids/Borrowed Time (2012)", "/mnt/share/movies/Borrowed Time (2012)"]);
    expect(files.every((file) => file.frees)).toBe(true);
    expect((await planFor(api, "Two of a Kind", ["library"], true)).blockers).toEqual([expect.stringContaining("folder that would stay")]);
  });
});
