import { expect, it } from "vitest";
import type { Title } from "../api/types.ts";
import { DEFAULT_SORT, nextSort, type Sort, sortTitles } from "./sort.ts";
import { title, viewed } from "./testing.ts";

function order(titles: Title[], key: Sort["key"], direction: Sort["direction"]): string[] {
  return sortTitles(titles, { key, direction }).map((item) => item.id);
}

it("sorts by size, the largest first, unless told otherwise", () => {
  const titles = [title({ id: "small", size: 1e9 }), title({ id: "large", size: 9e9 })];
  expect(sortTitles(titles, DEFAULT_SORT).map((item) => item.id)).toEqual(["large", "small"]);
});

it("puts never before any date, and unknown last both ways", () => {
  const titles = [
    title({ id: "unknown", watch: viewed(null, { state: "unknown" }) }),
    title({ id: "recent", watch: viewed("2026-05-01T00:00:00Z") }),
    title({ id: "never", watch: viewed(null) }),
    title({ id: "old", watch: viewed("2020-05-01T00:00:00Z") }),
  ];
  expect(order(titles, "viewed", "asc")).toEqual(["never", "old", "recent", "unknown"]);
  expect(order(titles, "viewed", "desc")).toEqual(["recent", "old", "never", "unknown"]);
});

it("sorts names as people do, with numbers by value", () => {
  const names = ["alien 2", "Alien 10", "Élan", "Zebra"];
  const titles = names.map((name) => title({ id: name, name })).reverse();
  expect(order(titles, "name", "asc")).toEqual(names);
});

it("compares resolutions as numbers", () => {
  const titles = ["720p", "2160p", null, "1080p"].map((resolution) => title({ id: String(resolution), resolution }));
  expect(order(titles, "resolution", "desc")).toEqual(["2160p", "1080p", "720p", "null"]);
});

it("breaks ties with the size", () => {
  const titles = [title({ id: "small", size: 1e9 }), title({ id: "large", size: 9e9 })];
  expect(order(titles, "location", "asc")).toEqual(["large", "small"]);
});

it("turns around on the second click", () => {
  const first = nextSort(DEFAULT_SORT, "ratio");
  expect(first).toEqual({ key: "ratio", direction: "desc" });
  expect(nextSort(first, "ratio").direction).toBe("asc");
  expect(nextSort(DEFAULT_SORT, "size").direction).toBe("asc");
});
