import { describe, expect, it } from "vitest";
import { type Filters, hasFilters, isPresetOn, makeFilter, NO_FILTERS, PRESETS, type Preset, togglePreset } from "./filter.ts";
import { title, torrent, viewed } from "./testing.ts";

const NOW = Date.parse("2026-06-15T12:00:00Z");

function matches(filters: Partial<Filters>, patch: Parameters<typeof title>[0]): boolean {
  return makeFilter({ ...NO_FILTERS, ...filters }, NOW)(title(patch));
}

describe("search", () => {
  it("ignores case and accents, in any order", () => {
    expect(matches({ text: "AMELIE" }, { name: "Amélie" })).toBe(true);
    expect(matches({ text: "blabaer" }, { name: "Blåbærskogen" })).toBe(true);
    expect(matches({ text: "2019 film" }, {})).toBe(true);
    expect(matches({ text: "film 1999" }, {})).toBe(false);
    expect(matches({ text: "東京" }, { name: "東京の静かな夜" })).toBe(true);
  });

  it("finds the name of a torrent, but not the folders above a title", () => {
    expect(matches({ text: "x264-grp" }, { torrents: [torrent({ name: "Something.x264-GRP" })] })).toBe(true);
    expect(matches({ text: "share" }, {})).toBe(false);
  });
});

describe("last viewed", () => {
  const never = { watch: viewed(null) };
  const old = { watch: viewed("2025-01-01T00:00:00Z") };
  const recent = { watch: viewed("2026-06-01T00:00:00Z") };
  const unknown = { watch: viewed(null, { state: "not_in_plex" }) };

  it("tells never from long ago", () => {
    expect(matches({ viewed: { never: true, months: null } }, never)).toBe(true);
    expect(matches({ viewed: { never: true, months: null } }, old)).toBe(false);
    expect(matches({ viewed: { never: false, months: 12 } }, old)).toBe(true);
    expect(matches({ viewed: { never: false, months: 12 } }, never)).toBe(false);
  });

  it("can take both", () => {
    const either = { viewed: { never: true, months: 12 } };
    expect([never, old, recent].map((patch) => matches(either, patch))).toEqual([true, true, false]);
  });

  it("doesn't count what Plex doesn't know as never", () => {
    expect(matches({ viewed: { never: true, months: 3 } }, unknown)).toBe(false);
    expect(matches({ viewed: "not_in_plex" }, unknown)).toBe(true);
  });
});

describe("torrents", () => {
  it("counts a queued torrent as what it is waiting to do", () => {
    const waiting = { torrents: [torrent({ state: "queued", progress: 1 })] };
    expect(matches({ torrent: "seeding" }, waiting)).toBe(true);
    expect(matches({ torrent: "downloading" }, waiting)).toBe(false);
  });

  it("needs every torrent to have met its goal", () => {
    const mixed = { torrents: [torrent(), torrent({ goal_met: false })] };
    expect(matches({ goalMet: true }, mixed)).toBe(false);
    expect(matches({ goalMet: false }, mixed)).toBe(true);
    expect(matches({ goalMet: false }, { torrents: [] })).toBe(false);
  });

  it("finds titles without any", () => {
    expect(matches({ torrent: "none" }, {})).toBe(true);
    expect(matches({ torrent: "none" }, { torrents: [torrent()] })).toBe(false);
  });
});

describe("the other filters", () => {
  it("takes several libraries, and leaves out what is in none", () => {
    expect(matches({ libraries: ["kids", "movies"] }, {})).toBe(true);
    expect(matches({ libraries: ["kids"] }, {})).toBe(false);
    expect(matches({ libraries: ["movies"] }, { library: null })).toBe(false);
  });

  it("finds a title by any of its folders", () => {
    const folder = { path: "/mnt/share/movies/A Film (2019)", library: { id: "movies", name: "Movies" }, app: null, in_plex: null };
    const kids = { ...folder, path: "/mnt/share/kids/Another Name (2019)", library: { id: "kids", name: "Kids" } };
    const twice = { folders: [folder, kids] };
    expect([["movies"], ["kids"], ["concerts"]].map((libraries) => matches({ libraries }, twice))).toEqual([true, true, false]);
    expect(matches({ text: "another name" }, twice)).toBe(true);
    expect([twice, {}].map((patch) => matches({ duplicates: true }, patch))).toEqual([true, false]);
  });

  it("combines all of them", () => {
    const filters: Partial<Filters> = { minGb: 5, locations: ["library"], addedMonths: 12, viewed: { never: true, months: null } };
    expect(matches(filters, {})).toBe(true);
    expect(matches(filters, { size: 4e9 })).toBe(false);
    expect(matches(filters, { location: "copied" })).toBe(false);
    expect(matches(filters, { added_at: "2026-01-01T00:00:00Z" })).toBe(false);
  });

  it("says neither monitored nor ended without Radarr and Sonarr", () => {
    for (const filters of [{ monitored: true }, { monitored: false }, { ended: true }, { ended: false }]) {
      expect(matches(filters, { arr: null })).toBe(false);
    }
    const arr = { app: "sonarr", monitored: false, quality: null, ended: true } as const;
    expect(matches({ monitored: false, ended: true }, { arr })).toBe(true);
  });

  it("can leave out the location, to show what each would give", () => {
    const filter = makeFilter({ ...NO_FILTERS, locations: ["copied"], minGb: 5 }, NOW, "locations");
    expect(filter(title())).toBe(true);
    expect(filter(title({ size: 1e9 }))).toBe(false);
  });
});

describe("presets", () => {
  const preset = (label: string) => PRESETS.find((candidate) => candidate.label === label) as Preset;

  it("turns on, and off again without touching the other filters", () => {
    const start = { ...NO_FILTERS, minGb: 10 };
    const on = togglePreset(preset("Never watched"), start);
    expect(isPresetOn(preset("Never watched"), on)).toBe(true);
    expect(isPresetOn(preset("Not watched for a year"), on)).toBe(false);
    expect(togglePreset(preset("Never watched"), on)).toEqual(start);
  });

  it("finds old versions", () => {
    expect(matches(preset("Old versions").patch, { related_id: "other" })).toBe(true);
    expect(matches(preset("Old versions").patch, {})).toBe(false);
  });
});

it("knows when nothing is filtered", () => {
  expect(hasFilters({ ...NO_FILTERS, text: " " })).toBe(false);
  expect(hasFilters({ ...NO_FILTERS, oldVersions: true })).toBe(true);
});
