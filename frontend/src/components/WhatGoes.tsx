import { memo, type ReactNode, type RefObject, useMemo } from "react";
import type { Plan } from "../api/types.ts";
import { isPartly } from "../lib/deleting.ts";
import { bytes, duration, listOf, plural } from "../lib/format.ts";
import { arrText, everythingThatGoes, fileCounts, type FilePlace, type GoingFolder, type Mark } from "../lib/goes.ts";
import { arrName } from "../lib/words.ts";
import { type Goal, TorrentRatio } from "./bits.tsx";
import { FindInList } from "./FindInList.tsx";
import { Icon } from "./Icon.tsx";

interface Props {
  plan: Plan;
  before: Plan | null; // The plan that was refused. What is different from it is marked
  goal: Goal;
  list: RefObject<HTMLElement | null>;
}

const LONG = 100; // Lines, from where there is a field to find something

/**
 * Everything that would be deleted, by its full name. All of it is in the page, also when it is thousands of
 * files, and nothing hides a part of it. The browser skips the work for what is out of view.
 */
export const WhatGoes = memo(function WhatGoes({ plan, before, goal, list }: Props) {
  const { places, torrents, arr, changes } = useMemo(() => everythingThatGoes(plan, before), [plan, before]);
  const lines = plan.files.length + plan.folders.length + torrents.length + arr.length;
  const going = <T extends { mark: Mark }>(items: T[]) => items.filter(({ mark }) => mark !== "gone").length;
  return (
    <section className="goes" aria-labelledby="goes-title" tabIndex={0} ref={list}>
      <h3 id="goes-title">Everything that goes</h3>
      {plan.folders.length > 0 && <p className="quiet">A folder is only removed when nothing else is left in it.</p>}
      {plan.files.some((file) => !file.frees && !file.symlink) && (
        <p className="quiet">“Frees nothing” means that the file has another name, which stays.</p>
      )}
      {before && <Changes changes={changes} />}
      {lines > LONG && <FindInList list={list} content={plan} />}
      {places.map(({ place, folders }) => (
        <Group key={place ?? "folders"} name={placeName(place)} summary={placeSummary(place, plan, folders)}>
          {folders.map((folder) => (
            <Folder key={folder.path} folder={folder} />
          ))}
        </Group>
      ))}
      {torrents.length > 0 && (
        <Group name="Transmission" summary={plural(going(torrents), "torrent")}>
          <ul>
            {torrents.map(({ torrent, mark }) => (
              <li key={torrent.hash} className={`goes-line ${lineClass(mark)}`}>
                <span className="goes-name">{torrent.name}</span>
                <MarkText mark={mark} />
                <span className="quiet">{duration(torrent.seeding_seconds)}</span>
                <TorrentRatio torrent={torrent} goal={goal} />
              </li>
            ))}
          </ul>
        </Group>
      )}
      {arr.length > 0 && (
        <Group name={arrName(arr.map(({ action }) => action.app))} summary={plural(going(arr), "title")}>
          <ul>
            {arr.map(({ action, mark }, index) => (
              <li key={index} className={`goes-line ${lineClass(mark)}`}>
                <span className="goes-name">{action.title}</span>
                <MarkText mark={mark} />
                {action.year !== null && <span className="quiet">{action.year}</span>}
                <span className="quiet">{arrText(action)}</span>
              </li>
            ))}
          </ul>
        </Group>
      )}
    </section>
  );
});

function Group({ name, summary, children }: { name: string; summary: string; children: ReactNode }) {
  return (
    <section className="goes-group">
      <h4>
        {name} <span className="quiet">{summary}</span>
      </h4>
      {children}
    </section>
  );
}

function Folder({ folder }: { folder: GoingFolder }) {
  const { path, goes, mark, files } = folder;
  const at = path.lastIndexOf("/") + 1;
  return (
    // About how high it is, for the scrollbar, until it has been drawn.
    <div className="goes-folder" style={{ containIntrinsicBlockSize: `auto ${34 + files.length * 24}px` }}>
      <div className={`goes-line ${lineClass(mark)}`}>
        <Icon name="folder" />
        <code className="goes-path">
          <span className="quiet">{path.slice(0, at)}</span>
          {path.slice(at)}
        </code>
        <MarkText mark={mark} />
        <span className={goes ? "" : "quiet"}>{goes ? "Folder goes" : "Folder stays"}</span>
      </div>
      {files.length > 0 && (
        <ul>
          {files.map(({ file, name, mark: fileMark }) => (
            <li key={name} className={`goes-line ${lineClass(fileMark)}`}>
              <code className="goes-name">{name}</code>
              <MarkText mark={fileMark} />
              {file.symlink ? (
                <span className="goes-kind">Symlink</span>
              ) : (
                <>
                  {!file.frees && <span className="goes-kind">Frees nothing</span>}
                  <span className="numeric">{bytes(file.size)}</span>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const lineClass = (mark: Mark) => (mark ? `is-${mark}` : "");

const MARK = { new: "New", changed: "Changed", gone: "No longer goes" } as const;

function MarkText({ mark }: { mark: Mark }) {
  return mark && <strong className="goes-mark">{MARK[mark]}</strong>;
}

/** In a list of thousands, nobody would find the one line that is new. */
function Changes({ changes }: { changes: ReturnType<typeof everythingThatGoes>["changes"] }) {
  return (
    <div className="goes-changes">
      <h4>Different from the last plan</h4>
      {changes.length === 0 ? (
        <p>Nothing in this list has another name or size.</p>
      ) : (
        <ul>
          {changes.map(({ mark, text }, index) => (
            <li key={index} className={`goes-line ${lineClass(mark)}`}>
              <code className="goes-name">{text}</code>
              <MarkText mark={mark} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function placeName(place: FilePlace): string {
  if (place === null) return "Other folders";
  return place === "library" ? "Library" : "Downloads";
}

function placeSummary(place: FilePlace, plan: Plan, folders: GoingFolder[]): string {
  const files = plan.files.filter((file) => file.place === place);
  const counts = listOf(fileCounts(files, folders.filter(({ goes }) => goes).length));
  if (!place) return counts;
  // The server counts a file with two names in the same place once.
  const size = isPartly(place, plan) ? files.reduce((sum, file) => sum + file.size, 0) : plan.places[place].bytes;
  return size > 0 ? `${counts}, ${bytes(size)}` : counts;
}
