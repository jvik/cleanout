// Titles that are in several folders of the libraries, as the same files.
import type { LibraryFolder, Title } from "../api/types.ts";
import { listOf } from "./format.ts";
import { APP_NAME } from "./words.ts";

/** The names of the libraries that it is in, each once. */
export function libraryNames(title: Pick<Title, "library" | "folders">): string[] {
  const libraries = title.folders.length > 0 ? title.folders.map(({ library }) => library) : [title.library];
  return [...new Set(libraries.flatMap((library) => (library ? [library.name] : [])))];
}

export function libraryIds(title: Pick<Title, "library" | "folders">): string[] {
  return [title.library, ...title.folders.map(({ library }) => library)].flatMap((library) => (library ? [library.id] : []));
}

/** "Movies, used by Radarr, not in Plex" */
export function folderNotes({ library, app, in_plex }: LibraryFolder): string {
  const notes = [library?.name, app && `used by ${APP_NAME[app]}`, in_plex !== null && (in_plex ? "shown in Plex" : "not in Plex")];
  return notes.filter(Boolean).join(", ");
}

/** For the mark in the list. */
export function duplicateHint({ folders }: Pick<Title, "folders">): string {
  const names = libraryNames({ library: null, folders });
  const where = names.length > 1 ? ` in ${listOf(names)}` : "";
  return [`The same files are in ${folders.length} library folders${where}:`, ...folders.map(({ path }) => path)].join("\n");
}
