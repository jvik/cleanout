import type { Plan, PlanPlace, Title } from "../api/types.ts";
import { isPartly } from "./deleting.ts";

/**
 * A stretch of bytes on the disk, and which places have a name for it. Drawn as two bars above each
 * other, a linked stretch is in both, and it is only freed when it is gone from both.
 */
export interface Stretch {
  size: number;
  inLibrary: boolean;
  inDownloads: boolean;
  freed: number; // How much of it the plan frees
  heldElsewhere: boolean; // Another name, outside what was chosen, keeps it on the disk
}

export function stretchesOfTitle(sizes: Title["sizes"]): Stretch[] {
  return nonEmpty([
    { size: sizes.library_only, inLibrary: true, inDownloads: false, freed: 0, heldElsewhere: false },
    { size: sizes.linked, inLibrary: true, inDownloads: true, freed: 0, heldElsewhere: false },
    { size: sizes.downloads_only, inLibrary: false, inDownloads: true, freed: 0, heldElsewhere: false },
  ]);
}

/**
 * The library and the downloads for the bars, with `selected` only when all of it goes. A plan that only
 * takes the symlinks from the library doesn't say how much else is there, so that is from an earlier one.
 */
function filePlaces(plan: Plan, library: PlanPlace | null) {
  const chosen = (place: "library" | "downloads") => plan.places[place].selected && !isPartly(place, plan);
  return {
    library: { ...((plan.places.library.forced && library) || plan.places.library), selected: chosen("library") },
    downloads: { ...plan.places.downloads, selected: chosen("downloads") },
  };
}

/**
 * What only one place has is what it frees alone. The rest of it has another name: in the other place,
 * or, when that place has less, somewhere outside the plan.
 */
export function stretchesOfPlan(plan: Plan, wholeLibrary: PlanPlace | null = null): Stretch[] {
  const { library, downloads } = filePlaces(plan, wholeLibrary);
  const libraryOnly = Math.min(library.frees_alone, library.bytes);
  const downloadsOnly = Math.min(downloads.frees_alone, downloads.bytes);
  const libraryRest = library.bytes - libraryOnly;
  const downloadsRest = downloads.bytes - downloadsOnly;
  const linked = Math.min(libraryRest, downloadsRest);

  const freedLibrary = library.selected ? libraryOnly : 0;
  const freedDownloads = downloads.selected ? downloadsOnly : 0;
  // The server knows best how much of the linked part is really freed.
  const freedLinked = clamp(plan.freed_bytes - freedLibrary - freedDownloads, 0, linked);

  return nonEmpty([
    { size: libraryOnly, inLibrary: true, inDownloads: false, freed: freedLibrary, heldElsewhere: false },
    { size: libraryRest - linked, inLibrary: true, inDownloads: false, freed: 0, heldElsewhere: true },
    { size: linked, inLibrary: true, inDownloads: true, freed: freedLinked, heldElsewhere: false },
    { size: downloadsRest - linked, inLibrary: false, inDownloads: true, freed: 0, heldElsewhere: true },
    { size: downloadsOnly, inLibrary: false, inDownloads: true, freed: freedDownloads, heldElsewhere: false },
  ]);
}

/** What stays on the disk although it is deleted from one place, and the choice that would free it. */
export interface Kept {
  size: number;
  by: "library" | "downloads" | "shared";
}

export function keptByChoice(plan: Plan, wholeLibrary: PlanPlace | null = null): Kept | null {
  const { library, downloads } = filePlaces(plan, wholeLibrary);
  const stretches = stretchesOfPlan(plan, wholeLibrary);
  const left = (wanted: (stretch: Stretch) => boolean) =>
    stretches.filter(wanted).reduce((sum, stretch) => sum + stretch.size - stretch.freed, 0);

  if (library.selected !== downloads.selected) {
    const size = left((stretch) => stretch.inLibrary && stretch.inDownloads);
    if (size > 0) return { size, by: library.selected ? "downloads" : "library" };
  }
  if (library.selected && plan.shared.some((entry) => !entry.included)) {
    const size = left((stretch) => stretch.inLibrary && stretch.heldElsewhere);
    if (size > 0) return { size, by: "shared" };
  }
  return null;
}

/** Subtitles and posters next to a film of 40 GB would only be specks. */
function nonEmpty(stretches: Stretch[]): Stretch[] {
  const total = stretches.reduce((sum, stretch) => sum + stretch.size, 0);
  return stretches.filter((stretch) => stretch.size > total * 0.002);
}

function clamp(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), high);
}
