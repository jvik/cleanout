import type { Location } from "../api/types.ts";
import { LOCATION_HELP, LOCATION_LABEL } from "../lib/words.ts";

/**
 * Left is the library, right is the downloads. Filled means that it is there, and the bar between them
 * that it is the same file. So it can be told apart without the colours.
 */
export function Glyph({ location }: { location: Location }) {
  const inLibrary = location !== "downloads";
  const inDownloads = location !== "library";
  const joined = location === "linked" || location === "partial";
  return (
    <svg className={`glyph is-${location}`} viewBox="0 0 26 10" width="26" height="10" aria-hidden="true">
      {joined && <path className="glyph-on" d="M9 4h8v2H9z" />}
      <rect className={inLibrary ? "glyph-on" : "glyph-off"} x="0.75" y="0.75" width="8.5" height="8.5" rx="1.5" />
      <rect
        className={inDownloads && location !== "partial" ? "glyph-on" : "glyph-off"}
        x="16.75"
        y="0.75"
        width="8.5"
        height="8.5"
        rx="1.5"
      />
      {location === "partial" && <path className="glyph-on" d="M16.75 5h8.5v2.75a1.5 1.5 0 0 1-1.5 1.5h-5.5a1.5 1.5 0 0 1-1.5-1.5z" />}
    </svg>
  );
}

export function LocationLabel({ location, compact = false }: { location: Location; compact?: boolean }) {
  return (
    <span className="location" title={`${LOCATION_LABEL[location]}. ${LOCATION_HELP[location]}`}>
      <Glyph location={location} />
      <span className={compact ? "sr-only" : undefined}>{LOCATION_LABEL[location]}</span>
    </span>
  );
}
