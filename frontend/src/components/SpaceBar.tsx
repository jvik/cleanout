import type { Location, Title } from "../api/types.ts";
import { bytes, count } from "../lib/format.ts";
import { totalSize } from "../lib/filter.ts";
import { LOCATION_HELP, LOCATION_LABEL, LOCATIONS } from "../lib/words.ts";
import { Size } from "./bits.tsx";
import { Glyph } from "./Glyph.tsx";

interface Props {
  titles: Title[]; // What matches all the other filters
  chosen: Location[];
  onChange: (locations: Location[]) => void;
}

/** Where the space is, and the filter for it. */
export function SpaceBar({ titles, chosen, onChange }: Props) {
  const parts = LOCATIONS.map((location) => {
    const here = titles.filter((title) => title.location === location);
    return { location, amount: here.length, size: totalSize(here) };
  });

  function toggle(location: Location) {
    onChange(chosen.includes(location) ? chosen.filter((other) => other !== location) : [...chosen, location]);
  }

  return (
    <section className="space" aria-label="Space by location">
      {/* The same choices as the buttons below, for the mouse. */}
      <div className={`space-bar ${chosen.length > 0 ? "has-choice" : ""}`} aria-hidden="true">
        {parts
          .filter((part) => part.size > 0)
          .map((part) => (
            <div
              key={part.location}
              className={`space-part is-${part.location} ${chosen.includes(part.location) ? "is-chosen" : ""}`}
              style={{ flexGrow: part.size }}
              title={`${LOCATION_LABEL[part.location]}: ${bytes(part.size)}`}
              onClick={() => toggle(part.location)}
            />
          ))}
      </div>
      <div className="space-legend">
        {parts.map((part) => (
          <button
            key={part.location}
            type="button"
            className="space-choice"
            aria-pressed={chosen.includes(part.location)}
            disabled={part.amount === 0 && !chosen.includes(part.location)}
            title={LOCATION_HELP[part.location]}
            onClick={() => toggle(part.location)}
          >
            <Glyph location={part.location} />
            <span className="space-name">{LOCATION_LABEL[part.location]}</span>
            {part.amount > 0 ? (
              <>
                <span className="space-size">
                  <Size value={part.size} />
                </span>
                <span className="space-count quiet">{count(part.amount)}</span>
              </>
            ) : (
              <span className="space-none">None</span>
            )}
          </button>
        ))}
      </div>
    </section>
  );
}
