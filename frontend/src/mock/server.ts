import { type Api, ApiError } from "../api/api.ts";
import type { Job, JobStep, PlanRequest, SourceStatus, Status } from "../api/types.ts";
import { nameWithYear, seasonsPhrase } from "../lib/words.ts";
import { carryOut, deriveDetail, deriveTitles, difference, makePlan, type PlannedWork } from "./derive.ts";
import { addHuge, addMany, addOthers, buildWorld } from "./fixture.ts";

/**
 * An imitation of the API, run with `VITE_MOCK=1 vite`. Choose what goes wrong in the address, for
 * instance `/#no-arr&films=3000`. Reload the page after changing it.
 *
 *   films=3000       that many more films, and an eighth as many series
 *   others=400       that many more books and records
 *   huge             also a series with 30 seasons and 700 episodes
 *   slow             the details take two seconds
 *   details-fail     and the first time, they fail
 *   no-arr           Radarr and Sonarr are off
 *   no-torrents      Transmission is off
 *   no-plex          Plex is off
 *   no-seerr         Seerr is off
 *   plex-down, transmission-down, arr-down, seerr-down
 *   one-library      only Movies and TV Shows, and one disk
 *   read-only        allow_delete is false
 *   first-start      the first scan is still running
 *   empty            nothing found
 *   share-away       the last scan failed
 *   api-away, signed-out
 *   slow-delete      it takes 7 seconds before a delete starts, as on a real NAS
 *   changed          a file grows, one comes and one goes before the first delete, which answers 409
 *   expired          a job in another tab has made the first plan useless, so the first delete answers 409
 *   partial          the delete finishes with errors
 */
