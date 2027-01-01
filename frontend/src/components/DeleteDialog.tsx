import { type ReactNode, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { api } from "../api/client.ts";
import type { Job, Place, Plan, PlanMessage, PlanPlace, PlanTorrent, Status } from "../api/types.ts";
import {
  ALL_PLACES,
  arrLabel,
  type DeleteTarget,
  deleteHeading,
  deleteLabel,
  goingFrom,
  hasSeasons,
  isEverywhere,
  isPartly,
  itemName,
  planRequest,
  stuckPlaces,
  targetNoun,
  tickOf,
  togglePlace,
  torrentsNote,
} from "../lib/deleting.ts";
import { fileName } from "../lib/files.ts";
import { bytes, count, duration, listOf, plural } from "../lib/format.ts";
import { planCounts } from "../lib/goes.ts";
import { type Kept, keptByChoice, stretchesOfPlan } from "../lib/space.ts";
import { kindNoun, placeLabel } from "../lib/words.ts";
import { createPlanner, type Planner, type PlannerState } from "../state/planner.ts";
import { type Goal, ServerText, Size, TorrentRatio } from "./bits.tsx";
import { Icon } from "./Icon.tsx";
import { Modal } from "./Modal.tsx";
import { FreedTrack, Track } from "./Tracks.tsx";
import { useSeen } from "./useSeen.ts";
import { WhatGoes } from "./WhatGoes.tsx";

interface Props {
  target: DeleteTarget;
  status: Status;
  goal: Goal;
  onClose: () => void;
  onStarted: (job: Job) => void;
}

const never = () => () => {};

export function DeleteDialog(props: Props) {
  const [planner, setPlanner] = useState<Planner | null>(null);
  const state = useSyncExternalStore(planner?.subscribe ?? never, () => planner?.getState() ?? null);
  // The answer can be that nothing was deleted, and somebody who had closed this would never know.
  const checking = state?.deleting ?? false;

  // The target stays the same for as long as the dialog is open.
  useEffect(() => {
    const created = createPlanner(api, planRequest(props.target));
    setPlanner(created);
    return () => created.dispose();
  }, [props.target]);

  return (
    <Modal labelledBy="delete-title" className="delete-dialog" onClose={props.onClose} locked={checking}>
      <header className="dialog-head">
        <div>
          <h2 id="delete-title" tabIndex={-1} data-initial-focus>
            {deleteHeading(props.target)}
          </h2>
          {props.target.items.length > 1 && <TitleNames target={props.target} />}
        </div>
        <button type="button" className="icon-button" aria-label="Close" disabled={checking} onClick={props.onClose}>
          <Icon name="close" />
        </button>
      </header>
      {planner && state && <PlanView {...props} planner={planner} state={state} />}
    </Modal>
  );
}

function TitleNames({ target }: { target: DeleteTarget }) {
  const names = target.items.map(itemName);
  if (names.length <= 4) return <p className="title-names">{names.join(", ")}</p>;
  return (
    <details className="title-names">
      <summary>
        {names.slice(0, 2).join(", ")} and {count(names.length - 2)} more
      </summary>
      <ul>
        {target.items.map((item) => (
          <li key={item.title.id}>
            <span>{itemName(item)}</span>
            <Size value={item.size} />
          </li>
        ))}
      </ul>
    </details>
  );
}

function PlanView({ target, status, goal, planner, onClose, onStarted, state }: Props & { planner: Planner; state: PlannerState }) {
  const { plan, request, current, wholeLibrary, deleting, refused } = state;
  const places = request.places;

  // Away from the button, so that one more Enter isn't taken for a yes to the new plan.
  const refusal = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (refused) refusal.current?.focus();
  }, [refused]);

  const list = useRef<HTMLElement>(null);
  const { inView, seen } = useSeen(list, places.length > 0 ? plan?.id : undefined);
  // It is a new object each time the status is fetched, and the list can be long.
  const { min_ratio, min_days } = goal;
  const sameGoal = useMemo(() => ({ min_ratio, min_days }), [min_ratio, min_days]);

  function showList() {
    list.current?.scrollIntoView({ block: "start" });
    list.current?.focus({ preventScroll: true });
  }

  async function confirm() {
    const job = await planner.confirm();
    if (job) onStarted(job);
  }

  const problem = state.error && (
    <p className="problem" role="alert">
      <Icon name="warning" />
      <ServerText text={state.error} />{" "}
      <button type="button" className="link" onClick={planner.retry}>
        Try again
      </button>
    </p>
  );

  const refusalNotice = refused && (
    <div className="notice is-warning" role="alert" tabIndex={-1} ref={refusal}>
      <Icon name="warning" />
      <div>
        <p>
          <strong>Nothing was deleted.</strong> <ServerText text={refused.replace(/\s*Nothing was deleted\.$/, "")} />
        </p>
        {current && <p>Cleanout has made a new plan. Look through it before you delete.</p>}
        {!current && !state.error && <p className="quiet">Making a new plan…</p>}
      </div>
    </div>
  );

  if (!plan) {
    return (
      <div className="dialog-content">
        {refusalNotice}
        {problem ?? <p className="quiet loading">Reading the disk to see what would happen…</p>}
      </div>
    );
  }

  const nothingChosen = places.length === 0;
  const total = plan.files.length + plan.folders.length + plan.torrents.length + plan.arr.length;
  const nothingToDo = !ALL_PLACES.some((place) => plan.places[place].selected);
  const blocked = plan.blockers.length > 0;
  const stuck = stuckPlaces(plan);
  const { onlyDuplicates = false } = target; // Then there is nothing to choose
  const noChoice = (nothingChosen || nothingToDo) && !onlyDuplicates;
  const label = noChoice ? "Choose where to delete from" : deleteLabel(plan, target);
  // Nothing is confirmed before the list of it has been on the screen. In a small window, it is further down.
  const ready = current && !nothingChosen && !nothingToDo && !blocked && status.allow_delete;
  const mustLook = ready && !seen && !inView;
  const stretches = stretchesOfPlan(plan, wholeLibrary);
  const kept = nothingChosen || onlyDuplicates ? null : keptByChoice(plan, wholeLibrary);
  const hidden = (place: Place) =>
    !plan.places[place].available &&
    ((place === "torrents" && status.sources.transmission.state === "off") ||
      (place === "arr" && status.sources.radarr.state === "off" && status.sources.sonarr.state === "off"));

  return (
    <>
      <div className="dialog-main" aria-busy={!current}>
        <div className="dialog-content" inert={deleting}>
          {refusalNotice}
          {onlyDuplicates ? (
            <p className="only-duplicates">
              Only what is listed here goes. The folder that stays has the same files, and they take up space once, so this tidies up
              more than it frees.
            </p>
          ) : (
            <fieldset className="places">
              <legend className="sr-only">Delete from</legend>
              <label className="place is-everywhere">
                <input
                  type="checkbox"
                  checked={!nothingChosen && isEverywhere(plan)}
                  ref={(input) => {
                    if (input) input.indeterminate = !nothingChosen && !isEverywhere(plan);
                  }}
                  onChange={() => planner.change({ places: !nothingChosen && isEverywhere(plan) ? [] : ALL_PLACES })}
                />
                <span className="place-name">Everywhere</span>
              </label>
              {ALL_PLACES.filter((place) => !hidden(place)).map((place) => (
                <PlaceRow
                  key={place}
                  label={placeLabel(place, arrLabel(target))}
                  place={place}
                  plan={plan}
                  tick={nothingChosen ? "off" : tickOf(place, plan, places)}
                  target={target}
                  onToggle={() => planner.change({ places: togglePlace(places, place) })}
                >
                  {(place === "library" || place === "downloads") && stretches.length > 0 && (
                    <Track
                      stretches={stretches}
                      place={place}
                      chosen={!nothingChosen && plan.places[place].selected && !isPartly(place, plan)}
                      files={plan.places.downloads.count}
                    />
                  )}
                </PlaceRow>
              ))}
              <div className="place is-result">
                <div className="place-text">
                  <span className={`freed ${nothingChosen || plan.freed_bytes === 0 ? "is-nothing" : ""}`}>
                    <span className="freed-label">Frees</span>{" "}
                    <strong>{nothingChosen || plan.freed_bytes === 0 ? "nothing" : bytes(plan.freed_bytes)}</strong>
                  </span>
                </div>
                {stretches.length > 0 && (
                  <FreedTrack stretches={nothingChosen ? stretches.map((stretch) => ({ ...stretch, freed: 0 })) : stretches} />
                )}
              </div>
            </fieldset>
          )}

          {kept && (
            <KeptHint
              kept={kept}
              files={plan.files.length}
              possible={kept.by === "shared" || plan.places[kept.by].available}
              onDeleteToo={() =>
                planner.change(kept.by === "shared" ? { include_shared: true } : { places: togglePlace(places, kept.by) })
              }
            />
          )}
          {!nothingChosen && (
            <>
              <Messages messages={plan.messages} />
              <Shared plan={plan} goal={goal} included={request.include_shared} onChange={(include_shared) => planner.change({ include_shared })} />
            </>
          )}
          {problem}
        </div>
        {!nothingChosen && <WhatGoes plan={plan} before={current ? state.before : null} goal={sameGoal} list={list} />}
      </div>
      <footer className="dialog-foot">
        {blocked && !nothingChosen && (
          <ul className="blockers" role="alert">
            {plan.blockers.map((blocker) => (
              <li key={blocker}>
                <Icon name="warning" />
                <ServerText text={blocker} />
              </li>
            ))}
            {stuck.length > 0 && stuck.length < places.length && (
              <li>
                <button type="button" onClick={() => planner.change({ places: places.filter((place) => !stuck.includes(place)) })}>
                  Leave out what can't be deleted now
                </button>
              </li>
            )}
          </ul>
        )}
        {!status.allow_delete && <p className="quiet">Deleting is turned off in the configuration.</p>}
        <div className="sum" role="status">
          {nothingChosen || nothingToDo ? null : !current ? (
            !state.error && "Working out what goes…"
          ) : !deleting ? (
            <>
              <strong>Frees {plan.freed_bytes > 0 ? bytes(plan.freed_bytes) : "nothing"}.</strong> {listOf(planCounts(plan))}{" "}
              {total === 1 ? "goes" : "go"}.
            </>
          ) : (
            <>
              <strong>Checking that nothing has changed.</strong> The disk is read again first, which can take some seconds.
              <span className="checking-bar" />
            </>
          )}
        </div>
        <button type="button" disabled={deleting} onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className={mustLook ? "" : "danger"}
          disabled={!ready || !(seen || mustLook)}
          aria-disabled={deleting} // With `disabled`, it would lose the focus
          onClick={mustLook ? showList : confirm}
        >
          {deleting ? "Checking…" : mustLook ? "Show everything that goes" : label}
        </button>
      </footer>
    </>
  );
}

