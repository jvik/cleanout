import { describe, expect, it } from "vitest";
import type { SortKey } from "../lib/sort.ts";
import type { TorrentRow } from "../lib/tree.ts";
import { type ContentRow, columnsOf } from "./cells.tsx";
import { allColumns, fitChosen, fitColumns, frozenWidth, layOut, scrollsSideways, tableWidth } from "./columns.ts";

const everything = { library: true, resolution: true, watch: true, torrents: true, indexer: true, requests: true };
const SCROLLBAR = 15;

/** The columns, and what is left for the name, in a list this wide. */
function fit(width: number, series: boolean) {
  const columns = fitColumns(allColumns({ ...everything, series }), width, series);
  const name = width - 40 - columns.reduce((sum, column) => sum + column.width, 0);
  return { keys: columns.map(({ key, compact }) => (compact ? `${key}, compact` : key)), name };
}

describe("series", () => {
  it("has every column on a wide screen", () => {
    expect(fit(1920 - 48 - SCROLLBAR, true).keys).toHaveLength(12);
  });

  it("keeps the indexer at 1440 and 1280, with room for the name", () => {
    const medium = fit(1440 - 48 - SCROLLBAR, true);
    expect(medium.keys).toEqual(["name", "location", "size", "viewed", "watched", "requested", "indexer", "torrents", "ratio"]);
    const small = fit(1280 - 48 - SCROLLBAR, true);
    expect(small.keys).toEqual(["name", "location, compact", "size", "viewed", "watched", "requested", "indexer", "torrents", "ratio"]);
    expect(Math.min(medium.name, small.name)).toBeGreaterThanOrEqual(320);
  });
});

describe("series next to the details", () => {
  it("leaves the indexer to the details, and then the state of the torrents", () => {
    const at1440 = fit(1440 - 518 - 48 - SCROLLBAR, true);
    expect(at1440.keys).toEqual(["name", "location, compact", "size", "viewed", "torrents", "ratio"]);
    const at1280 = fit(1280 - 461 - 48 - SCROLLBAR, true);
    expect(at1280.keys).toEqual(["name", "location, compact", "size", "viewed", "ratio"]);
    expect(Math.min(at1440.name, at1280.name)).toBeGreaterThan(300);
  });
});

describe("films", () => {
  it("writes the location out again when other columns made room for it", () => {
    for (let width = 700; width < 1900; width += 1) {
      const { keys, name } = fit(width, false);
      if (keys.includes("location, compact")) expect(name).toBeLessThan(260 + 104);
    }
  });

  it("only drops a column for the sake of the name", () => {
    expect(fit(1280 - 48 - SCROLLBAR, false).keys).toEqual(["name", "location", "size", "viewed", "requested", "indexer", "torrents", "ratio"]);
  });
});

describe("chosen columns", () => {
  const all = allColumns({ ...everything, series: true });
  const only = (...keys: SortKey[]) => all.filter((column) => column.key === "name" || keys.includes(column.key));
  const keysOf = (columns: typeof all) => columns.map((column) => column.key);

  it("are all shown at every width, and the name keeps room", () => {
    for (let width = 680; width < 2000; width += 1) {
      const fitted = fitChosen(all, width, true);
      expect(keysOf(fitted)).toEqual(keysOf(all));
      if (!scrollsSideways(fitted, width)) expect(width - tableWidth(fitted)).toBeGreaterThanOrEqual(280);
    }
  });

  it("don't scroll when the location can do without its words", () => {
    const columns = only("location", "size", "viewed", "ratio");
    const width = tableWidth(columns) + 300;
    const fitted = fitChosen(columns, width, true);
    expect(scrollsSideways(fitted, width)).toBe(false);
    expect(fitted.find((column) => column.key === "location")?.compact).toBe(true);
    expect(fitChosen(columns, width + 20, true)).toEqual(columns);
  });

  it("can be none at all", () => {
    expect(keysOf(fitChosen(only(), 1000, true))).toEqual(["name"]);
  });
});

