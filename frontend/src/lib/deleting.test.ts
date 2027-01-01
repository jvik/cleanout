import { describe, expect, it } from "vitest";
import type { Plan } from "../api/types.ts";
import {
  ALL_PLACES,
  type DeleteTarget,
  deleteHeading,
  deleteLabel,
  isEverywhere,
  isPartly,
  itemsNoun,
  planRequest,
  selectedItems,
  someSeasons,
  stuckPlaces,
  targetName,
  tickOf,
  togglePlace,
  torrentsNote,
  wholeTitle,
} from "./deleting.ts";
import { keptByChoice, stretchesOfPlan } from "./space.ts";
import { episode, place, plan, series as makeSeries, title } from "./testing.ts";

const plain = (text: string) => text.replaceAll("\u00a0", " ");
const off = { selected: false };
const arr = { app: "radarr", monitored: true, quality: null, ended: null } as const;
const films: DeleteTarget = { items: [wholeTitle(title({ arr })), wholeTitle(title({ id: "u", arr }))] };
const show = makeSeries([episode(1, 1), episode(2, 1), episode(3, 1), episode(3, 2)]);
const series: DeleteTarget = { items: [someSeasons(show, [3, 1], show)] };
const mixed: DeleteTarget = { items: [wholeTitle(title({ id: "u", kind: "tv" })), ...series.items] };

describe("the button", () => {
  const label = (...args: Parameters<typeof deleteLabel>) => plain(deleteLabel(...args));

  it("says what goes and what is freed", () => {
    expect(label(plan({}, { freed_bytes: 142e9 }), films)).toBe("Delete 2 films, free 142.0 GB");
    expect(label(plan({}, { freed_bytes: 5e9 }), series)).toBe("Delete seasons 1 and 3, free 5.0 GB");
  });

  it("says from where when something stays", () => {
    expect(label(plan({ downloads: place(off) }), films)).toBe("Delete 2 films from the library, free nothing");
    expect(label(plan({ library: place(off) }), films)).toBe("Delete 2 films from the downloads, free nothing");
  });

  it("doesn't mention a place where there is nothing", () => {
    const nothing = place({ available: false, selected: false, count: 0 });
    expect(label(plan({ downloads: nothing }, { freed_bytes: 1e9 }), films)).toBe("Delete 2 films, free 1.0 GB");
  });

  it("is honest when no files go", () => {
    const noFiles = { library: place(off), downloads: place(off) };
    expect(label(plan({ ...noFiles, torrents: place({ count: 3 }) }), films)).toBe("Remove 3 torrents, keep the files");
    expect(label(plan({ ...noFiles, torrents: place(off) }), films)).toBe("Remove 2 films from Radarr");
  });
});

it("asks for everything at first", () => {
  expect(planRequest(series)).toEqual({
    items: [{ id: "t", seasons: [3, 1] }],
    places: ["library", "downloads", "torrents", "arr"],
    include_shared: false,
    only_duplicates: false,
  });
});

describe("only the extra folder", () => {
  const folder = { path: "/mnt/share/movies/A Film (2019)", library: { id: "movies", name: "Movies" }, app: null, in_plex: null };
  const twice: DeleteTarget = { items: [wholeTitle(title({ folders: [folder, folder] }))], onlyDuplicates: true };
  const thrice: DeleteTarget = { items: [wholeTitle(title({ folders: [folder, folder, folder] }))], onlyDuplicates: true };

  it("asks for nothing else", () => {
    expect(planRequest(twice)).toEqual({
      items: [{ id: "t", seasons: null }],
      places: ["library"],
      include_shared: false,
      only_duplicates: true,
    });
  });

  it("never sounds as if the film goes", () => {
    expect(deleteHeading(twice)).toBe("Remove the extra folder of A Film (2019)");
    expect(deleteLabel(plan(), twice)).toBe("Remove the extra folder");
    expect(plain(deleteHeading(thrice))).toBe("Remove 2 extra folders of A Film (2019)");
    expect(deleteHeading({ items: twice.items })).toBe("Delete A Film (2019)");
  });
});

describe("whole series and single seasons together", () => {
  it("names both", () => {
    expect(plain(itemsNoun(mixed.items))).toBe("1 series and 2 seasons");
    expect(targetName(series)).toBe("seasons 1 and 3 of A Series");
    const noFiles = { library: place(off), downloads: place(off), torrents: place(off) };
    expect(plain(deleteLabel(plan(noFiles), mixed))).toBe("Stop monitoring 1 series and 2 seasons");
  });

  it("asks for exactly those", () => {
    expect(planRequest(mixed).items).toEqual([
      { id: "u", seasons: null },
      { id: "t", seasons: [3, 1] },
    ]);
  });

  it("counts only the seasons that are selected", () => {
    const items = selectedItems(
      new Map([["t", [1, 3]], ["gone", null]]),
      (id) => (id === "t" ? show : undefined),
      () => show,
    );
    expect(items.map(({ size }) => size)).toEqual([3e9]);
  });
});

it("isn't everywhere when a service that is down holds something back", () => {
  expect(isEverywhere(plan())).toBe(true);
  expect(isEverywhere(plan({ arr: place({ available: false, selected: false, count: 0 }) }))).toBe(true);
  expect(isEverywhere(plan({ downloads: place({ available: false, selected: false, count: 2 }) }))).toBe(false);
});

it("toggles one place, and keeps the order", () => {
  expect(togglePlace(["library", "arr"], "downloads")).toEqual(["library", "downloads", "arr"]);
  expect(togglePlace(["library", "arr"], "arr")).toEqual(["library"]);
});

