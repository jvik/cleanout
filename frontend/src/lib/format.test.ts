import { describe, expect, it } from "vitest";
import { bytes, duration, listOf, plural, ratio, relativeDate, relativeTime } from "./format.ts";

const plain = (text: string) => text.replaceAll("\u00a0", " ");

describe("bytes", () => {
  it.each([
    [0, "0 B"],
    [999, "999 B"],
    [61_204, "61 KB"],
    [940e6, "940 MB"],
    [84.24e9, "84.2 GB"],
    [999.94e9, "999.9 GB"],
    [999.96e9, "1.00 TB"], // Not "1000.0 GB"
    [1.236e12, "1.24 TB"],
  ])("%d is %s", (value, text) => {
    expect(plain(bytes(value))).toBe(text);
  });
});

describe("ratio", () => {
  it("never rounds up to a goal that isn't met", () => {
    expect(ratio(0.999)).toBe("0.99");
    expect(ratio(1)).toBe("1.00");
  });

  it("keeps decimals that can't be represented exactly", () => {
    expect(ratio(1.15)).toBe("1.15");
    expect(ratio(0.29)).toBe("0.29");
  });

  it("has fewer decimals when it is large", () => {
    expect([ratio(24.78), ratio(412.9)]).toEqual(["24.7", "412"]);
  });
});

describe("dates", () => {
  const now = new Date(2026, 5, 15, 12).getTime();
  const at = (...date: [number, number, number, number?]) => new Date(...date).toISOString();

  it.each([
    [at(2026, 5, 15, 1), "today"],
    [at(2026, 5, 14, 23), "yesterday"],
    [at(2026, 5, 5), "10 days ago"],
    [at(2026, 4, 10), "5 weeks ago"],
    [at(2026, 2, 15), "3 months ago"],
    [at(2026, 2, 16), "2 months ago"],
    [at(2024, 6, 1), "23 months ago"],
    [at(2023, 5, 1), "3 years ago"],
  ])("%s is %s", (iso, text) => {
    expect(relativeDate(iso, now)).toBe(text);
  });

  it("is finer for what just happened", () => {
    expect(plain(relativeTime(new Date(now - 20_000).toISOString(), now))).toBe("just now");
    expect(plain(relativeTime(new Date(now - 61 * 60_000).toISOString(), now))).toBe("1 hour ago");
  });
});

it("speaks plain English", () => {
  expect(plain(plural(1, "film"))).toBe("1 film");
  expect(plain(plural(1234, "film"))).toBe("1,234 films");
  expect(plain(plural(2, "series", "series"))).toBe("2 series");
  expect(listOf([1])).toBe("1");
  expect(listOf([1, 2, 5])).toBe("1, 2 and 5");
  expect(plain(duration(3 * 86_400 + 5))).toBe("3 days");
  expect(plain(duration(7200))).toBe("2 hours");
});
