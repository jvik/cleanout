import { type ReactNode, type Ref, useState } from "react";
import type { TitlesResponse } from "../api/types.ts";
import { type Filters, hasFilters, NO_FILTERS, type TorrentFilter } from "../lib/filter.ts";
import { bytes, count } from "../lib/format.ts";
import type { IndexerCount } from "../lib/indexers.ts";
import type { Sort, SortKey } from "../lib/sort.ts";
import { formatRequested, formatViewed, parseRequested, parseViewed } from "../lib/url.ts";
import type { Column } from "./columns.ts";
import { Icon } from "./Icon.tsx";
import { Popover } from "./Popover.tsx";

/** What there is to filter on in this view. Without Radarr there is nothing to say about monitoring. */
export interface Features {
  libraries: TitlesResponse["libraries"];
  watch: boolean;
  torrents: boolean;
  monitored: boolean;
  ended: boolean;
  indexers: boolean;
  requesters: string[]; // Everyone who asked for something here
}

interface Props {
  filters: Filters;
  onChange: (patch: Partial<Filters>, how?: "push" | "replace") => void;
  features: Features;
  indexers: IndexerCount[]; // With how many titles each would give, along with the other filters
  noun: string; // "12 films"
  size: number;
  total: number;
  searchRef: Ref<HTMLInputElement>;
  narrow: boolean;
  sort: Sort;
  columns: Column[];
  onSort: (sort: Sort) => void;
}

const MONTHS = [3, 6, 12, 24];
const MONTH_LABEL: Record<number, string> = { 3: "3 months", 6: "6 months", 12: "a year", 24: "2 years", 36: "3 years" };
const SIZES = [1, 5, 10, 20, 50, 100];

const monthsText = (months: number) => MONTH_LABEL[months] ?? `${months} months`;

/** An address can hold a value that isn't among the usual ones. */
function withCurrent(usual: number[], current: number | null): number[] {
  return current === null || usual.includes(current) ? usual : [...usual, current].sort((a, b) => a - b);
}

export function FilterBar(props: Props) {
  const { filters, onChange, features, indexers, noun, size, total, searchRef, narrow, sort, columns, onSort } = props;
  const [expanded, setExpanded] = useState(false);
  const inMore = [filters.goalMet, filters.indexer, filters.addedMonths, filters.monitored, filters.ended].filter((value) => value !== null).length;
  const outside = [filters.viewed, filters.torrent, filters.minGb, filters.requested].filter((value) => value !== null).length;
  const { requested } = filters;
  const chosen = requested !== null && typeof requested !== "string" ? [requested.by] : [];
  const requesters = [...new Set([...features.requesters, ...(features.requesters.length > 0 ? chosen : [])])];
  const active = inMore + outside + (filters.libraries.length > 0 ? 1 : 0);

  const choices = (
    <>
      {features.libraries.length > 1 && <LibraryFilter filters={filters} onChange={onChange} libraries={features.libraries} />}
      {features.watch && (
        <Choice
          label="Last viewed"
          any="Any time"
          value={filters.viewed === null ? "" : formatViewed(filters.viewed)}
          onChange={(value) => onChange({ viewed: parseViewed(value) })}
        >
          <option value="never">Never</option>
          <optgroup label="Watched, but not for">
            {withCurrent(MONTHS, viewedMonths(filters, false)).map((months) => (
              <option key={months} value={`over-${months}`}>
                More than {monthsText(months)} ago
              </option>
            ))}
          </optgroup>
          <optgroup label="Never, or not for">
            {withCurrent(MONTHS, viewedMonths(filters, true)).map((months) => (
              <option key={months} value={`never-or-over-${months}`}>
                Never, or over {monthsText(months)} ago
              </option>
            ))}
          </optgroup>
          <option value="not-in-plex">Not in Plex</option>
        </Choice>
      )}
      {features.torrents && (
        <Choice
          label="Torrents"
          any="Any"
          value={filters.torrent ?? ""}
          onChange={(value) => onChange({ torrent: (value || null) as TorrentFilter | null })}
        >
          <option value="seeding">Seeding</option>
          <option value="stopped">Stopped</option>
          <option value="downloading">Downloading</option>
          <option value="error">Error</option>
          <option value="none">None</option>
        </Choice>
      )}
      {requesters.length > 0 && (
        <Choice
          label="Requested by"
          any="Any"
          value={filters.requested === null ? "" : formatRequested(filters.requested)}
          onChange={(value) => onChange({ requested: parseRequested(value) })}
        >
          {requesters.map((name) => (
            <option key={name} value={formatRequested({ by: name })}>
              {name}
            </option>
          ))}
          <option value="anyone">Somebody</option>
          <option value="nobody">Nobody</option>
        </Choice>
      )}
      <Choice
        label="Size"
        any="Any"
        value={filters.minGb === null ? "" : String(filters.minGb)}
        onChange={(value) => onChange({ minGb: value ? Number(value) : null })}
      >
        {withCurrent(SIZES, filters.minGb).map((gb) => (
          <option key={gb} value={gb}>
            Over {gb} GB
          </option>
        ))}
      </Choice>
    </>
  );

  const more = (
    <>
      {features.torrents && (
        <YesOrNo label="Seeding goal" yes="Met" no="Not met" value={filters.goalMet} onChange={(goalMet) => onChange({ goalMet })} />
      )}
      {features.indexers && (
        <Choice label="Indexer" any="Any" value={filters.indexer ?? ""} onChange={(value) => onChange({ indexer: value || null })}>
          {indexers.map(({ name, amount }) => (
            <option key={name} value={name}>
              {name} ({count(amount)})
            </option>
          ))}
          {/* From an old address. */}
          {filters.indexer !== null && !indexers.some(({ name }) => name === filters.indexer) && (
            <option value={filters.indexer}>{filters.indexer} (0)</option>
          )}
        </Choice>
      )}
      <Choice
        label="Added"
        any="Any time"
        value={filters.addedMonths === null ? "" : String(filters.addedMonths)}
        onChange={(value) => onChange({ addedMonths: value ? Number(value) : null })}
      >
        {withCurrent([1, ...MONTHS, 36], filters.addedMonths).map((months) => (
          <option key={months} value={months}>
            More than {months === 1 ? "a month" : monthsText(months)} ago
          </option>
        ))}
      </Choice>
      {features.monitored && (
        <YesOrNo label="Monitored" yes="Yes" no="No" value={filters.monitored} onChange={(monitored) => onChange({ monitored })} />
      )}
      {features.ended && (
        <YesOrNo label="Series" yes="Ended" no="Continuing" value={filters.ended} onChange={(ended) => onChange({ ended })} />
      )}
    </>
  );

  return (
    <div className="filters" role="search">
      <div className="search">
        <Icon name="search" />
        <input
          ref={searchRef}
          type="search"
          placeholder="Search"
          aria-label="Search"
          autoComplete="off"
          spellCheck={false}
          value={filters.text}
          onChange={(event) => onChange({ text: event.target.value }, "replace")}
        />
        <kbd aria-hidden="true">/</kbd>
      </div>
      {narrow ? (
        <button type="button" className="filters-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {active > 0 ? `Filters (${active})` : "Filters"}
          <Icon name="chevron" />
        </button>
      ) : (
        <>
          {choices}
          <Popover button={inMore > 0 ? `More filters (${inMore})` : "More filters"} className={inMore > 0 ? "is-set" : ""}>
            <div className="more-filters">{more}</div>
          </Popover>
        </>
      )}
      <p className="matches" role="status">
        <strong>{bytes(size)}</strong> in {noun}
        {hasFilters(filters) && <span className="quiet"> of {count(total)}</span>}
      </p>
      {hasFilters(filters) && (
        <button type="button" className="text-button" onClick={() => onChange(NO_FILTERS)}>
          Clear filters
        </button>
      )}
      {narrow && expanded && (
        <div className="filters-narrow">
          {choices}
          {more}
          <SortChoice sort={sort} columns={columns} onSort={onSort} />
        </div>
      )}
    </div>
  );
}

