// Small pieces that several parts of the page use.
import { useState } from "react";
import type { Title, Torrent, Watch } from "../api/types.ts";
import { bytesParts, duration, exactTime, plural, ratio, relativeDate } from "../lib/format.ts";
import { goalMet } from "../lib/torrents.ts";
import { lowestRatio, type RowTorrents } from "../lib/tree.ts";
import { Icon } from "./Icon.tsx";

/** The unit is quieter than the number, so that a column of sizes reads as numbers. */
export function Size({ value }: { value: number }) {
  const parts = bytesParts(value);
  return (
    <span className="size">
      {parts.value}
      <span className="unit">{`\u00a0${parts.unit}`}</span>
    </span>
  );
}

/** What the server writes, which has names of settings between backticks. */
export function ServerText({ text }: { text: string }) {
  return text.split("`").map((part, index) => (index % 2 === 1 ? <code key={index}>{part}</code> : part));
}

export interface Goal {
  min_ratio: number;
  min_days: number;
}

function goalText(goal: Goal): string {
  return `The goal is a ratio of ${goal.min_ratio}, or ${plural(goal.min_days, "day")} of seeding.`;
}

interface RatioProps {
  value: number;
  met: boolean;
  title: string;
  pack?: boolean; // It belongs to something bigger than where it is shown
}

/** A tick when the goal is met, a clock when it isn't. */
function RatioMark({ value, met, title, pack = false }: RatioProps) {
  return (
    <span className={`ratio ${met ? "is-met" : "is-short"} ${pack ? "is-pack" : ""}`} title={title}>
      {ratio(value)}
      <Icon name={met ? "check" : "clock"} label={met ? "Goal met" : "Goal not met"} />
    </span>
  );
}

export function TorrentRatio({ torrent, goal }: { torrent: Pick<Torrent, "ratio" | "goal_met" | "seeding_seconds">; goal: Goal }) {
  const title = `Ratio ${ratio(torrent.ratio)}, seeded for ${duration(torrent.seeding_seconds)}. ${goalText(goal)}`;
  return <RatioMark value={torrent.ratio} met={torrent.goal_met} title={title} />;
}

export function TitleRatio({ title, goal }: { title: Title; goal: Goal }) {
  const met = goalMet(title);
  if (title.ratio === null || met === null) return null;
  const short = title.torrents.filter((torrent) => !torrent.goal_met).length;
  const several =
    title.torrents.length === 1
      ? ""
      : met
        ? ` All ${title.torrents.length} torrents have met their goal.`
        : ` ${short} of ${title.torrents.length} torrents haven't met their goal. The lowest ratio is ${ratio(title.ratio_min ?? 0)}.`;
  const time = title.torrents.length === 1 ? `, seeded for ${duration(title.torrents[0]?.seeding_seconds ?? 0)}` : "";
  return <RatioMark value={title.ratio} met={met} title={`Ratio ${ratio(title.ratio)}${time}.${several} ${goalText(goal)}`} />;
}

/** The lowest ratio in a season or an episode. Quiet when it is a pack's, since it is repeated on all that the pack has. */
export function RowRatio({ torrents, goal }: { torrents: RowTorrents; goal: Goal }) {
  const lowest = lowestRatio(torrents);
  if (!lowest) return null;
  const { all, packs } = torrents;
  const short = all.filter((torrent) => !torrent.goal_met).length;
  const episodes = packs.get(lowest.hash);
  const text = [
    all.length > 1
      ? `The lowest ratio of ${all.length} torrents. ${short === 0 ? "All have met their goal." : `${short} of them ${short === 1 ? "hasn't met its" : "haven't met their"} goal.`}`
      : `Ratio ${ratio(lowest.ratio)}, seeded for ${duration(lowest.seeding_seconds)}.`,
    episodes && `It is for the whole pack, which has ${plural(episodes, "episode")}.`,
    goalText(goal),
  ];
  return <RatioMark value={lowest.ratio} met={short === 0} title={text.filter(Boolean).join(" ")} pack={episodes !== undefined} />;
}

export function LastViewed({ watch, now }: { watch: Watch; now: number }) {
  if (watch.last_viewed_at !== null) {
    const by = watch.last_viewed_by ? ` by ${watch.last_viewed_by}` : "";
    return (
      <span title={`${exactTime(watch.last_viewed_at)}${by}. Played ${plural(watch.plays, "time")}.`}>
        {relativeDate(watch.last_viewed_at, now)}
        {watch.last_viewed_by && <span className="quiet"> {watch.last_viewed_by}</span>}
      </span>
    );
  }
  if (watch.state === "never") return <span>Never</span>;
  if (watch.state === "not_in_plex") return <span className="quiet" title="Plex doesn't have this title.">Not in Plex</span>;
  if (watch.state === "watched" || watch.state === "partial") return <span title="Plex doesn't say when.">Watched</span>;
  return <span className="quiet">Unknown</span>;
}

export function CopyButton({ text, label = "Copy path" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    await copyText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }
  return (
    <button type="button" className="icon-button" title={copied ? "Copied" : label} aria-label={label} onClick={copy}>
      <Icon name={copied ? "check" : "copy"} />
      <span className="sr-only" role="status">
        {copied ? "Copied" : ""}
      </span>
    </button>
  );
}

async function copyText(text: string): Promise<void> {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  // The clipboard API only exists over HTTPS, and the app may be opened straight from the local network.
  const field = document.createElement("textarea");
  field.value = text;
  (document.activeElement?.closest("dialog") ?? document.body).append(field);
  field.select();
  document.execCommand("copy");
  field.remove();
}
