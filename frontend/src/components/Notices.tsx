import { type ReactNode, useState } from "react";
import type { SourceName, Status } from "../api/types.ts";
import { clock } from "../lib/format.ts";
import { APP_NAME } from "../lib/words.ts";
import type { Connection } from "../state/server.ts";
import { ServerText } from "./bits.tsx";
import { Icon } from "./Icon.tsx";

// What a source that is down means for the list. `since` is the last time it answered.
const CONSEQUENCE: Record<SourceName, (since: string | null) => string> = {
  transmission: (since) =>
    `${since ? `Torrents and ratios are from ${since}.` : "Torrents and ratios are missing."} Only the library can be deleted from until it answers.`,
  plex: (since) => (since ? `Last viewed is from ${since}.` : "It isn't known when anything was last viewed."),
  radarr: () => "Films can't be removed from it, and could be downloaded again.",
  sonarr: () => "Series can't be removed from it, and could be downloaded again.",
  seerr: (since) => (since ? `Who requested what is from ${since}.` : "It isn't known who requested what."),
};

const DISMISSED = "cleanout.dismissed-folders";

function readDismissed(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED) ?? "[]");
    return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
  } catch {
    return [];
  }
}

interface Props {
  status: Status | null;
  connection: Connection;
  problem: string | null;
  hasTitles: boolean;
  now: number;
  onRetry: () => void;
}

export function Notices({ status, connection, problem, hasTitles, now, onRetry }: Props) {
  const outOfDate = hasTitles ? " What you see may be out of date." : "";
  const [dismissed, setDismissed] = useState(readDismissed);
  // Not worth mentioning before there is something to see.
  const suggestions = status?.scan.finished_at ? status.suggested_libraries.filter(({ path }) => !dismissed.includes(path)) : [];

  function dismiss(path: string) {
    const next = [...dismissed, path];
    setDismissed(next);
    localStorage.setItem(DISMISSED, JSON.stringify(next));
  }

  return (
    <div className="notices" role="status">
      {connection === "signed_out" && (
        <Notice level="danger" action={<button type="button" onClick={() => window.location.reload()}>Sign in again</button>}>
          <strong>You have been signed out.</strong>
          {outOfDate}
        </Notice>
      )}
      {connection === "away" && (
        <Notice level="danger" action={<button type="button" onClick={onRetry}>Try now</button>}>
          <strong>{problem ?? "Cleanout doesn't answer."}</strong> Trying again every few seconds.{outOfDate}
        </Notice>
      )}
      {status?.scan.error && (
        <Notice level="danger">
          <strong>The files can't be read.</strong> <ServerText text={status.scan.error} />{" "}
          {status.scan.finished_at && `The list is from ${clock(status.scan.finished_at, now)}. Nothing can be deleted until it works again.`}
        </Notice>
      )}
      {status &&
        (Object.keys(CONSEQUENCE) as SourceName[])
          .filter((name) => status.sources[name].state === "error")
          .map((name) => {
            const source = status.sources[name];
            return (
              <Notice key={name} level="warning">
                <strong>{APP_NAME[name]} can't be reached.</strong>{" "}
                {CONSEQUENCE[name](source.updated_at && clock(source.updated_at, now))}
                {source.message && <span className="quiet"> ({source.message})</span>}
              </Notice>
            );
          })}
      {status && !status.allow_delete && (
        <Notice level="info">
          <strong>Deleting is turned off.</strong> You can see what it would do. Set <code>allow_delete: true</code> in the
          configuration to turn it on.
        </Notice>
      )}
      {suggestions.map((folder) => (
        <Notice
          key={folder.path}
          level="info"
          action={
            <button type="button" className="icon-button" aria-label="Don't show this again" title="Don't show this again" onClick={() => dismiss(folder.path)}>
              <Icon name="close" />
            </button>
          }
        >
          {APP_NAME[folder.app]} also uses <code>{folder.path}</code>. Add it to <code>libraries</code> in the configuration to see it
          here.
        </Notice>
      ))}
    </div>
  );
}

function Notice({ level, action, children }: { level: "danger" | "warning" | "info"; action?: ReactNode; children: ReactNode }) {
  return (
    <div className={`notice is-${level}`}>
      <Icon name={level === "info" ? "info" : "warning"} />
      <p>{children}</p>
      {action}
    </div>
  );
}
