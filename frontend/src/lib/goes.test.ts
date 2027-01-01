import { describe, expect, it } from "vitest";
import type { Plan } from "../api/types.ts";
import { arrText, everythingThatGoes, planCounts } from "./goes.ts";
import { plan } from "./testing.ts";

const file = (path: string, patch: Partial<Plan["files"][number]> = {}): Plan["files"][number] => ({
  path,
  size: 1e9,
  place: path.startsWith("/DL") ? "downloads" : "library",
  frees: true,
  symlink: false,
  ...patch,
});
const shape = (goes: ReturnType<typeof everythingThatGoes>) =>
  goes.places.map(({ place, folders }) => [place, folders.map((folder) => [folder.path, folder.goes, folder.files.map(({ name }) => name)])]);

describe("everything that goes", () => {
  it("is by place and folder, with a folder right before what is in it", () => {
    const files = [file("/m/X 2/b10.mkv"), file("/m/X 2/b9.mkv"), file("/m/X/Subs/en.srt"), file("/m/X/a.mkv"), file("/DL/loose.mkv")];
    expect(shape(everythingThatGoes(plan({}, { files, folders: ["/m/X/Subs", "/m/X", "/m/X 2"] })))).toEqual([
      ["library", [["/m/X", true, ["a.mkv"]], ["/m/X/Subs", true, ["en.srt"]], ["/m/X 2", true, ["b9.mkv", "b10.mkv"]]]],
      ["downloads", [["/DL", false, ["loose.mkv"]]]],
    ]);
  });

  it("leaves out no folder, also when it is empty", () => {
    const folders = ["/s/Show/Season 1", "/s/Show/Empty", "/s/Show", "/somewhere/else"];
    expect(shape(everythingThatGoes(plan({}, { files: [file("/s/Show/Season 1/e1.mkv")], folders })))).toEqual([
      ["library", [["/s/Show", true, []], ["/s/Show/Empty", true, []], ["/s/Show/Season 1", true, ["e1.mkv"]]]],
      [null, [["/somewhere/else", true, []]]],
    ]);
  });
});

it("finds what is new, gone and changed in all four lists", () => {
  const remove = { app: "radarr", title: "A", year: 1995, action: "remove", seasons: null } as const;
  const torrent = { hash: "1", name: "T1", ratio: 1, seeding_seconds: 1, goal_met: true, state: "seeding" } as const;
  const old = plan({}, { files: [file("/m/a"), file("/m/b"), file("/m/c")], folders: ["/m"], torrents: [torrent], arr: [remove] });
  const next = plan({}, {
    files: [file("/m/a", { frees: false }), file("/m/c"), file("/m/d")],
    torrents: [{ ...torrent, ratio: 2 }, { ...torrent, hash: "2", name: "T2" }],
    arr: [remove, remove],
  });
  expect(everythingThatGoes(next, old).changes).toEqual([
    { mark: "changed", text: "/m/a" },
    { mark: "new", text: "/m/d" },
    { mark: "gone", text: "/m/b" },
    { mark: "gone", text: "/m" },
    { mark: "new", text: "T2" },
    { mark: "new", text: "A (1995): Removed from Radarr, and put on its exclusion list" },
  ]);
  expect(everythingThatGoes(old, old).changes).toEqual([]);
  expect(everythingThatGoes(next).changes).toEqual([]);
});

it("counts everything, and says what Sonarr is told", () => {
  const action = { app: "sonarr", title: "S", year: null, action: "unmonitor", seasons: [2, 1] } as const;
  const all = plan({}, { files: [file("/m/a"), file("/m/b", { symlink: true, size: 0 })], folders: ["/m"], arr: [{ ...action, seasons: [2, 1] }] });
  expect(planCounts(all).join(", ").replaceAll("\u00a0", " ")).toBe("1 file, 1 symlink, 1 folder, 1 title in Sonarr");
  expect(arrText({ ...action, seasons: [2, 1] })).toBe("Sonarr stops monitoring seasons 1 and 2");
});