export function startMock(hash = window.location.hash): Api {
  const options = new URLSearchParams(hash.slice(1));
  const on = (name: string) => options.has(name);
  const start = Date.now();
  const builder = buildWorld(start);
  const { world } = builder;
  addMany(builder, Number(options.get("films") ?? 0));
  addOthers(builder, Number(options.get("others") ?? 0));
  if (on("huge")) addHuge(builder);

  if (on("one-library")) {
    world.libraries = world.libraries.filter(({ id }) => id === "movies" || id === "shows");
    for (const title of world.titles.values()) {
      const keep = world.libraries.some(({ id }) => id === title.library) || (title.library === null && title.kind !== "other");
      if (!keep) world.titles.delete(title.id);
    }
  }
  if (on("no-plex")) for (const title of world.titles.values()) title.viewed = "unknown";
  if (on("no-arr")) {
    for (const title of world.titles.values()) title.arr = null;
    // The names come from their history.
    for (const torrent of world.torrents.values()) torrent.indexer = torrent.trackers[0] ?? null;
  }
  if (on("no-seerr")) for (const title of world.titles.values()) title.requests = [];
  if (on("no-torrents")) {
    for (const download of world.downloads.values()) download.torrents = [];
    for (const title of world.titles.values()) title.libraryTorrents = [];
  }
  if (on("empty")) world.titles.clear();
  world.files = world.files.filter((file) => world.titles.has(file.titleId));

  let revision = 1;
  let scanStarted: number | null = on("first-start") ? start : null;
  let scanFinished: number | null = on("first-start") ? null : start - 2 * 3_600_000;
  let expire = on("expired");
  let changing = on("changed");
  const failed = new Set<string>();
  let planNumber = 0;
  let starting = false;
  const plans = new Map<string, { request: PlanRequest; work: PlannedWork; titles: string[] }>();
  const jobs = new Map<string, { job: Job; started: number; work: PlannedWork; applied: boolean }>();
  const history: Job[] = [...oldJobs(start)];

  const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
  const check = async (ms: number) => {
    await wait(ms);
    if (on("api-away")) throw new ApiError("Cleanout doesn't answer.", 0);
    if (on("signed-out")) throw new ApiError("You have been signed out.", 401);
  };

  function source(off: boolean, down: boolean, message: string, hint: string | null = null): SourceStatus {
    if (off) return { state: "off", message: null, updated_at: null };
    return down
      ? { state: "error", message, updated_at: new Date(start - 5 * 3_600_000).toISOString() }
      : { state: "ok", message: hint, updated_at: new Date(Date.now() - 40_000).toISOString() };
  }

  function status(): Status {
    const scanTime = on("first-start") ? 15_000 : 4000;
    if (scanStarted !== null && Date.now() - scanStarted > scanTime) {
      scanFinished = Date.now();
      scanStarted = null;
      revision += 1;
    }
    const archive = { name: "Archive", total: 16e12, used: 15.1e12, free: 0.9e12 };
    return {
      version: "0.1.0-mock",
      scan: {
        state: scanStarted === null ? "idle" : "scanning",
        started_at: scanStarted === null ? null : new Date(scanStarted).toISOString(),
        finished_at: scanFinished === null ? null : new Date(scanFinished).toISOString(),
        files_seen: scanStarted === null ? 0 : Math.floor((Date.now() - scanStarted) * 2.9),
        error: on("share-away") ? "The folder /mnt/share/movies is missing. Is the share mounted?" : null,
      },
      sources: {
        plex: source(on("no-plex"), on("plex-down"), "Connection refused"),
        transmission: source(
          on("no-torrents"),
          on("transmission-down"),
          "No answer in 10 seconds",
          "2 torrents are in a folder that isn't configured: /mnt/share/music.",
        ),
        radarr: source(on("no-arr"), on("arr-down"), "401: wrong API key"),
        sonarr: source(on("no-arr"), false, ""),
        seerr: source(on("no-seerr"), on("seerr-down"), "502 Bad Gateway"),
      },
      allow_delete: !on("read-only"),
      disks: [{ name: "share", total: 40e12, used: 36.9e12, free: 3.1e12 }, ...(on("one-library") ? [] : [archive])],
      seeding_goal: { min_ratio: 1, min_days: 14 },
      suggested_libraries:
        on("no-arr") || on("one-library") ? [] : [{ path: "/mnt/share/documentaries", kind: "tv", app: "sonarr" }],
      revision,
    };
  }

  function progress(entry: { job: Job; started: number; work: PlannedWork; applied: boolean }): Job {
    const { job, work } = entry;
    if (job.state !== "running") return job;
    const share = Math.min(1, (Date.now() - entry.started) / 4500);
    const perStep = 1 / job.steps.length;
    job.steps = job.steps.map((step, index): JobStep => {
      const part = share === 1 ? 1 : Math.min(1, Math.max(0, (share - index * perStep) / perStep));
      return { ...step, done: Math.floor(part * step.total), state: part >= 1 ? "done" : part > 0 ? "running" : "pending" };
    });
    job.freed_bytes = Math.round(work.plan.freed_bytes * share);
    job.deleted_files = Math.round(work.plan.files.length * share);
    job.removed_torrents = Math.round(work.plan.torrents.length * share);
    if (share === 1 && !entry.applied) {
      entry.applied = true;
      job.finished_at = new Date().toISOString();
      job.state = "done";
      if (on("partial")) {
        job.state = "partial";
        job.errors = ["/mnt/share/movies/Some Film (2019)/Some Film (2019).mkv: Permission denied", "Plex didn't answer, so it may show the title until its next scan."];
        job.steps = job.steps.map((step) => (step.name === "library" || step.name === "plex" ? { ...step, state: "failed" } : step));
      }
      carryOut(world, work);
      revision += 1;
      history.unshift(job);
    }
    return job;
  }

  const planOf = (request: PlanRequest) =>
    makePlan(
      world,
      request,
      { torrentsDown: on("transmission-down"), radarrDown: on("arr-down"), shareAway: on("share-away") },
      `plan${planNumber}`,
      Date.now(),
    );

  return {
    async status() {
      await check(60);
      return structuredClone(status());
    },
    async scan() {
      await check(100);
      scanStarted ??= Date.now();
      return structuredClone(status());
    },
    async titles() {
      await check(120);
      return { revision, libraries: world.libraries, titles: deriveTitles(world, start) };
    },
    async title(id) {
      await check(on("slow") ? 2000 : 100);
      if (on("details-fail") && !failed.has(id)) {
        failed.add(id);
        throw new ApiError("Cleanout doesn't answer.", 0);
      }
      const detail = deriveDetail(world, id, start);
      if (!detail) throw new ApiError("That title no longer exists.", 404);
      return detail;
    },
    async plan(request) {
      await check(250);
      planNumber += 1;
      const work = planOf(request);
      const titles = request.items.map(({ id, seasons }) => {
        const title = world.titles.get(id);
        const label = [title && nameWithYear(title), seasons && seasonsPhrase(seasons)].filter(Boolean).join(", ");
        return request.only_duplicates ? `extra folder of ${label}` : label;
      });
      plans.set(work.plan.id, { request, work, titles });
      return work.plan;
    },
    async delete(planId) {
      await check(50);
      if (expire) plans.clear();
      expire = false;
      const planned = plans.get(planId);
      if (!planned) throw new ApiError("This plan has been used or is too old.", 409);
      const blocker = planned.work.plan.blockers[0];
      if (blocker) throw new ApiError(blocker, 409);
      if (starting || [...jobs.values()].some((entry) => progress(entry).state === "running")) {
        throw new ApiError("Another delete is still running. Wait until it is done.", 409);
      }
      starting = true;
      // What this one deletes can change what the others would do.
      plans.clear();
      await wait(on("slow-delete") ? 7000 : 1200);
      starting = false;
      if (changing) {
        const path = planned.work.plan.files[0]?.path;
        const grown = world.files.find((file) => file.libraryPath === path || file.downloads.some((name) => name.path === path));
        if (grown) {
          grown.size += 1.2e9;
          const small = world.files.find((file) => file.titleId === grown.titleId && !file.main && file.libraryPath);
          if (small?.libraryPath) {
            world.files = world.files.filter((file) => file !== small);
            world.files.push({ ...small, id: `${small.id}-new`, libraryPath: small.libraryPath.replace(/[^.]+\.srt$/, "fi.srt") });
          }
        }
        changing = false;
        revision += 1;
      }
      const { request, titles } = planned;
      const work = planOf(request);
      const { plan } = work;
      const change = plan.blockers[0] ?? difference(planned.work.plan, plan);
      if (change) throw new ApiError(`Something has changed since this plan was made. ${change} Nothing was deleted.`, 409);
      const step = (name: JobStep["name"], total: number): JobStep[] => (total > 0 ? [{ name, state: "pending", done: 0, total }] : []);
      const job: Job = {
        id: `job${planNumber}`,
        state: "running",
        started_at: new Date().toISOString(),
        finished_at: null,
        titles,
        places: (["library", "downloads", "torrents", "arr"] as const).filter((name) => plan.places[name].selected),
        freed_bytes: 0,
        deleted_files: 0,
        removed_torrents: 0,
        steps: [
          ...step("arr", plan.arr.length),
          ...step("torrents", plan.torrents.length),
          ...step("downloads", plan.files.filter((file) => file.place === "downloads").length),
          ...step("library", plan.files.filter((file) => file.place === "library").length),
          ...step("plex", plan.places.library.selected ? 1 : 0),
        ],
        errors: [],
      };
      jobs.set(job.id, { job, started: Date.now(), work, applied: false });
      return structuredClone(job);
    },
    async job(id) {
      await check(60);
      const entry = jobs.get(id);
      if (!entry) throw new ApiError("That job doesn't exist.", 404);
      return structuredClone(progress(entry));
    },
    async history() {
      await check(80);
      return { jobs: structuredClone(history) };
    },
  };
}

function oldJobs(now: number): Job[] {
  const at = (days: number) => new Date(now - days * 86_400_000).toISOString();
  const base = { started_at: at(0), errors: [], steps: [] };
  return [
    { ...base, id: "old3", state: "partial", started_at: at(4), finished_at: at(4), titles: ["Falling Leaves (2003)", "Northbound (2011)"], places: ["library", "downloads", "torrents", "arr"], freed_bytes: 41.7e9, deleted_files: 6, removed_torrents: 2, errors: ["/mnt/share/movies/Northbound (2011)/Northbound (2011).mkv: Permission denied"] },
    { ...base, id: "old2", state: "done", started_at: at(23), finished_at: at(23), titles: ["Backyard Astronomy, season 1"], places: ["library"], freed_bytes: 0, deleted_files: 10, removed_torrents: 0 },
    { ...base, id: "old1", state: "done", started_at: at(61), finished_at: at(61), titles: Array.from({ length: 14 }, (_, index) => `Forgotten Film ${index + 1} (19${70 + index})`), places: ["library", "downloads", "torrents", "arr"], freed_bytes: 312.4e9, deleted_files: 52, removed_torrents: 11 },
  ];
}