interface PlaceRowProps {
  label: string;
  place: Place;
  plan: Plan;
  tick: "on" | "some" | "off";
  target: DeleteTarget;
  onToggle: () => void;
  children: ReactNode;
}

function PlaceRow({ label, place, plan, tick, target, onToggle, children }: PlaceRowProps) {
  const info = plan.places[place];
  const usable = info.available || info.selected;
  const partly = isPartly(place, plan);
  return (
    <label className={`place is-${place} ${usable ? "" : "is-off"}`}>
      <input
        type="checkbox"
        checked={tick === "on"}
        ref={(input) => {
          if (input) input.indeterminate = tick === "some";
        }}
        disabled={!usable || (info.forced && !partly)}
        onChange={onToggle}
      />
      <span className="place-text">
        <span className="place-name">
          {label}
          {usable && info.count > 0 && <span className="place-amount">{partly ? partlyText(place, plan) : amountText(place, info, target)}</span>}
        </span>
        <PlaceNote place={place} plan={plan} target={target} />
      </span>
      {children}
    </label>
  );
}

function amountText(place: Place, info: PlanPlace, target: DeleteTarget): string {
  if (place === "torrents") return plural(info.count, "torrent");
  if (place === "arr") {
    if (hasSeasons(target)) return targetNoun(target);
    const first = target.items[0]?.title.kind ?? "other";
    return kindNoun(target.items.every(({ title }) => title.kind === first) ? first : "other", info.count);
  }
  return `${plural(info.count, "file")}, ${bytes(info.bytes)}`;
}

