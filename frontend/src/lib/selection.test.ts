import { describe, expect, it } from "vitest";
import {
  isSeasonSelected,
  keepExisting,
  NOTHING_SELECTED,
  type Selection,
  selectRange,
  selectSeasonRange,
  tickOf,
  toggle,
  toggleAll,
  toggleSeason,
} from "./selection.ts";

const order = ["a", "b", "c", "d", "e"];
const whole = (...ids: string[]): Selection => new Map(ids.map((id) => [id, null]));
const sorted = (selection: Selection) => [...selection.keys()].sort();
const unknown = () => undefined;

it("selects a range from the last one clicked, both ways", () => {
  expect(sorted(selectRange(whole("b"), order, "b", "d"))).toEqual(["b", "c", "d"]);
  expect(sorted(selectRange(whole("d"), order, "d", "b"))).toEqual(["b", "c", "d"]);
});

it("clears a range when the last click cleared", () => {
  const selection = whole("b", "c", "d", "e"); // "a" was just cleared
  expect(sorted(selectRange(selection, order, "a", "c"))).toEqual(["d", "e"]);
});

it("keeps what is selected outside the range", () => {
  expect(sorted(selectRange(whole("a", "d", "elsewhere"), order, "d", "e"))).toEqual(["a", "d", "e", "elsewhere"]);
});

it("selects one when the start of the range is gone", () => {
  expect(sorted(selectRange(NOTHING_SELECTED, order, "filtered-away", "c"))).toEqual(["c"]);
  expect(sorted(selectRange(NOTHING_SELECTED, order, null, "c"))).toEqual(["c"]);
});

it("selects all that match, then none of them, and leaves the rest", () => {
  const all = toggleAll(whole("a", "elsewhere"), ["a", "b"]);
  expect(sorted(all)).toEqual(["a", "b", "elsewhere"]);
  expect(sorted(toggleAll(all, ["a", "b"]))).toEqual(["elsewhere"]);
});

it("never changes the old selection", () => {
  const old = whole("a");
  toggle(old, "b");
  toggleAll(old, order);
  toggleSeason(old, "a", 1, [1, 2]);
  expect([...old]).toEqual([["a", null]]);
});

it("drops what has been deleted", () => {
  const selection = whole("a", "b");
  expect(sorted(keepExisting(selection, (id) => id === "b", unknown))).toEqual(["b"]);
  expect(keepExisting(selection, () => true, unknown)).toBe(selection);
});

describe("seasons", () => {
  const all = [0, 1, 2, 3];
  const some: Selection = new Map([["a", [1, 3]]]);

  it("selects a part of a series", () => {
    const one = toggleSeason(NOTHING_SELECTED, "a", 3, all);
    expect(toggleSeason(one, "a", 1, all).get("a")).toEqual([1, 3]);
    expect(tickOf(some, "a")).toBe("some");
    expect(toggleSeason(one, "a", 3, all).has("a")).toBe(false);
  });

  it("leaves the others when one is taken out of a whole series", () => {
    expect(isSeasonSelected(whole("a"), "a", 2)).toBe(true);
    expect(toggleSeason(whole("a"), "a", 2, all).get("a")).toEqual([0, 1, 3]);
  });

  it("never turns every season into the whole series by itself", () => {
    const every = [0, 2].reduce((selection: Selection, season) => toggleSeason(selection, "a", season, all), some);
    expect(every.get("a")).toEqual(all);
    expect(tickOf(every, "a")).toBe("some");
  });

  it("selects the whole series when only a part was", () => {
    expect(tickOf(toggle(some, "a"), "a")).toBe("all");
    expect(toggleAll(some, ["a"]).get("a")).toBeNull();
  });

  it("selects a range", () => {
    expect(selectSeasonRange(new Map([["a", [1]]]), "a", all, 1, 3).get("a")).toEqual([1, 2, 3]);
    expect(selectSeasonRange(some, "a", all, 2, 0).get("a")).toEqual([3]);
  });

  it("drops the ones that have been deleted, and waits when it doesn't know", () => {
    expect(keepExisting(some, () => true, () => [0, 3]).get("a")).toEqual([3]);
    expect(keepExisting(some, () => true, () => [0]).has("a")).toBe(false);
    expect(keepExisting(some, () => true, unknown)).toBe(some);
    expect(keepExisting(some, () => true, () => all)).toBe(some);
  });
});