function viewedMonths(filters: Filters, never: boolean): number | null {
  const { viewed } = filters;
  return viewed !== null && viewed !== "not_in_plex" && viewed.never === never ? viewed.months : null;
}

function Choice({ label, any, value, onChange, children }: { label: string; any: string; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return (
    <label className={`choice ${value ? "is-set" : ""}`}>
      <span>{label}</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{any}</option>
        {children}
      </select>
    </label>
  );
}

function YesOrNo({ label, yes, no, value, onChange }: { label: string; yes: string; no: string; value: boolean | null; onChange: (value: boolean | null) => void }) {
  return (
    <Choice
      label={label}
      any="Any"
      value={value === null ? "" : value ? "yes" : "no"}
      onChange={(next) => onChange(next === "" ? null : next === "yes")}
    >
      <option value="yes">{yes}</option>
      <option value="no">{no}</option>
    </Choice>
  );
}

function LibraryFilter({ filters, onChange, libraries }: Pick<Props, "filters" | "onChange"> & { libraries: Features["libraries"] }) {
  const chosen = libraries.filter((library) => filters.libraries.includes(library.id));
  const text = chosen.length === 0 ? "All" : chosen.length === 1 ? chosen[0]?.name : `${chosen.length} of ${libraries.length}`;
  return (
    <Popover
      className={`library-filter ${chosen.length > 0 ? "is-set" : ""}`}
      button={
        <>
          <span className="choice-label">Library</span>
          <span className="choice-value">{text}</span>
        </>
      }
    >
      <fieldset className="check-list">
        <legend className="sr-only">Libraries</legend>
        {libraries.map((library) => (
          <label key={library.id}>
            <input
              type="checkbox"
              checked={filters.libraries.includes(library.id)}
              onChange={(event) =>
                onChange({
                  libraries: event.target.checked
                    ? [...filters.libraries, library.id]
                    : filters.libraries.filter((id) => id !== library.id),
                })
              }
            />
            {library.name}
          </label>
        ))}
      </fieldset>
      {chosen.length > 0 && (
        <button type="button" className="text-button" onClick={() => onChange({ libraries: [] })}>
          Show all
        </button>
      )}
    </Popover>
  );
}

/** On a phone there are no column headings to sort with. */
function SortChoice({ sort, columns, onSort }: { sort: Sort; columns: Column[]; onSort: (sort: Sort) => void }) {
  return (
    <div className="sort-choice">
      <label className="choice">
        <span>Sort by</span>
        <select value={sort.key} onChange={(event) => onSort({ ...sort, key: event.target.value as SortKey })}>
          {columns.map((column) => (
            <option key={column.key} value={column.key}>
              {column.label}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        className="icon-button"
        aria-label={sort.direction === "asc" ? "Lowest first. Change to highest first" : "Highest first. Change to lowest first"}
        onClick={() => onSort({ ...sort, direction: sort.direction === "asc" ? "desc" : "asc" })}
      >
        <Icon name={sort.direction === "asc" ? "up" : "down"} />
      </button>
    </div>
  );
}
