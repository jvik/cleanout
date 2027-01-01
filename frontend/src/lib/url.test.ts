import { describe, expect, it } from "vitest";
import { NO_FILTERS } from "./filter.ts";
import { DEFAULT_SORT } from "./sort.ts";
import { formatPage, type PageState, pageFor, parsePage } from "./url.ts";

const START: PageState = { view: "films", filters: NO_FILTERS, sort: DEFAULT_SORT, open: null };

it("has an empty address for the start page", () => {
  expect(formatPage(START)).toBe("");
  expect(parsePage("")).toEqual(START);
});

it("survives a round trip with everything set", () => {
  const page: PageState = {
    view: "series",
    filters: {
      text: "røde & hvite 100%",
      locations: ["copied", "downloads"],
      libraries: ["tv, kids", "anime"],
      viewed: { never: true, months: 12 },
      torrent: "error",
      indexer: "Nord & Bits (no)",
      goalMet: false,
      minGb: 2.5,
      addedMonths: 6,
      monitored: true,
      ended: false,
      requested: { by: "Ola & Kari, by-nobody" },
      notWatchedByThem: true,
      oldVersions: true,
      duplicates: true,
    },
    sort: { key: "watched", direction: "asc" },
    open: "abc/1",
  };
  expect(parsePage(formatPage(page))).toEqual(page);
});

it.each(["never", "over-6", "never-or-over-24", "not-in-plex"])("keeps viewed=%s", (value) => {
  expect(formatPage(parsePage(`?viewed=${value}`))).toBe(`?viewed=${value}`);
});

it.each(["anyone", "nobody", "by-nobody"])("keeps requested=%s", (value) => {
  expect(formatPage(parsePage(`?requested=${value}`))).toBe(`?requested=${value}`);
});

it("ignores what it doesn't understand", () => {
  const page = parsePage("?view=nonsense&location=moon,linked&min_gb=-4&torrent=x&viewed=over-&sort=toString&monitored=1");
  expect(page).toEqual({ ...START, filters: { ...NO_FILTERS, locations: ["linked"] } });
});

describe("changing view", () => {
  it("drops the filters, and a sorting that the view doesn't have", () => {
    expect(pageFor("films", { key: "watched", direction: "asc" })).toEqual(START);
    expect(pageFor("series", { key: "ratio", direction: "asc" }).sort.key).toBe("ratio");
  });
});
