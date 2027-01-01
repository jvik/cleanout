import { useEffect, useState } from "react";
import { api } from "../api/client.ts";
import type { Job, Place } from "../api/types.ts";
import { bytes, exactTime, listOf, plural, relativeTime } from "../lib/format.ts";
import { Size } from "./bits.tsx";
import { Icon } from "./Icon.tsx";

const PLACE_NAME: Record<Place, string> = {
  library: "the library",
  downloads: "the downloads",
  torrents: "Transmission",
  arr: "Radarr or Sonarr",
};

export function History({ now, revision }: { now: number; revision: number | undefined }) {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Every finished job changes the titles, and with them the revision.
  // biome-ignore lint: see above
  useEffect(() => {
    let current = true;
    api.history().then(
      (answer) => {
        if (!current) return;
        setJobs(answer.jobs);
        setError(null);
      },
      (reason: Error) => current && setError(reason.message),
    );
    return () => {
      current = false;
    };
  }, [revision]);

  if (error && !jobs) return <p className="empty problem">{error}</p>;
  if (!jobs) return <p className="empty quiet loading">Reading the history…</p>;
  if (jobs.length === 0) {
    return (
      <div className="empty">
        <h2>Nothing has been deleted yet</h2>
        <p>Everything you delete here is listed on this page.</p>
      </div>
    );
  }
  const total = jobs.reduce((sum, job) => sum + job.freed_bytes, 0);
  return (
    <section className="history" aria-label="History">
      <p className="history-total">
        <strong>{bytes(total)}</strong> freed in {plural(jobs.length, "round")}
      </p>
      <ol>
        {jobs.map((job) => (
          <HistoryEntry key={job.id} job={job} now={now} />
        ))}
      </ol>
    </section>
  );
}

const SHOWN = 3;

function HistoryEntry({ job, now }: { job: Job; now: number }) {
  const places = job.places.map((place) => PLACE_NAME[place]);
  const counts = [
    job.deleted_files > 0 && plural(job.deleted_files, "file"),
    job.removed_torrents > 0 && plural(job.removed_torrents, "torrent"),
  ].filter((text) => text !== false);
  return (
    <li>
      <time dateTime={job.started_at} title={exactTime(job.started_at)}>
        {relativeTime(job.started_at, now)}
      </time>
      <div className="history-what">
        {job.titles.length <= SHOWN + 1 ? (
          <p>{job.titles.join(", ")}</p>
        ) : (
          <details>
            <summary>
              {job.titles.slice(0, SHOWN).join(", ")} and {job.titles.length - SHOWN} more
            </summary>
            <ul>
              {job.titles.slice(SHOWN).map((title, index) => (
                <li key={index}>{title}</li>
              ))}
            </ul>
          </details>
        )}
        <p className="quiet">
          {counts.length > 0 ? `${listOf(counts)} from ` : "From "}
          {listOf(places)}
        </p>
        {job.state === "running" && <p>Still running</p>}
        {job.errors.length > 0 && (
          <details className="errors">
            <summary>
              <Icon name="warning" />
              {job.state === "failed" ? "Failed" : "Not everything was deleted"}, {plural(job.errors.length, "problem")}
            </summary>
            <ul>
              {job.errors.map((error, index) => (
                <li key={index}>{error}</li>
              ))}
            </ul>
          </details>
        )}
      </div>
      <span className="history-freed">{job.freed_bytes > 0 ? <Size value={job.freed_bytes} /> : <span className="quiet">Nothing freed</span>}</span>
    </li>
  );
}
