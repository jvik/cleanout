import { describe, expect, it } from "vitest";
import { type Filters, makeFilter, NO_FILTERS } from "./filter.ts";
import { neverWatchedByThem, peopleIn, requestsForSeason, requestText } from "./requests.ts";
import { request, title } from "./testing.ts";

const NOW = Date.parse("2026-06-15T12:00:00Z");
const maren = request("maren", { viewed: false, seasons: [2, 1] });
const yuki = request("yuki", { viewed: true });
const other = request("other", { viewed: null, at: null });

it("says who, when, what and whether they have watched it", () => {
  expect(requestText(maren, NOW)).toBe("maren, 5 months ago, seasons 1 and 2. Hasn't watched it.");
  expect(requestText(other, NOW)).toBe("other. Not known if they have watched it.");
});

it("names everyone once", () => {
  expect(peopleIn([maren, yuki, maren])).toEqual(["maren", "yuki"]);
});

it("shows a request on the seasons it names", () => {
  expect(requestsForSeason([maren, yuki], 2)).toEqual([maren]);
  expect(requestsForSeason([maren], 3)).toEqual([]);
  expect(requestsForSeason([maren], null)).toEqual([]);
});

it("only says never watched when that is known for everyone who asked", () => {
  expect(neverWatchedByThem([maren])).toBe(true);
  expect([[], [other], [maren, yuki], [maren, other]].map(neverWatchedByThem)).toEqual([false, false, false, false]);
});

describe("the filters", () => {
  const titles = [[], [maren], [yuki, maren], [other]].map((requests) => title({ requests }));
  const found = (filters: Partial<Filters>) => titles.map(makeFilter({ ...NO_FILTERS, ...filters }, NOW));

  it("finds who requested", () => {
    expect(found({ requested: { by: "maren" } })).toEqual([false, true, true, false]);
    expect(found({ requested: "anyone" })).toEqual([false, true, true, true]);
    expect(found({ requested: "nobody" })).toEqual([true, false, false, false]);
  });

  it("finds what nobody who asked has watched, or one of them", () => {
    expect(found({ notWatchedByThem: true })).toEqual([false, true, false, false]);
    expect(found({ notWatchedByThem: true, requested: { by: "maren" } })).toEqual([false, true, true, false]);
  });
});
