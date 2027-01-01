// What stands in each column, for every sort of row.
import type { ReactNode } from "react";
import type { TitleRequest, Watch } from "../api/types.ts";
import { duplicateHint, libraryNames } from "../lib/duplicates.ts";
import { exactDate, plural, relativeDate } from "../lib/format.ts";
import { indexersIn, indexersText } from "../lib/indexers.ts";
import { neverWatchedByThem, peopleIn, requestsForSeason, requestText } from "../lib/requests.ts";
import { rowTorrentSummary } from "../lib/torrents.ts";
import type { EpisodeRow, RowTorrents, SeasonRow, TitleRow, TorrentRow, TreeRow } from "../lib/tree.ts";
import { episodeCode, seasonName, seasonsText } from "../lib/words.ts";
import { type Goal, LastViewed, RowRatio, Size, TitleRatio, TorrentRatio } from "./bits.tsx";
import type { Column } from "./columns.ts";
import { LocationLabel } from "./Glyph.tsx";
import { Icon } from "./Icon.tsx";

export type ContentRow = Exclude<TreeRow, { type: "message" }>;

interface Context {
  goal: Goal;
  now: number;
}

const NO_PACKS: RowTorrents["packs"] = new Map();

/** For the name of the buttons and the checkboxes. */
export function rowName(row: ContentRow): string {
  switch (row.type) {
    case "title":
      return row.title.name;
    case "season":
      return `${seasonText(row)} of ${row.title.name}`;
    case "episode":
      return episodeCode(row.episode.season, row.episode.episodes) || row.episode.file_name;
    case "torrent":
      return row.torrent.name;
  }
}

function seasonText(row: SeasonRow): string {
  return row.content.number === null ? "Season not known" : seasonName(row.content.number);
}

const EMPTY_FOR_A_TORRENT: Column["key"][] = ["library", "resolution", "location"];

/** A torrent has nothing in some columns. When they are next to the name, its long name gets their room. */
export function columnsOf(row: ContentRow, columns: Column[], scrolls: boolean): { column: Column; span: number }[] {
  const each = columns.map((column) => ({ column, span: 1 }));
  // The name stays in place when the table scrolls sideways, and would cover the other columns if it were wide.
  if (row.type !== "torrent" || scrolls) return each;
  const next = columns.findIndex(({ key }) => key !== "name" && !EMPTY_FOR_A_TORRENT.includes(key));
  const span = next === -1 ? columns.length : next;
  return each.slice(0, 1).map(({ column }) => ({ column, span })).concat(each.slice(span));
}

export function cell(column: Column, row: ContentRow, { goal, now }: Context): ReactNode {
  switch (column.key) {
    case "name":
      return <Name row={row} />;
    case "library":
      return row.type === "title" && libraryNames(row.title).join(", ");
    case "resolution":
      return row.type === "title" ? row.title.resolution : row.type === "episode" && row.episode.resolution;
    case "location": {
      const location = locationOf(row);
      return location && <LocationLabel location={location} compact={column.compact} />;
    }
    case "size":
      return <Size value={sizeOf(row)} />;
    case "viewed": {
      const watch = watchOf(row);
      return watch && <LastViewed watch={watch} now={now} />;
    }
    case "watched":
      return <Watched row={row} />;
    case "requested":
      return <RequestedBy requests={requestsOf(row)} now={now} />;
    case "indexer":
      return <Indexer torrents={torrentsOf(row)} />;
    case "torrents":
      return <TorrentSummary torrents={torrentsOf(row)} />;
    case "ratio":
      return <Ratio row={row} goal={goal} />;
    case "added":
      if (row.type !== "title" || !row.title.added_at) return null;
      return <span title={exactDate(row.title.added_at)}>{relativeDate(row.title.added_at, now)}</span>;
  }
}

/** Two lines on a phone: the name and size, and then what decides whether it can go. */
export function NarrowCells({ row, goal, now, columns }: Context & { row: ContentRow; columns: Column[] }) {
  const has = (key: Column["key"]) => columns.some((column) => column.key === key);
  const location = locationOf(row);
  const watch = watchOf(row);
  return (
    <div className="narrow-lines">
      <div className="narrow-line">
        <Name row={row} />
        <Size value={sizeOf(row)} />
      </div>
      <div className="narrow-line is-second">
        {location && <LocationLabel location={location} />}
        {has("viewed") && watch && watch.state !== "not_in_plex" && <LastViewed watch={watch} now={now} />}
        {row.type === "torrent" && <TorrentSummary torrents={torrentsOf(row)} />}
        {has("ratio") && (
          <>
            {isOnlyPack(row) && <span className="pack-word">Pack</span>}
            <Ratio row={row} goal={goal} />
          </>
        )}
      </div>
    </div>
  );
}

/** The ratio that is shown is a pack's. In the table, the column with the torrents says it. */
function isOnlyPack(row: ContentRow): boolean {
  if (row.type !== "season" && row.type !== "episode") return false;
  const { all, packs } = torrentsOf(row);
  return all.length === 1 && packs.size === 1;
}

function locationOf(row: ContentRow) {
  if (row.type === "title") return row.title.location;
  if (row.type === "season") return row.content.location;
  return row.type === "episode" ? row.episode.location : null;
}

function sizeOf(row: ContentRow): number {
  if (row.type === "title") return row.title.size;
  if (row.type === "season") return row.content.size;
  return row.type === "episode" ? row.episode.size : row.torrent.size;
}