describe("columns with a width of their own", () => {
  const all = allColumns({ ...everything, series: true });
  const widthOf = (columns: typeof all, key: SortKey) => columns.find((column) => column.key === key)?.width;
  const keysOf = (columns: typeof all) => columns.map((column) => column.key);

  it("keep it at every width of the window", () => {
    for (const width of [700, 1000, 1400, 2200]) {
      const columns = layOut(all, null, { name: 500, size: 130, location: 200 }, width, true);
      expect([widthOf(columns, "name"), widthOf(columns, "size"), widthOf(columns, "location")]).toEqual([500, 130, 200]);
    }
  });

  it("don't change which columns automatic shows", () => {
    for (const width of [770, 1217, 1377, 1900]) {
      const usual = keysOf(layOut(all, null, {}, width, true));
      expect(keysOf(layOut(all, null, { viewed: 400, torrents: 72, name: 900 }, width, true))).toEqual(usual);
    }
  });

  it("leave the rest to the name, until it is at its smallest", () => {
    const some = layOut(all, ["size", "ratio"], { size: 200 }, 1000, true);
    expect(widthOf(some, "name")).toBe(0);
    const full = layOut(all, ["size", "viewed", "ratio"], { viewed: 400, size: 240 }, 800, true);
    expect(widthOf(full, "name")).toBe(280);
    expect(scrollsSideways(full, 800)).toBe(true);
  });

  it("stay within what makes sense, whatever is stored", () => {
    const columns = layOut(all, null, { size: 1, ratio: -50, viewed: 1e9 }, 1400, true);
    expect([widthOf(columns, "size"), widthOf(columns, "ratio"), widthOf(columns, "viewed")]).toEqual([84, 64, 400]);
  });

  it("write the location out when it fits", () => {
    const compact = (location: number) => layOut(all, null, { location }, 1400, true).find((column) => column.key === "location")?.compact;
    expect([compact(48), compact(147), compact(148)]).toEqual([true, true, false]);
  });

  it("don't let a wide name hide everything else", () => {
    const columns = layOut(all, null, { name: 700 }, 771, true);
    expect(frozenWidth(columns, 771)).toBe(531);
    expect(frozenWidth(columns, 1400)).toBe(740);
  });
});

describe("columns in another order", () => {
  it("are left out by importance all the same", () => {
    const all = allColumns({ ...everything, series: true });
    const reversed = [...all.slice(0, 1), ...all.slice(1).reverse()];
    const keysOf = (columns: typeof all) => columns.map((column) => column.key).sort();
    for (let width = 680; width < 2000; width += 20) expect(keysOf(fitColumns(reversed, width, true))).toEqual(keysOf(fitColumns(all, width, true)));
  });
});

describe("the name of a torrent", () => {
  const torrent = { type: "torrent" } as TorrentRow as ContentRow;
  const all = allColumns({ ...everything, series: true });
  const without = (...keys: SortKey[]) => all.filter((column) => !keys.includes(column.key));
  const spans = (columns: typeof all) => columnsOf(torrent, columns, false).map(({ column, span }) => `${column.key} ${span}`);

  it("covers the columns that are empty for it", () => {
    expect(spans(all).slice(0, 2)).toEqual(["name 4", "size 1"]);
    expect(spans(without("size", "library")).slice(0, 2)).toEqual(["name 3", "viewed 1"]);
    expect(spans(without("library", "resolution", "location")).slice(0, 2)).toEqual(["name 1", "size 1"]);
    expect(spans(all.slice(0, 4))).toEqual(["name 4"]);
    expect(spans(all.slice(0, 1))).toEqual(["name 1"]);
    const moved = [...all.filter(({ key }) => key !== "library"), ...all.filter(({ key }) => key === "library")];
    expect(spans(moved).slice(0, 2)).toEqual(["name 3", "size 1"]);
    expect(spans(moved).at(-1)).toBe("library 1");
  });

  it("stays in its own column when the table scrolls sideways", () => {
    expect(columnsOf(torrent, all, true)).toHaveLength(all.length);
  });
});