function partlyText(place: Place, plan: Plan): string {
  const going = goingFrom(place, plan);
  if (place === "library") return plural(going, "symlink");
  return `${going} of ${plural(plan.places[place].count, place === "torrents" ? "torrent" : "file")}`;
}

function PlaceNote({ place, plan, target }: { place: Place; plan: Plan; target: DeleteTarget }) {
  const info = plan.places[place];
  let note = info.reason;
  if (info.available && !note) {
    if (place === "library" || place === "downloads") {
      if (info.bytes > 0 && info.frees_alone === 0) note = "Frees nothing by itself";
      else if (info.frees_alone < info.bytes * 0.01) note = "Frees almost nothing by itself";
      else if (info.frees_alone < info.bytes) note = `Frees ${bytes(info.frees_alone)} by itself`;
    }
    if (place === "torrents") note = torrentsNote(plan);
    if (place === "arr") {
      const mixed = hasSeasons(target) && target.items.some((item) => item.seasons === null);
      note = mixed
        ? "Removes what goes entirely and stops monitoring the seasons, so that nothing is downloaded again"
        : hasSeasons(target)
          ? "Stops monitoring, so that it isn't downloaded again"
          : "So that it isn't downloaded again";
    }
  }
  if (isPartly(place, plan)) {
    const symlinks = goingFrom(place, plan) === 1 ? "Only the symlink goes" : "Only the symlinks go";
    const rest =
      place === "library"
        ? `${symlinks}, and the rest of the library folder stays. Tick this to delete all of it.`
        : `The others stay. Tick this to ${place === "torrents" ? "remove" : "delete"} them too.`;
    note = `${note ?? ""} ${rest}`;
  }
  return note ? <span className="place-note">{note}</span> : null;
}

