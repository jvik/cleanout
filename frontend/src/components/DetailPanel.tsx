import { type ReactNode, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Season, Title, TitleDetail, Torrent } from "../api/types.ts";
import { folderNotes, libraryNames } from "../lib/duplicates.ts";
import { totalSize } from "../lib/filter.ts";
import {
  bySeason,
  type DownloadEntry,
  type FileEntry,
  fileName,
  folderOf,
  type SeasonContent,
  torrentsOutsideDownloads,
} from "../lib/files.ts";
import { bytes, duration, exactDate, exactTime, listOf, plural, relativeDate, relativeTime } from "../lib/format.ts";
import { otherHosts } from "../lib/indexers.ts";
import { viewedText } from "../lib/requests.ts";
import type { DetailEntry } from "../lib/tree.ts";
import { APP_NAME, LOCATION_LABEL, seasonName, seasonsPhrase, TORRENT_STATE } from "../lib/words.ts";
import { CopyButton, type Goal, LastViewed, ServerText, Size, TitleRatio, TorrentRatio } from "./bits.tsx";
import { LocationLabel } from "./Glyph.tsx";
import { Icon } from "./Icon.tsx";
import { Modal } from "./Modal.tsx";
import { SpaceOfTitle } from "./Tracks.tsx";

interface Props {
  title: Title;
  entry: DetailEntry | undefined;
  onRetry: () => void;
  related: Title[]; // The library title it is an old version of, or its old versions
  chosen: readonly number[] | null | undefined; // Seasons, the whole title, or nothing
  modal: boolean; // On a phone it covers the list
  goal: Goal;
  now: number;
  onSelect: () => void;
  onSelectSeason: (season: number) => void;
  onDelete: (seasons: number[] | null) => void;
  onCleanUp: () => void; // Only the extra folders
  onOpen: (title: Title | string) => void;
  onClose: () => void;
}

export function DetailPanel(props: Props) {
  const content = <PanelContent key={props.title.id} {...props} />;
  if (props.modal) {
    return (
      <Modal labelledBy="detail-name" className="sheet" onClose={props.onClose}>
        {content}
      </Modal>
    );
  }
  return (
    <aside className="panel" aria-labelledby="detail-name">
      {content}
    </aside>
  );
}

function PanelContent(props: Props) {
  const { title, entry, chosen, related, goal, now, onSelect, onDelete, onOpen, onClose } = props;
  const { detail, error } = entry ?? { detail: null, error: null };
  const selected = chosen === null;

  return (
    <>
      <header className="panel-head">
        <div>
          <h2 id="detail-name" tabIndex={-1} data-initial-focus>
            {title.name} {title.year && <span className="quiet">{title.year}</span>}
          </h2>
          <p className="quiet">
            {[listOf(libraryNames(title)) || "Not in a library", title.arr?.quality ?? title.resolution].filter(Boolean).join(", ")}
          </p>
        </div>
        <button type="button" className="icon-button" aria-label="Close" title="Close (Escape)" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      <div className="panel-actions">
        <button type="button" className="danger-quiet" onClick={() => onDelete(null)}>
          Delete…
        </button>
        <button type="button" aria-pressed={selected} onClick={onSelect}>
          {selected ? "Selected" : "Select"}
        </button>
      </div>

      <div className="panel-body">
        <SpaceOfTitle title={title} />
        {title.folders.length > 0 && <Duplicate title={title} onCleanUp={props.onCleanUp} />}
        {related.map((other) => (
          <p key={other.id} className="related">
            {title.related_id === other.id ? "This is an old version. The one in the library takes " : "An old version is still in the downloads, and takes "}
            {bytes(other.size)}.{" "}
            <button type="button" className="link" onClick={() => onOpen(other)}>
              {title.related_id === other.id ? "Show it" : "Show the old one"}
            </button>
          </p>
        ))}
        <Facts title={title} goal={goal} now={now} />
        {error && (
          <p className="problem">
            {error}{" "}
            <button type="button" className="link" onClick={props.onRetry}>
              Try again
            </button>
          </p>
        )}
        {!detail && !error && <p className="quiet loading">Reading the files…</p>}
        {detail && (
          <Contents
            detail={detail}
            chosen={chosen}
            goal={goal}
            now={now}
            onSelectSeason={props.onSelectSeason}
            onDelete={onDelete}
            onOpen={onOpen}
          />
        )}
      </div>
    </>
  );
}

