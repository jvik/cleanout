import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { Plan, PlanRequest } from "../api/types.ts";
import { makePlan } from "../mock/derive.ts";
import { addHuge, addMany, addOthers, buildWorld } from "../mock/fixture.ts";
import { WhatGoes } from "./WhatGoes.tsx";

const now = Date.parse("2027-01-01T12:00:00Z");
const nothingWrong = { torrentsDown: false, radarrDown: false, shareAway: false };
const goal = { min_ratio: 1, min_days: 14 };

const ENTITIES: Record<string, string> = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#x27;": "'" };
const textOf = (html: string) => html.replace(/<[^>]*>/g, "").replace(/&[^;]+;/g, (entity) => ENTITIES[entity] ?? entity);

/** What a person can read in the page, without asking the code that sorted it. */
function read(plan: Plan, before: Plan | null = null) {
  const html = renderToStaticMarkup(<WhatGoes plan={plan} before={before} goal={goal} list={{ current: null }} />);
  const files = new Set<string>();
  const folders = new Map<string, string>();
  for (const block of html.split('<div class="goes-folder"').slice(1)) {
    const own = block.split("</section>")[0] ?? "";
    const path = textOf(/<code class="goes-path">(.*?)<\/code>/s.exec(own)?.[1] ?? "");
    folders.set(path, textOf(own.split("<ul>")[0]?.replace(/^[^>]*>/, "") ?? ""));
    for (const [, name] of own.matchAll(/<code class="goes-name">(.*?)<\/code>/gs)) files.add(`${path}/${textOf(name ?? "")}`);
  }
  const names = [...html.matchAll(/<span class="goes-name">(.*?)<\/span>/gs)].map(([, name]) => textOf(name ?? ""));
  return { html, files, folders, names };
}

it("shows every file, symlink, folder, torrent and title, with the full name and nothing folded away", () => {
  const builder = buildWorld(now);
  addMany(builder, 500);
  addOthers(builder, 50);
  addHuge(builder);
  const { world } = builder;
  const everything: PlanRequest = {
    items: [...world.titles.keys()].map((id) => ({ id, seasons: null })),
    places: ["library", "downloads", "torrents", "arr"],
    include_shared: true,
    only_duplicates: false,
  };
  const plan = makePlan(world, everything, nothingWrong, "p", now).plan;
  expect(plan.title_count).toBeGreaterThan(500);
  expect(plan.files.length).toBeGreaterThan(3000);
  expect(plan.files.some((file) => file.symlink)).toBe(true);

  const { html, files, folders, names } = read(plan);
  expect(plan.files.filter((file) => !files.has(file.path))).toEqual([]);
  expect(files.size).toBe(plan.files.length);
  expect(plan.folders.filter((path) => !folders.get(path)?.endsWith("Folder goes"))).toEqual([]);
  expect([...folders].filter(([, text]) => text.endsWith("Folder goes"))).toHaveLength(plan.folders.length);
  const expected = [...plan.torrents.map((torrent) => torrent.name), ...plan.arr.map((action) => action.title)];
  expect(names.toSorted()).toEqual(expected.toSorted());
  expect(html).not.toContain("<details");
});

it("is right for a few seasons and single places too", () => {
  const { world } = buildWorld(now);
  const series = [...world.titles.values()].filter((title) => title.kind === "tv");
  for (const places of [["library"], ["downloads"], ["library", "downloads", "torrents", "arr"]] as PlanRequest["places"][]) {
    for (const { id } of series) {
      const request = { items: [{ id, seasons: [1] }], places, include_shared: false, only_duplicates: false };
      const plan = makePlan(world, request, nothingWrong, "p", now).plan;
      const { files, folders } = read(plan);
      expect([...files].toSorted()).toEqual(plan.files.map((file) => file.path).toSorted());
      for (const path of plan.folders) expect(folders.get(path)).toMatch(/Folder goes$/);
    }
  }
});

it("marks what is different, and shows what stays after all without counting it", () => {
  const { world } = buildWorld(now);
  const title = [...world.titles.values()].find(({ name }) => name === "Low Tide");
  const items = [{ id: title?.id ?? "", seasons: null }];
  const request: PlanRequest = { items, places: ["library", "downloads"], include_shared: false, only_duplicates: false };
  const before = makePlan(world, request, nothingWrong, "p", now).plan;
  const [first, second, ...rest] = before.files as [Plan["files"][0], Plan["files"][0], ...Plan["files"]];
  const added = { ...second, path: `${second.path}.new.srt` };
  const plan = { ...before, files: [{ ...first, size: first.size + 1 }, added, ...rest] };
  const { html } = read(plan, before);
  const [changes = ""] = html.split('<section class="goes-group">').slice(0, 1);
  const lines = changes.split("<li").slice(1).map(textOf);
  expect(lines).toEqual([
    expect.stringContaining(`${first.path}Changed`),
    expect.stringContaining(`${added.path}New`),
    expect.stringContaining(`${second.path}No longer goes`),
  ]);
  expect(textOf(html)).toContain(`Library 2 files and 1 folder`.replaceAll(/(\d) /g, "$1\u00a0"));
});
