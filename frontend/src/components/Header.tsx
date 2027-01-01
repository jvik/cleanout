import type { SourceName, Status } from "../api/types.ts";
import { bytes, clock, count, plural, relativeTime } from "../lib/format.ts";
import { formatPage, pageFor, type View } from "../lib/url.ts";
import { APP_NAME } from "../lib/words.ts";
import type { ChangePage } from "../state/page.ts";
import { ServerText } from "./bits.tsx";
import { Glyph } from "./Glyph.tsx";
import { Icon } from "./Icon.tsx";
import { Popover } from "./Popover.tsx";

export interface ViewTab {
  view: View;
  label: string;
  amount: number | null;
  size: number;
}

interface Props {
  tabs: ViewTab[];
  current: View;
  sort: Parameters<typeof pageFor>[1];
  change: ChangePage;
  status: Status | null;
  now: number;
  onScan: () => void;
}

export function Header({ tabs, current, sort, change, status, now, onScan }: Props) {
  const scanning = status?.scan.state === "scanning";
  return (
    <header className="top">
      <h1 className="brand">
        <Glyph location="linked" />
        Cleanout
      </h1>
      <nav aria-label="Views">
        {tabs.map((tab) => {
          const page = pageFor(tab.view, sort);
          return (
            <a
              key={tab.view}
              href={`/${formatPage(page)}${window.location.hash}`}
              aria-current={tab.view === current ? "page" : undefined}
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                event.preventDefault();
                window.scrollTo(0, 0);
                change(page);
              }}
            >
              {tab.label}
              {tab.amount !== null && (
                <span className="tab-size">
                  {count(tab.amount)}
                  <span className="tab-bytes">, {bytes(tab.size)}</span>
                </span>
              )}
            </a>
          );
        })}
      </nav>
      {status && (
        <div className="machine">
          {scanning ? (
            <span className="scanning" role="status">
              <span className="sr-only">Scanning the files. </span>
              <span aria-hidden="true">Scanning, {plural(status.scan.files_seen, "file")} so far</span>
            </span>
          ) : (
            <Popover align="end" button={<MachineSummary status={status} now={now} />}>
              <MachineDetails status={status} now={now} />
            </Popover>
          )}
          <button
            type="button"
            className="icon-button"
            disabled={scanning}
            title="Read the files again, and ask Plex, Transmission and the other apps again"
            onClick={onScan}
          >
            <Icon name="refresh" />
            <span className="wide-only">Scan again</span>
            <span className="sr-only narrow-only">Scan again</span>
          </button>
        </div>
      )}
      {scanning && <div className="scan-line" />}
    </header>
  );
}

function MachineSummary({ status, now }: { status: Status; now: number }) {
  const free = status.disks.reduce((sum, disk) => sum + disk.free, 0);
  return (
    <>
      {status.disks.length > 0 && (
        <span className="free">
          <strong>{bytes(free)}</strong> free
          {status.disks.length > 1 && <span className="wide-only"> on {status.disks.length} disks</span>}
        </span>
      )}
      {status.scan.finished_at && <span className="wide-only quiet">Scanned {relativeTime(status.scan.finished_at, now)}</span>}
    </>
  );
}

function MachineDetails({ status, now }: { status: Status; now: number }) {
  return (
    <div className="machine-details">
      <h2>Disks</h2>
      <ul className="disks">
        {status.disks.map((disk) => (
          <li key={disk.name}>
            <span>{disk.name}</span>
            <span className="numeric">{bytes(disk.free)} free</span>
            <meter min={0} max={disk.total} value={disk.used} aria-label={`${disk.name}, used`} />
            <span className="quiet">
              {bytes(disk.used)} of {bytes(disk.total)} used
            </span>
          </li>
        ))}
      </ul>
      <h2>Last updated</h2>
      <dl className="sources">
        <dt>Files</dt>
        <dd>{status.scan.finished_at ? clock(status.scan.finished_at, now) : "Not yet"}</dd>
        {(Object.keys(APP_NAME) as SourceName[])
          .filter((name) => status.sources[name].state !== "off")
          .map((name) => {
            const source = status.sources[name];
            return (
              <div key={name}>
                <dt>{APP_NAME[name]}</dt>
                <dd>
                  {source.state === "error" && <Icon name="warning" label="Problem" />}
                  {source.updated_at ? clock(source.updated_at, now) : "Not yet"}
                </dd>
                {/* A source that works can still have something to tell. When it fails, the notice says why. */}
                {source.state === "ok" && source.message && (
                  <dd className="source-hint quiet">
                    <ServerText text={source.message} />
                  </dd>
                )}
              </div>
            );
          })}
      </dl>
      <p className="quiet">Cleanout {status.version}</p>
    </div>
  );
}
