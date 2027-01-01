import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/api.ts";
import { api } from "../api/client.ts";
import type { Job, Status, TitlesResponse } from "../api/types.ts";
import type { DetailEntry } from "../lib/tree.ts";

const IDLE_MS = 15_000;
const BUSY_MS = 1000;

export type Connection = "ok" | "away" | "signed_out";

export interface ServerState {
  status: Status | null;
  data: TitlesResponse | null;
  connection: Connection;
  problem: string | null; // What went wrong with the last request
  refresh: () => void;
  scan: () => void;
}

/** Polls the status, and fetches the titles again when it says that they have changed. */
export function useServer(): ServerState {
  const [status, setStatus] = useState<Status | null>(null);
  const [data, setData] = useState<TitlesResponse | null>(null);
  const [connection, setConnection] = useState<Connection>("ok");
  const [problem, setProblem] = useState<string | null>(null);
  const revision = useRef<number | null>(null);
  const poll = useRef<(first?: Promise<Status>) => void>(() => {});

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let latest = 0;

    async function run(answer: Promise<Status>) {
      clearTimeout(timer);
      const turn = ++latest;
      let delay = IDLE_MS;
      try {
        const next = await answer;
        if (turn !== latest) return;
        setStatus(next);
        if (next.scan.finished_at !== null && next.revision !== revision.current) {
          const titles = await api.titles();
          if (turn !== latest) return;
          revision.current = titles.revision;
          setData(titles);
        }
        setConnection("ok");
        setProblem(null);
        if (next.scan.state === "scanning" || next.scan.finished_at === null) delay = BUSY_MS;
      } catch (error) {
        if (turn !== latest) return;
        setConnection(error instanceof ApiError && error.status === 401 ? "signed_out" : "away");
        setProblem(error instanceof Error ? error.message : String(error));
        delay = 5000;
      }
      timer = setTimeout(() => {
        // A hidden page waits until it is looked at again.
        if (!document.hidden) void run(api.status());
      }, delay);
    }

    poll.current = (first) => void run(first ?? api.status());
    const onVisible = () => {
      if (!document.hidden) void run(api.status());
    };
    document.addEventListener("visibilitychange", onVisible);
    void run(api.status());
    return () => {
      latest = -1;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  const refresh = useCallback(() => poll.current(), []);
  const scan = useCallback(() => poll.current(api.scan()), []);
  return { status, data, connection, problem, refresh, scan };
}

export interface Details {
  entries: ReadonlyMap<string, DetailEntry>;
  retry: (id: string) => void;
}

/**
 * The details of every title that is open somewhere, or has seasons selected. They are fetched again when
 * the revision changes, and the old ones stay until the new ones are here, so that nothing closes.
 */
export function useDetails(wanted: string[], revision: number | undefined): Details {
  const [entries, setEntries] = useState<ReadonlyMap<string, DetailEntry>>(new Map());
  const asked = useRef(new Map<string, { revision: number; stop: () => void }>());

  const load = useCallback((id: string, revision: number) => {
    asked.current.get(id)?.stop();
    const controller = new AbortController();
    const set = (change: (old: DetailEntry | undefined) => DetailEntry) =>
      setEntries((old) => new Map(old).set(id, change(old.get(id))));
    // Holding down an arrow key passes many titles. Only ask for the one where it stops.
    const timer = setTimeout(async () => {
      try {
        const detail = await api.title(id, controller.signal);
        if (!controller.signal.aborted) set(() => ({ detail, error: null }));
      } catch (error) {
        if (controller.signal.aborted) return;
        const text = error instanceof Error ? error.message : String(error);
        set((old) => ({ detail: old?.detail ?? null, error: text }));
      }
    }, 80);
    const stop = () => {
      clearTimeout(timer);
      controller.abort();
    };
    asked.current.set(id, { revision, stop });
  }, []);

  useEffect(() => {
    if (revision === undefined) return;
    for (const [id, request] of asked.current) {
      if (wanted.includes(id)) continue;
      request.stop();
      asked.current.delete(id);
    }
    for (const id of wanted) {
      if (asked.current.get(id)?.revision !== revision) load(id, revision);
    }
  }, [wanted, revision, load]);

  // What nobody looks at any longer is kept for a quick return, but not for ever.
  const latest = useRef(wanted);
  latest.current = wanted;
  useEffect(() => {
    setEntries((old) => new Map([...old].filter(([id]) => latest.current.includes(id))));
  }, [revision]);

  useEffect(() => {
    const requests = asked.current;
    return () => {
      for (const { stop } of requests.values()) stop();
      requests.clear();
    };
  }, []);

  const retry = useCallback(
    (id: string) => {
      if (revision === undefined) return;
      setEntries((old) => new Map(old).set(id, { detail: old.get(id)?.detail ?? null, error: null }));
      load(id, revision);
    },
    [load, revision],
  );
  return { entries, retry };
}

/** Follows a job until it is finished, also when the dialog is closed or the connection is lost for a while. */
export function useJob(onFinished: () => void) {
  const [job, setJob] = useState<Job | null>(null);
  const [lost, setLost] = useState(false);
  const running = job?.state === "running" ? job : null;

  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(
      async () => {
        try {
          const next = await api.job(running.id);
          setLost(false);
          setJob(next);
          if (next.state !== "running") onFinished();
        } catch {
          setLost(true);
          // A new object, so that this runs again.
          setJob({ ...running });
        }
      },
      lost ? 3000 : 400,
    );
    return () => clearTimeout(timer);
  }, [running, lost, onFinished]);

  return { job, lost, setJob };
}
