import type { Job, JobStep } from "../api/types.ts";
import { bytes, count, plural } from "../lib/format.ts";
import { Icon } from "./Icon.tsx";
import { Modal } from "./Modal.tsx";

const STEP_NAME: Record<JobStep["name"], string> = {
  arr: "Radarr and Sonarr",
  torrents: "Torrents",
  downloads: "Downloads",
  library: "Library",
  plex: "Tell Plex",
};

const STEP_STATE: Record<JobStep["state"], string> = {
  pending: "Waiting",
  running: "Working",
  done: "Done",
  failed: "Failed",
  skipped: "Skipped",
};

export function jobHeadline(job: Job): string {
  const what = job.titles.length === 1 ? job.titles[0] : plural(job.titles.length, "title");
  const freed = job.freed_bytes > 0 ? `${bytes(job.freed_bytes)} freed` : "nothing freed";
  if (job.state === "running") return `Deleting ${what}`;
  if (job.state === "done") return `Deleted ${what}, ${freed}`;
  if (job.state === "partial") return `Only some of it was deleted, ${freed}`;
  return "Nothing was deleted";
}

export function JobDialog({ job, lost, onClose }: { job: Job; lost: boolean; onClose: () => void }) {
  const running = job.state === "running";
  return (
    <Modal labelledBy="job-title" className="job-dialog" onClose={onClose}>
      <header className="dialog-head">
        <h2 id="job-title" tabIndex={-1} data-initial-focus role="status">
          {jobHeadline(job)}
        </h2>
      </header>
      <div className="dialog-content">
        {job.steps.length > 0 && (
          <ol className="steps">
            {job.steps.map((step) => (
              <li key={step.name} className={`is-${step.state}`}>
                <span>{STEP_NAME[step.name]}</span>
                <progress max={Math.max(step.total, 1)} value={step.state === "done" ? Math.max(step.total, 1) : step.done} aria-label={STEP_NAME[step.name]} />
                <span className="quiet numeric">
                  {count(step.done)} of {count(step.total)}
                </span>
                <span className="step-state">
                  {step.state === "done" && <Icon name="check" />}
                  {step.state === "failed" && <Icon name="warning" />}
                  {STEP_STATE[step.state]}
                </span>
              </li>
            ))}
          </ol>
        )}
        {running && (
          <p>
            <strong>{bytes(job.freed_bytes)}</strong> freed so far. It goes on if you close this.
          </p>
        )}
        {lost && running && <p className="problem">Lost contact with Cleanout. Trying again.</p>}
        {job.errors.length > 0 && (
          <div className="errors" role="alert">
            <h3>{plural(job.errors.length, "problem")}</h3>
            <ul>
              {job.errors.map((error, index) => (
                <li key={index}>{error}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <footer className="dialog-foot">
        <button type="button" onClick={onClose}>
          {running ? "Hide" : "Close"}
        </button>
      </footer>
    </Modal>
  );
}