/** The same files in several folders. They take up no more space, but one folder is enough. */
function Duplicate({ title, onCleanUp }: { title: Title; onCleanUp: () => void }) {
  const { folders, cleanup_problem: problem } = title;
  return (
    <div className="duplicate">
      <h3>
        <Icon name="warning" />
        Duplicate: in {folders.length} library folders
      </h3>
      <p>What is the same file in them takes up space only once. “Delete…” takes all of the folders.</p>
      <ul>
        {folders.map((folder, index) => (
          <li key={folder.path}>
            <span className="path-line">
              <code>{folder.path}</code>
              <CopyButton text={folder.path} />
            </span>
            <span className="quiet">{folderNotes(folder)}</span>
            {!problem && <span className="duplicate-fate">{index === 0 ? "Stays when you clean up" : "Extra"}</span>}
          </li>
        ))}
      </ul>
      {problem ? (
        <p>
          Cleanout can't clean this up for you: <ServerText text={problem} />
        </p>
      ) : (
        <button type="button" onClick={onCleanUp}>
          Clean up the duplicate…
        </button>
      )}
    </div>
  );
}

function Facts({ title, goal, now }: { title: Title; goal: Goal; now: number }) {
  const { watch, arr } = title;
  const facts: [string, ReactNode][] = [];
  if (watch.state !== "unknown") {
    facts.push([
      "Last viewed",
      <>
        <LastViewed watch={watch} now={now} />
        {watch.last_viewed_at && (
          <span className="quiet">
            , {exactTime(watch.last_viewed_at)}, {plural(watch.plays, "play")}
          </span>
        )}
      </>,
    ]);
  }
  if (watch.episodes_watched !== null) {
    facts.push(["Watched", `${watch.episodes_watched} of ${plural(watch.episodes_total ?? 0, "episode")}`]);
  }
  if (title.added_at) {
    facts.push([
      "Added",
      <>
        {relativeDate(title.added_at, now)}
        <span className="quiet">, {exactDate(title.added_at)}</span>
      </>,
    ]);
  }
  if (title.torrents.length > 0) {
    facts.push([
      "Ratio",
      <>
        <TitleRatio title={title} goal={goal} />
        {title.torrents.length > 1 && <span className="quiet"> over {title.torrents.length} torrents</span>}
      </>,
    ]);
  }
  if (title.requests.length > 0) {
    facts.push(["Requested by", <Requests key="requests" title={title} now={now} />]);
  }
  if (arr) {
    const notes = [arr.monitored ? "monitored" : "not monitored"];
    if (arr.ended !== null) notes.push(arr.ended ? "the series has ended" : "the series continues");
    facts.push([APP_NAME[arr.app], notes.join(", ").replace(/^./, (first) => first.toUpperCase())]);
  }
  if (title.path && title.folders.length === 0) {
    facts.push([
      "Folder",
      <span className="path-line">
        <code>{title.path}</code>
        <CopyButton text={title.path} />
      </span>,
    ]);
  }
  return (
    <dl className="facts">
      {facts.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The seasons only when somebody asked for some of them. */
function Requests({ title, now }: { title: Title; now: number }) {
  return (
    <ul className="requests">
      {title.requests.map((request, index) => (
        <li key={index}>
          {request.by}
          {request.at && (
            <span className="quiet" title={exactDate(request.at)}>
              , {relativeDate(request.at, now)}
            </span>
          )}
          {request.seasons && <span>, {seasonsPhrase(request.seasons)}</span>}
          <span className={request.viewed === null ? "request-viewed quiet" : "request-viewed"}>{viewedText(request)}</span>
        </li>
      ))}
    </ul>
  );
}

interface ContentsProps {
  detail: TitleDetail;
  chosen: readonly number[] | null | undefined;
  goal: Goal;
  now: number;
  onSelectSeason: (season: number) => void;
  onDelete: (seasons: number[] | null) => void;
  onOpen: (id: string) => void;
}

function Contents(props: ContentsProps) {
  const { detail, goal, now, onOpen } = props;
  const content = useMemo(() => bySeason(detail), [detail]);
  const rest = content.get(null);
  const withSeasons = detail.seasons.length > 0;
  const outside = torrentsOutsideDownloads(detail);
  return (
    <>
      {outside.length > 0 && (
        <section>
          <h3>{plural(outside.length, "torrent")} straight from the library</h3>
          <p className="quiet">
            {outside.length === 1 ? "It uses" : "They use"} the files in the library folder, so deleting those also removes{" "}
            {outside.length === 1 ? "the torrent" : "the torrents"}.
          </p>
          <ul className="downloads">
            {outside.map((torrent) => (
              <li key={torrent.hash}>
                <div className="download-name">
                  <span className="file-name" title={torrent.name}>
                    {torrent.name}
                  </span>
                  <Size value={torrent.size} />
                </div>
                <TorrentRow torrent={torrent} goal={goal} now={now} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {withSeasons && <Seasons {...props} content={content} />}
      {rest && rest.downloads.length > 0 && (
        <section>
          <h3>{withSeasons ? "Downloads with several seasons" : plural(rest.downloads.length, "download")}</h3>
          <Downloads entries={rest.downloads} goal={goal} now={now} onOpen={onOpen} />
        </section>
      )}
      {rest && rest.files.length > 0 && (
        <section>
          <h3>{withSeasons ? "Other files" : plural(rest.files.length, "file")}</h3>
          <Files entries={rest.files} />
        </section>
      )}
    </>
  );
}

function Seasons(props: ContentsProps & { content: Map<number | null, SeasonContent> }) {
  const { detail, chosen, content, goal, now, onSelectSeason, onDelete, onOpen } = props;
  const isChosen = (season: Season) => chosen === null || (chosen?.includes(season.number) ?? false);
  const some = chosen ? detail.seasons.filter(isChosen) : [];

  const heading = useRef<HTMLHeadingElement>(null);
  const buttonHasFocus = useRef(false);

  // The button goes away when its seasons are deleted, and would take the focus with it.
  const hasButton = some.length > 0;
  useLayoutEffect(() => {
    if (hasButton || !buttonHasFocus.current) return;
    buttonHasFocus.current = false;
    heading.current?.focus({ preventScroll: true });
  }, [hasButton]);

  return (
    <section>
      <div className="section-head">
        <h3 ref={heading} tabIndex={-1}>
          {plural(detail.seasons.length, "season")}
        </h3>
        {hasButton ? (
          <button
            type="button"
            className="danger-quiet"
            onFocus={() => {
              buttonHasFocus.current = true;
            }}
            onBlur={(event) => {
              // Without a target, it is the button that went away.
              if (event.relatedTarget) buttonHasFocus.current = false;
            }}
            onClick={() => onDelete(some.map(({ number }) => number))}
          >
            Delete {plural(some.length, "season")}, {bytes(totalSize(some))}…
          </button>
        ) : (
          <span className="quiet">{chosen === null ? "Selected with the series" : "Tick the ones you want to delete"}</span>
        )}
      </div>
      <ul className="seasons">
        {detail.seasons.map((season) => (
          <SeasonRow
            key={season.number}
            season={season}
            content={content.get(season.number)}
            chosen={isChosen(season)}
            goal={goal}
            now={now}
            onChoose={() => onSelectSeason(season.number)}
            onOpen={onOpen}
          />
        ))}
      </ul>
    </section>
  );
}

interface SeasonRowProps {
  season: Season;
  content: SeasonContent | undefined;
  chosen: boolean;
  goal: Goal;
  now: number;
  onChoose: () => void;
  onOpen: (id: string) => void;
}

function SeasonRow({ season, content, chosen, goal, now, onChoose, onOpen }: SeasonRowProps) {
  const [open, setOpen] = useState(false);
  const torrents = content?.downloads.flatMap((entry) => entry.torrents) ?? [];
  const short = torrents.filter((torrent) => !torrent.goal_met).length;
  const { episodes_watched } = season.watch;
  return (
    <li className={chosen ? "is-selected" : undefined}>
      <div className="season">
        <input type="checkbox" checked={chosen} onChange={onChoose} aria-label={`Choose ${seasonName(season.number)}`} />
        <button type="button" className="season-open" aria-expanded={open} onClick={() => setOpen(!open)}>
          <span className="season-name">{seasonName(season.number)}</span>
          <LocationLabel location={season.location} compact />
          <span className="quiet season-watched">
            {episodes_watched === null ? (
              plural(season.episode_count, "episode")
            ) : (
              <>
                {episodes_watched} of {season.episode_count}
                <span className="season-word"> watched</span>
              </>
            )}
          </span>
          <span className="season-ratio">
            {torrents.length > 0 && season.ratio_min !== null && (
              <TorrentRatio
                goal={goal}
                torrent={{ ratio: season.ratio_min, goal_met: short === 0, seeding_seconds: Math.min(...torrents.map((t) => t.seeding_seconds)) }}
              />
            )}
          </span>
          <Size value={season.size} />
          <Icon name="chevron" />
        </button>
      </div>
      {open && content && (
        <div className="season-content">
          {content.downloads.length > 0 && (
            <>
              <h4>
                {plural(content.downloads.length, "download")}
                {torrents.length > 0 && (
                  <span className="quiet">
                    , {short === 0 ? "all have met their seeding goal" : `${short} of ${plural(torrents.length, "torrent")} not at the goal`}
                  </span>
                )}
              </h4>
              <Downloads entries={content.downloads} goal={goal} now={now} onOpen={onOpen} />
            </>
          )}
          <h4>{plural(content.files.length, "file")}</h4>
          <Files entries={content.files} />
        </div>
      )}
    </li>
  );
}

function Downloads({ entries, goal, now, onOpen }: { entries: DownloadEntry[]; goal: Goal; now: number; onOpen: (id: string) => void }) {
  return (
    <ul className="downloads">
      {entries.map(({ download, torrents }) => (
        <li key={download.id}>
          <div className="download-name">
            <span className="file-name" title={download.path}>
              {fileName(download.path)}
            </span>
            <CopyButton text={download.path} />
            <Size value={download.size} />
          </div>
          {download.shared_with.length > 0 && (
            <p className="shared-with">
              Also has files from{" "}
              {download.shared_with.map((other, index) => (
                <span key={other.id}>
                  {index > 0 && ", "}
                  <button type="button" className="link" onClick={() => onOpen(other.id)}>
                    {other.name}
                  </button>
                </span>
              ))}
            </p>
          )}
          {torrents.length === 0 && <p className="quiet">No torrent</p>}
          {torrents.map((torrent) => (
            <TorrentRow key={torrent.hash} torrent={torrent} goal={goal} now={now} />
          ))}
        </li>
      ))}
    </ul>
  );
}

function TorrentRow({ torrent, goal, now }: { torrent: Torrent; goal: Goal; now: number }) {
  const hosts = otherHosts(torrent);
  const hint = [
    hosts.length > 0 && `Tracker: ${hosts.join(", ")}`,
    torrent.last_active_at && `Last active ${relativeTime(torrent.last_active_at, now)}`,
  ].filter(Boolean);
  return (
    <div className="torrent">
      <span>{torrent.state === "downloading" ? `Downloading ${Math.floor(torrent.progress * 100)}%` : TORRENT_STATE[torrent.state]}</span>
      <TorrentRatio torrent={torrent} goal={goal} />
      <span>{duration(torrent.seeding_seconds)}</span>
      <span className="quiet" title={hint.join("\n") || undefined}>
        {torrent.indexer ?? "Indexer not known"}
      </span>
      {torrent.error && (
        <p className="problem">
          <Icon name="warning" />
          {torrent.error}
        </p>
      )}
    </div>
  );
}

/** Names of the same file stand under each other, tied together by a bracket. */
function Files({ entries }: { entries: FileEntry[] }) {
  return (
    <ul className="files">
      {entries.map((entry) => (
        <li key={entry.key}>
          <div className="file-head">
            <LocationLabel location={entry.location} compact />
            <span>{whatItIs(entry)}</span>
            <Size value={entry.size} />
          </div>
          <ul className={entry.names.length > 1 ? "names is-same" : "names"}>
            {entry.names.map((file) => (
              <FilePath key={file.path} path={file.path} place={file.place} note={file.state === "symlink" ? "symlink" : undefined} />
            ))}
          </ul>
          {entry.namesElsewhere > 0 && (
            <p className="problem">
              <Icon name="warning" />
              It has {plural(entry.namesElsewhere, "more name")} elsewhere on the disk, so deleting it here frees nothing.
            </p>
          )}
        </li>
      ))}
    </ul>
  );
}

function whatItIs(entry: FileEntry): string {
  if (entry.symlink === "broken") return "Symlink to something that is gone";
  // On its own it leads to a folder, or to a file that belongs to something else.
  if (entry.symlink === "ok") return entry.names.length > 1 ? "One file, and a symlink to it" : "Symlink";
  const copy = entry.location === "copied" ? "A copy of a file in the library" : null;
  if (entry.names.length > 1) return `${copy ?? "One file"} with ${entry.names.length} names`;
  if (copy) return copy;
  return LOCATION_LABEL[entry.location];
}

function FilePath({ path, place, note }: { path: string; place: "library" | "downloads"; note?: string }) {
  return (
    <li className={`name-line is-${place}`}>
      <span className="name-place">
        {place === "library" ? "Library" : "Downloads"}
        {note && `, ${note}`}
      </span>
      <span className="name-path">
        <span className="quiet">{folderOf(path)}</span>
        <wbr />
        {fileName(path)}
      </span>
      <CopyButton text={path} />
    </li>
  );
}
