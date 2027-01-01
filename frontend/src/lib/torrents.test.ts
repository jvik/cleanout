import { expect, it } from "vitest";
import type { Torrent } from "../api/types.ts";
import { torrent } from "./testing.ts";
import { goalMet, torrentSummary } from "./torrents.ts";

const states = (...all: Torrent["state"][]) => all.map((state) => torrent({ state }));

it("sums up the torrents of a title in a few words", () => {
  expect(torrentSummary([])).toBe("");
  expect(torrentSummary(states("seeding"))).toBe("Seeding");
  expect(torrentSummary(states("seeding", "seeding", "seeding"))).toBe("3 seeding");
  expect(torrentSummary(states("stopped", "seeding"))).toBe("1 of 2 seeding");
  expect(torrentSummary([torrent({ state: "downloading", progress: 0.429 })])).toBe("Downloading 42%");
});

it("mentions what needs attention first", () => {
  expect(torrentSummary(states("seeding", "error", "stopped"))).toBe("Error in 1 of 3");
  expect(torrentSummary(states("seeding", "downloading"))).toBe("1 of 2 downloading");
});

it("needs every torrent to have met its goal", () => {
  expect(goalMet({ torrents: [] })).toBeNull();
  expect(goalMet({ torrents: [torrent({ goal_met: true }), torrent({ goal_met: false })] })).toBe(false);
});