/** Deleting one name of a file frees nothing. This says so where it happens, with the way out next to it. */
function KeptHint({ kept, files, possible, onDeleteToo }: { kept: Kept; files: number; possible: boolean; onDeleteToo: () => void }) {
  const where = { library: "the library", downloads: "the downloads", shared: "a shared download, which is kept" }[kept.by];
  return (
    <p className="kept">
      <span>
        {bytes(kept.size)} stays on the disk, because the same {files === 1 ? "file is" : "files are"} also in {where}.
      </span>
      {possible && (
        <button type="button" onClick={onDeleteToo}>
          Delete there too
        </button>
      )}
    </p>
  );
}

const FEW = 3;

/** Fifty titles can give fifty warnings of the same sort. */
function Messages({ messages }: { messages: PlanMessage[] }) {
  const order = { danger: 0, warning: 1, info: 2 };
  const groups = [...Map.groupBy(messages, (message) => message.code).values()].sort(
    (a, b) => order[a[0]?.level ?? "info"] - order[b[0]?.level ?? "info"],
  );
  return (
    <ul className="messages">
      {groups.map((group) => {
        const first = group[0] as PlanMessage;
        // One more line is no longer than saying that there is one.
        const few = group.length <= FEW + 1 ? group : group.slice(0, FEW);
        const rest = group.slice(few.length);
        return (
          <li key={first.code} className={`is-${first.level}`}>
            <Icon name={first.level === "info" ? "info" : "warning"} />
            <div>
              {few.map((message, index) => (
                <p key={index}><ServerText text={message.message} /></p>
              ))}
              {rest.length > 0 && (
                <details>
                  <summary>{rest.length} more like this</summary>
                  {rest.map((message, index) => (
                    <p key={index}><ServerText text={message.message} /></p>
                  ))}
                </details>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function Shared({ plan, goal, included, onChange }: { plan: Plan; goal: Goal; included: boolean; onChange: (included: boolean) => void }) {
  if (plan.shared.length === 0) return null;
  return (
    <section className="shared">
      <h3>Downloads that something else also uses</h3>
      <ul>
        {plan.shared.map((entry) => (
          <li key={entry.download_path}>
            <div className="download-name">
              <span className="file-name" title={entry.download_path}>
                {fileName(entry.download_path)}
              </span>
              <Size value={entry.size} />
            </div>
            <p className="quiet">Used by {listOf(entry.titles)}</p>
            <TorrentLines torrents={entry.torrents} goal={goal} />
          </li>
        ))}
      </ul>
      <label className="switch">
        <input type="checkbox" role="switch" checked={included} onChange={(event) => onChange(event.target.checked)} />
        <span>
          Delete {plan.shared.length === 1 ? "it" : "them"} too
          <span className="place-note">What the others have in the library stays.</span>
        </span>
      </label>
    </section>
  );
}

function TorrentLines({ torrents, goal }: { torrents: PlanTorrent[]; goal: Goal }) {
  return torrents.map((torrent) => (
    <div key={torrent.hash} className="torrent-line">
      <span className="file-name" title={torrent.name}>
        {torrent.name}
      </span>
      <span className="quiet">{duration(torrent.seeding_seconds)}</span>
      <TorrentRatio torrent={torrent} goal={goal} />
    </div>
  ));
}
