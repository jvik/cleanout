import type { Plan, PlanTorrent } from "../api/types.ts";
import { fileName } from "./files.ts";
import { plural } from "./format.ts";
import { arrName, seasonsPhrase } from "./words.ts";

/** What has happened to a line since the plan that was refused. Something that is gone isn't deleted any more. */
export type Mark = "new" | "gone" | "changed" | null;

export type PlanFile = Plan["files"][number];
export type ArrAction = Plan["arr"][number];

export interface GoingFolder {
  path: string;
  goes: boolean; // False for a folder that only has files that go
  mark: Mark;
  files: { file: PlanFile; name: string; mark: Mark }[];
}

/** Null is for folders that have no files, in them or around them, to tell where they belong. */
export type FilePlace = PlanFile["place"] | null;

export interface Goes {
  places: { place: FilePlace; folders: GoingFolder[] }[];
  torrents: { torrent: PlanTorrent; mark: Mark }[];
  arr: { action: ArrAction; mark: Mark }[];
  changes: { mark: Exclude<Mark, null>; text: string }[];
}

/** Everything in the plan, sorted for reading. `before` is the plan that was refused, to show what is different. */
export function everythingThatGoes(plan: Plan, before: Plan | null = null): Goes {
  const files = compare(plan.files, before?.files, (file) => file.path, (a, b) => a.size === b.size && a.frees === b.frees && a.symlink === b.symlink);
  const folders = compare(plan.folders, before?.folders, (path) => path);
  const torrents = compare(plan.torrents, before?.torrents, (torrent) => torrent.hash).map(([torrent, mark]) => ({ torrent, mark }));
  const arr = compare(plan.arr, before?.arr, (action) => JSON.stringify(action)).map(([action, mark]) => ({ action, mark }));
  torrents.sort((a, b) => collator.compare(a.torrent.name, b.torrent.name));
  arr.sort((a, b) => collator.compare(a.action.app, b.action.app) || collator.compare(a.action.title, b.action.title));

  const changes: Goes["changes"] = [];
  const note = (mark: Mark, text: string) => mark && changes.push({ mark, text });
  for (const [file, mark] of files) note(mark, file.path);
  for (const [path, mark] of folders) note(mark, path);
  for (const { torrent, mark } of torrents) note(mark, torrent.name);
  for (const { action, mark } of arr) note(mark, `${action.title}${action.year ? ` (${action.year})` : ""}: ${arrText(action)}`);

  return { places: byFolder(files, folders), torrents, arr, changes };
}

function byFolder(files: [PlanFile, Mark][], folders: [string, Mark][]): Goes["places"] {
  const inPlan = new Set(folders.map(([path]) => path));
  const placeOf = new Map<string, FilePlace>();
  const groups = new Map<string, GoingFolder>();
  for (const [file, mark] of files) {
    let path = parentOf(file.path);
    const group = groups.get(path) ?? { path, goes: false, mark: null, files: [] };
    group.files.push({ file, name: fileName(file.path), mark });
    groups.set(path, group);
    // The folders around it that go too are in the same place, also those without files of their own.
    placeOf.set(path, file.place);
    for (path = parentOf(path); inPlan.has(path); path = parentOf(path)) placeOf.set(path, file.place);
  }
  for (const [path, mark] of folders) {
    const group = groups.get(path) ?? { path, goes: false, mark: null, files: [] };
    groups.set(path, { ...group, goes: mark !== "gone", mark });
  }

  const places = new Map<FilePlace, { folder: GoingFolder; parts: string[] }[]>([["library", []], ["downloads", []], [null, []]]);
  for (const folder of groups.values()) {
    folder.files.sort((a, b) => collator.compare(a.name, b.name));
    places.get(placeAround(folder.path, placeOf))?.push({ folder, parts: folder.path.split("/") });
  }
  return [...places]
    .filter(([, found]) => found.length > 0)
    .map(([place, found]) => ({ place, folders: found.sort((a, b) => compareParts(a.parts, b.parts)).map(({ folder }) => folder) }));
}

/** An empty folder is where the folders around it are. */
function placeAround(path: string, placeOf: Map<string, FilePlace>): FilePlace {
  for (let at = path; at !== ""; at = parentOf(at)) {
    const place = placeOf.get(at);
    if (place) return place;
  }
  return null;
}

function parentOf(path: string): string {
  return path.slice(0, Math.max(path.lastIndexOf("/"), 0));
}

/** Everything in `now`, and what is only in `before` after that. Two of the same are two. */
function compare<T>(now: T[], before: T[] | undefined, keyOf: (item: T) => string, same: (a: T, b: T) => boolean = () => true): [T, Mark][] {
  if (!before) return now.map((item) => [item, null]);
  const old = Map.groupBy(before, keyOf);
  const marked = now.map((item): [T, Mark] => {
    const previous = old.get(keyOf(item))?.shift();
    return [item, previous === undefined ? "new" : same(previous, item) ? null : "changed"];
  });
  return [...marked, ...[...old.values()].flat().map((item): [T, Mark] => [item, "gone"])];
}

const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

/** A folder right before what is inside it, which comparing the whole paths as text wouldn't give. */
function compareParts(a: string[], b: string[]): number {
  for (let index = 0; index < Math.min(a.length, b.length); index += 1) {
    const order = a[index] === b[index] ? 0 : collator.compare(a[index] ?? "", b[index] ?? "");
    if (order !== 0) return order;
  }
  return a.length - b.length;
}

export function arrText({ app, action, seasons }: ArrAction): string {
  const name = arrName([app]);
  if (action === "remove") return `Removed from ${name}, and put on its exclusion list`;
  return seasons ? `${name} stops monitoring ${seasonsPhrase(seasons)}` : `${name} stops monitoring it`;
}

/** "3 files", "1 symlink" and "2 folders", for those there are any of. */
export function fileCounts(files: PlanFile[], folders: number): string[] {
  const symlinks = files.filter((file) => file.symlink).length;
  const real = files.length - symlinks;
  return [real > 0 && plural(real, "file"), symlinks > 0 && plural(symlinks, "symlink"), folders > 0 && plural(folders, "folder")].filter(
    (text) => text !== false,
  );
}

/** All that goes, counted, for the line next to the button. */
export function planCounts(plan: Plan): string[] {
  const removed = plan.arr.length;
  return [
    ...fileCounts(plan.files, plan.folders.length),
    ...(plan.torrents.length > 0 ? [plural(plan.torrents.length, "torrent")] : []),
    ...(removed > 0 ? [`${plural(removed, "title")} in ${arrName(plan.arr.map(({ app }) => app))}`] : []),
  ];
}
