import type { Title } from "../api/types.ts";
import { bytes } from "../lib/format.ts";
import { type Stretch, stretchesOfTitle } from "../lib/space.ts";

interface TrackProps {
  stretches: Stretch[];
  place: "library" | "downloads";
  chosen?: boolean; // Will be deleted from here. Left out when nothing is being deleted
  files?: number;
}

/**
 * One place as a bar. The bars for the library and the downloads have the same scale, so a file that is
 * in both is at the same spot in both, with a band between them.
 */
export function Track({ stretches, place, chosen, files = 1 }: TrackProps) {
  const total = totalOf(stretches);
  const isHere = (stretch: Stretch) => (place === "library" ? stretch.inLibrary : stretch.inDownloads);
  return (
    <div className={`track is-${place}`} aria-hidden="true">
      {stretches.map((stretch, index) => {
        const both = stretch.inLibrary && stretch.inDownloads;
        const kind = both ? "linked" : place === "library" ? "library" : "downloads";
        const fate = chosen === undefined ? "" : chosen ? "is-going" : "is-staying";
        return (
          <div key={index} className={`track-slot ${both ? "is-both" : ""}`} style={{ width: `${(stretch.size / total) * 100}%` }}>
            {isHere(stretch) && <div className={`track-bar is-${kind} ${fate} ${stretch.heldElsewhere ? "is-held" : ""}`} />}
            {both && place === "downloads" && stretch.size / total > 0.4 && (
              <span className="track-note">{files > 1 ? "same files" : "same file"}</span>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** What is free afterwards: only where no place has the file any more. */
export function FreedTrack({ stretches }: { stretches: Stretch[] }) {
  const total = totalOf(stretches);
  return (
    <div className="track is-freed" aria-hidden="true">
      {stretches.map((stretch, index) => (
        <div key={index} className="track-slot" style={{ width: `${(stretch.size / total) * 100}%` }}>
          {stretch.freed > 0 && <div className="track-bar is-free" style={{ width: `${(stretch.freed / stretch.size) * 100}%` }} />}
          {stretch.freed < stretch.size && <div className="track-bar is-kept" />}
        </div>
      ))}
    </div>
  );
}

function totalOf(stretches: Stretch[]): number {
  return stretches.reduce((sum, stretch) => sum + stretch.size, 0) || 1;
}

/** Where the space of one title is, in words and as bars. */
export function SpaceOfTitle({ title }: { title: Title }) {
  const { library_only, linked, downloads_only, duplicate } = title.sizes;
  const stretches = stretchesOfTitle(title.sizes);
  const inLibrary = library_only + linked;
  const inDownloads = linked + downloads_only;
  return (
    <div className="space-of-title">
      <div className="track-row">
        <span>Library</span>
        <Track stretches={stretches} place="library" />
        <span className="numeric">{inLibrary > 0 ? bytes(inLibrary) : "None"}</span>
      </div>
      <div className="track-row">
        <span>Downloads</span>
        <Track stretches={stretches} place="downloads" files={title.kind === "movie" ? 1 : title.file_count} />
        <span className="numeric">{inDownloads > 0 ? bytes(inDownloads) : "None"}</span>
      </div>
      <p>{spaceSentence(title, linked, library_only, downloads_only, duplicate)}</p>
    </div>
  );
}

function spaceSentence(title: Title, linked: number, libraryOnly: number, downloadsOnly: number, duplicate: number): string {
  const total = bytes(title.size);
  if (duplicate > 0) return `${bytes(duplicate)} of the ${total} is a second copy of what is in the library.`;
  if (title.has_symlinks) return `${total}. The library has a symlink to the download, not a file of its own.`;
  if (linked === 0) return `${total}, in one place.`;
  if (libraryOnly + downloadsOnly < title.size * 0.01) {
    return `${total} once, although it is in both places. It is only freed when both are gone.`;
  }
  return `${total} in all. ${bytes(linked)} of it is in both places, and is only freed when both are gone.`;
}