function watchOf(row: ContentRow): Watch | null {
  if (row.type === "title") return row.title.watch;
  if (row.type === "season") return row.content.watch;
  return row.type === "episode" ? row.episode.watch : null;
}

function torrentsOf(row: ContentRow): RowTorrents {
  if (row.type === "season") return row.content.torrents;
  if (row.type === "episode") return row.torrents;
  if (row.type === "title") return { all: row.title.torrents, packs: NO_PACKS };
  return { all: [row.torrent], packs: row.episodes > 1 ? new Map([[row.torrent.hash, row.episodes]]) : NO_PACKS };
}

function requestsOf(row: ContentRow): TitleRequest[] {
  if (row.type === "title") return row.title.requests;
  return row.type === "season" ? requestsForSeason(row.title.requests, row.content.number) : [];
}

function Name({ row }: { row: ContentRow }) {
  switch (row.type) {
    case "title":
      return <TitleName row={row} />;
    case "season":
      return <Names name={seasonText(row)} notes={plural(row.content.episodeCount, "episode")} />;
    case "episode":
      return <EpisodeName row={row} />;
    case "torrent":
      return <TorrentName row={row} />;
  }
}

interface NamesProps {
  code?: string;
  name: string;
  hint?: string;
  year?: number | null;
  notes?: string;
  duplicate?: string; // Why it is marked as one
}

function Names({ code, name, hint = name, year, notes, duplicate }: NamesProps) {
  return (
    <span className="title-name">
      <span className="name" title={hint}>
        {code && <span className="name-code">{code} </span>}
        {name}
      </span>
      <span className="name-year">{year}</span>
      <span className="name-notes">
        {duplicate && (
          <span className="name-duplicate" title={duplicate}>
            <Icon name="copy" />
            Duplicate
          </span>
        )}
        {duplicate && notes && ", "}
        {notes}
      </span>
    </span>
  );
}

function TitleName({ row: { title } }: { row: TitleRow }) {
  const notes = [title.kind === "tv" && title.season_count !== null && seasonsText(title.season_count)];
  if (title.arr?.ended != null) notes.push(title.arr.ended ? "ended" : "continuing");
  if (title.related_id !== null) notes.push("old version");
  const duplicate = title.folders.length > 0 ? duplicateHint(title) : undefined;
  return <Names name={title.name} year={title.year} notes={notes.filter(Boolean).join(", ")} duplicate={duplicate} />;
}

function EpisodeName({ row: { episode, copyIn } }: { row: EpisodeRow }) {
  const notes = copyIn ? { library: "in the library", downloads: "in the downloads" }[copyIn] : "";
  const code = episodeCode(episode.season, episode.episodes);
  // A file name has the number in it already.
  if (!episode.title) return <Names name={episode.file_name} notes={notes} />;
  return <Names code={code} name={episode.title} hint={episode.file_name} notes={notes} />;
}

function TorrentName({ row }: { row: TorrentRow }) {
  return <Names name={row.torrent.name} notes={row.episodes > 1 ? plural(row.episodes, "episode") : ""} />;
}

function Watched({ row }: { row: ContentRow }) {
  if (row.type !== "title" && row.type !== "season") return null;
  const watch = row.type === "title" ? row.title.watch : row.content.watch;
  if (watch.episodes_watched === null || watch.episodes_total === null) return null;
  return (
    <span title={`${watch.episodes_watched} of ${watch.episodes_total} episodes watched`}>
      {watch.episodes_watched}
      <span className="quiet"> of {watch.episodes_total}</span>
    </span>
  );
}

function RequestedBy({ requests, now }: { requests: TitleRequest[]; now: number }) {
  const people = peopleIn(requests);
  if (people.length === 0) return null;
  return (
    <span title={requests.map((request) => requestText(request, now)).join("\n")}>
      {people[0]}
      {people.length > 1 && ` +${people.length - 1}`}
      {neverWatchedByThem(requests) && <span className="quiet">, not watched</span>}
    </span>
  );
}

/** The one most of the torrents have, and how many others there are. */
function Indexer({ torrents: { all } }: { torrents: RowTorrents }) {
  if (all.length === 0) return null;
  const [main, ...others] = indexersIn(all);
  if (!main) return <span className="quiet">Not known</span>;
  return (
    <span className="indexer" title={indexersText(all)}>
      <span>{main.name}</span>
      {others.length > 0 && (
        <span className="quiet">
          <span aria-hidden="true">+{others.length}</span>
          <span className="sr-only"> and {others.length} more</span>
        </span>
      )}
    </span>
  );
}

function TorrentSummary({ torrents }: { torrents: RowTorrents }) {
  if (torrents.all.length === 0) return <span className="quiet">None</span>;
  const text = rowTorrentSummary(torrents);
  const failed = torrents.all.find((torrent) => torrent.state === "error");
  const names = torrents.all.slice(0, 5).map((torrent) => torrent.name);
  return (
    <span title={[text, failed?.error, ...names].filter(Boolean).join("\n")} className={failed ? "has-error" : undefined}>
      {failed && <Icon name="warning" />}
      {text}
    </span>
  );
}

function Ratio({ row, goal }: { row: ContentRow; goal: Goal }) {
  if (row.type === "title") return <TitleRatio title={row.title} goal={goal} />;
  if (row.type === "torrent") return <TorrentRatio torrent={row.torrent} goal={goal} />;
  return <RowRatio torrents={torrentsOf(row)} goal={goal} />;
}