describe("the boxes", () => {
  const down = place({ available: false, selected: true, count: 2, reason: "Transmission doesn't answer." });
  const empty = place({ available: false, selected: false, count: 0, reason: "Nothing in the downloads." });

  it("can be unticked when something chosen is impossible now", () => {
    const blocked = plan({ downloads: down, torrents: down });
    expect(tickOf("downloads", blocked, ALL_PLACES)).toBe("on");
    expect(tickOf("downloads", blocked, ["library"])).toBe("off");
    expect(stuckPlaces(blocked)).toEqual(["downloads", "torrents"]);
  });

  it("aren't ticked where there is nothing", () => {
    expect(tickOf("downloads", plan({ downloads: empty }), ALL_PLACES)).toBe("off");
    expect(stuckPlaces(plan({ downloads: empty }))).toEqual([]);
  });

  it("are ticked when another choice forces all of it, and half ticked when it is only some", () => {
    const torrents = [{ hash: "a" }] as Plan["torrents"];
    const all = plan({ torrents: place({ forced: true, count: 1 }) }, { torrents });
    expect([tickOf("torrents", all, ["library"]), isPartly("torrents", all)]).toEqual(["on", false]);
    const some = plan({ torrents: place({ forced: true, count: 3 }) }, { torrents });
    expect([tickOf("torrents", some, ["library"]), isPartly("torrents", some)]).toEqual(["some", true]);
    // The choice shows before the server has answered
    expect(tickOf("torrents", some, ["library", "torrents"])).toBe("on");
  });

  it("only promises that files stay when they do", () => {
    expect(torrentsNote(plan({ library: place(off), downloads: place(off) }))).toBe("Stops the seeding. The files stay.");
    expect(torrentsNote(plan({ downloads: place(off) }))).toBe("Stops the seeding. The downloads stay.");
    expect(torrentsNote(plan({ downloads: empty }))).toBeNull();
    expect(torrentsNote(plan())).toBeNull();
  });
});

describe("a library where only a symlink goes", () => {
  const library = place({ forced: true, count: 1, bytes: 0, frees_alone: 10e9, reason: "A symlink." });

  it("isn't chosen, and the button doesn't promise it", () => {
    const only = plan({ library }, { freed_bytes: 13e9 });
    expect(tickOf("library", only, ["downloads"])).toBe("some");
    expect(isEverywhere(only)).toBe(false);
    expect(plain(deleteLabel(only, films))).toBe("Delete 2 films from the downloads, free 13.0 GB");
  });

  it("still shows what stays, and what the library would free", () => {
    // One film is a symlink to its download of 13 GB. The other is 50 GB, 40 GB of it linked.
    const downloads = place({ bytes: 53e9, frees_alone: 13e9 });
    const whole = place({ bytes: 50e9, frees_alone: 10e9 });
    const only = plan({ library, downloads }, { freed_bytes: 13e9 });
    expect(stretchesOfPlan(only, whole).map(({ size, freed }) => [size, freed])).toEqual([
      [10e9, 0],
      [40e9, 0],
      [13e9, 13e9],
    ]);
    expect(keptByChoice(only, whole)).toEqual({ size: 40e9, by: "library" });
    expect(keptByChoice(only)).toBeNull();
  });
});

describe("the bars", () => {
  // A film with subtitles of its own, linked to a download that also has a sample.
  const library = { bytes: 50e9, frees_alone: 10e9 };
  const downloads = { bytes: 45e9, frees_alone: 5e9 };

  it("frees the linked part only when both are chosen", () => {
    const both = stretchesOfPlan(plan({ library: place(library), downloads: place(downloads) }, { freed_bytes: 55e9 }));
    expect(both.map(({ size, freed }) => [size, freed])).toEqual([
      [10e9, 10e9],
      [40e9, 40e9],
      [5e9, 5e9],
    ]);
    const one = plan({ library: place(library), downloads: place({ ...downloads, ...off }) }, { freed_bytes: 10e9 });
    expect(stretchesOfPlan(one).map(({ freed }) => freed)).toEqual([10e9, 0, 0]);
    expect(keptByChoice(one)).toEqual({ size: 40e9, by: "downloads" });
  });

  it("shows two copies as two files", () => {
    const copy = place({ bytes: 20e9, frees_alone: 20e9 });
    const stretches = stretchesOfPlan(plan({ library: copy, downloads: copy }, { freed_bytes: 40e9 }));
    expect(stretches).toHaveLength(2);
    expect(stretches.some((stretch) => stretch.inLibrary && stretch.inDownloads)).toBe(false);
  });

  it("shows what a name elsewhere keeps", () => {
    const held = plan({ library: place({ bytes: 20e9, frees_alone: 0 }), downloads: place({ available: false, selected: false }) });
    expect(stretchesOfPlan(held)).toEqual([{ size: 20e9, inLibrary: true, inDownloads: false, freed: 0, heldElsewhere: true }]);
    expect(keptByChoice(held)).toBeNull();
  });

  it("points at the shared download when that is what keeps it", () => {
    const shared = { download_path: "/DL/S.Complete", size: 99e9, torrents: [], titles: ["S, season 1"], included: false };
    const places = { library: place({ bytes: 20e9, frees_alone: 0 }), downloads: place({ available: false, selected: false }) };
    expect(keptByChoice(plan(places, { shared: [shared] }))).toEqual({ size: 20e9, by: "shared" });
    expect(keptByChoice(plan(places, { shared: [{ ...shared, included: true }] }))).toBeNull();
  });
});
