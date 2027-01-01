import { afterEach, describe, expect, it, vi } from "vitest";
import { SORT_KEYS, type SortKey } from "../lib/sort.ts";

const USUAL = SORT_KEYS.filter((key) => key !== "name");

/** A page that was just opened remembers nothing but what is stored. */
async function openPage(stored: Record<string, string> = {}) {
  vi.stubGlobal("localStorage", { getItem: (key: string) => stored[key] ?? null });
  vi.resetModules();
  return import("./columnSettings.ts");
}

afterEach(() => vi.unstubAllGlobals());

const ODD = ["", "size", "{", "null", "7", "true", '"size"'];

describe("what is stored", () => {
  it("is read for its own view", async () => {
    const page = await openPage({
      "cleanout.columns.films": '["ratio","size"]',
      "cleanout.column-widths.films": '{"size":120}',
    });
    expect(page.readChoice("films")).toEqual(["size", "ratio"]);
    expect(page.readWidths("films")).toEqual({ size: 120 });
    expect(page.readChoice("series")).toBeNull();
    expect(page.readWidths("series")).toEqual({});
    expect(page.readOrder("series")).toEqual(USUAL);
  });

  it("is ignored when it is odd", async () => {
    for (const text of [...ODD, '{"size":true}', '["colour"]', "[1,null]"]) {
      const page = await openPage({ "cleanout.columns.films": text, "cleanout.column-order.films": text, "cleanout.column-widths.films": text });
      expect(page.readChoice("films")).toBeNull();
      expect(page.readOrder("films")).toEqual(USUAL);
      expect(page.readWidths("films")).toEqual({});
    }
  });

  it("doesn't matter when the browser refuses", async () => {
    const page = await openPage();
    vi.stubGlobal("localStorage", undefined);
    expect([page.readChoice("films"), page.readOrder("films"), page.readWidths("films")]).toEqual([null, USUAL, {}]);
  });

  it("keeps what is known, and never lets the name be chosen or moved", async () => {
    const page = await openPage({
      "cleanout.columns.films": '["ratio","colour","name","size",3,"size"]',
      "cleanout.columns.series": "[]",
      "cleanout.column-order.films": '["ratio","colour","name","ratio","size"]',
      "cleanout.column-widths.films": '{"size":"wide","ratio":90,"colour":80,"name":300,"added":null}',
    });
    expect(page.readChoice("films")).toEqual(["size", "ratio"]);
    expect(page.readChoice("series")).toEqual([]);
    expect(page.readOrder("films")).not.toContain("name");
    expect(page.readWidths("films")).toEqual({ ratio: 90, name: 300 });
  });
});

describe("the order", () => {
  it("has a column that is new beside its usual neighbour", async () => {
    const stored = ["added", "ratio", "torrents", "requested", "watched", "viewed", "size", "location"];
    const page = await openPage({ "cleanout.column-order.films": JSON.stringify(stored) });
    expect(page.readOrder("films")).toEqual([
      "library", "resolution", "added", "ratio", "torrents", "requested", "indexer", "watched", "viewed", "size", "location",
    ]);
  });

  it("moves a column both ways, and to the ends", async () => {
    const { withMoved } = await openPage();
    const order: SortKey[] = ["size", "viewed", "torrents", "ratio"];
    expect(withMoved(order, order, "size", 2)).toEqual(["viewed", "torrents", "size", "ratio"]);
    expect(withMoved(order, order, "ratio", 1)).toEqual(["size", "ratio", "viewed", "torrents"]);
    expect(withMoved(order, order, "size", 3)).toEqual(["viewed", "torrents", "ratio", "size"]);
    expect(withMoved(order, order, "ratio", 0)).toEqual(["ratio", "size", "viewed", "torrents"]);
    expect(withMoved(order, order, "viewed", 1)).toEqual(order);
  });

  it("leaves columns that aren't shown where they are", async () => {
    const { withMoved } = await openPage();
    const order: SortKey[] = ["library", "size", "requested", "indexer", "ratio"];
    const shown: SortKey[] = ["size", "indexer", "ratio"];
    expect(withMoved(order, shown, "size", 1)).toEqual(["library", "requested", "indexer", "size", "ratio"]);
    expect(withMoved(order, shown, "indexer", 0)).toEqual(["library", "indexer", "size", "requested", "ratio"]);
  });
});

describe("choosing a column", () => {
  it("starts from what automatic shows", async () => {
    const { withColumn } = await openPage();
    expect(withColumn(null, ["name", "size", "ratio"], "library", true)).toEqual(["library", "size", "ratio"]);
    expect(withColumn(null, ["name", "size", "ratio"], "size", false)).toEqual(["ratio"]);
  });

  it("keeps a chosen column that doesn't exist now, and can take away the last one", async () => {
    const { withColumn } = await openPage();
    expect(withColumn(["size", "requested"], ["name", "size"], "ratio", true)).toEqual(["size", "requested", "ratio"]);
    expect(withColumn(["size"], ["name", "size"], "size", false)).toEqual([]);
  });
});
