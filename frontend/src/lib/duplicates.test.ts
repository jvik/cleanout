import { expect, it } from "vitest";
import type { LibraryFolder } from "../api/types.ts";
import { duplicateHint, folderNotes, libraryIds, libraryNames } from "./duplicates.ts";
import { title } from "./testing.ts";

const movies: LibraryFolder = { path: "/mnt/share/movies/A Film (2019)", library: { id: "movies", name: "Movies" }, app: "radarr", in_plex: false };
const kids: LibraryFolder = { path: "/mnt/share/kids/A Film (2019)", library: { id: "kids", name: "Kids" }, app: null, in_plex: true };

it("has every library once", () => {
  expect(libraryNames(title())).toEqual(["Movies"]);
  expect(libraryNames(title({ library: null }))).toEqual([]);
  expect(libraryNames(title({ folders: [movies, kids, movies] }))).toEqual(["Movies", "Kids"]);
  expect(libraryIds(title({ folders: [movies, kids] }))).toEqual(["movies", "movies", "kids"]);
});

it("says who uses each folder", () => {
  expect(folderNotes(movies)).toBe("Movies, used by Radarr, not in Plex");
  expect(folderNotes(kids)).toBe("Kids, shown in Plex");
  expect(folderNotes({ ...kids, in_plex: null })).toBe("Kids");
});

it("explains the mark", () => {
  const hint = duplicateHint({ folders: [movies, kids] });
  expect(hint).toBe(`The same files are in 2 library folders in Movies and Kids:\n${movies.path}\n${kids.path}`);
  expect(duplicateHint({ folders: [movies, movies] })).toMatch(/^The same files are in 2 library folders:\n/);
});
