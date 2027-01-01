// The API between backend and frontend. docs/design.md says what the words mean.
// Times are ISO 8601 in UTC. Sizes are bytes. All fields are always present; null means unknown or none.

export type Kind = "movie" | "tv" | "other";
export type Location = "library" | "linked" | "partial" | "copied" | "downloads";
export type Place = "library" | "downloads" | "torrents" | "arr";

// ---- GET /api/status ----

export type SourceName = "plex" | "transmission" | "radarr" | "sonarr" | "seerr";

export interface SourceStatus {
  state: "ok" | "error" | "off" | "pending"; // pending: not asked yet
  message: string | null; // What went wrong, for people
  updated_at: string | null; // The last time it worked
}

export interface Disk {
  name: string; // For people: the libraries on it, or the share's folder name
  total: number;
  used: number;
  free: number;
}

export interface Status {
  version: string;
  scan: {
    state: "idle" | "scanning";
    started_at: string | null;
    finished_at: string | null; // The last scan that worked. Null: no data yet
    files_seen: number; // Progress while scanning
    error: string | null; // Why the last scan failed, e.g. that the share is away
  };
  sources: Record<SourceName, SourceStatus>;
  allow_delete: boolean;
  disks: Disk[]; // One for each file system that the libraries and downloads are on
  seeding_goal: { min_ratio: number; min_days: number };
  // Root folders in Radarr and Sonarr that aren't among the configured libraries
  suggested_libraries: { path: string; kind: Kind; app: "radarr" | "sonarr" }[];
  revision: number; // Goes up each time the titles change. Fetch them again when it does
}

// POST /api/scan -> 202 Status. Reads the files and asks every source again.

// ---- GET /api/titles ----

export interface Torrent {
  hash: string;
  name: string;
  state: "seeding" | "queued" | "downloading" | "checking" | "stopped" | "error";
  error: string | null;
  progress: number; // 0-1
  ratio: number;
  uploaded: number;
  size: number;
  seeding_seconds: number;
  upload_rate: number; // Bytes per second now
  added_at: string | null;
  last_active_at: string | null;
  trackers: string[]; // Host names
  indexer: string | null; // The name in Radarr or Sonarr, or else the host name of the first tracker. Null: has neither
  goal_met: boolean;
}

export interface Watch {
  // not_in_plex: Plex works but doesn't have it. unknown: Plex is off or hasn't answered
  state: "never" | "partial" | "watched" | "not_in_plex" | "unknown";
  last_viewed_at: string | null;
  last_viewed_by: string | null;
  plays: number;
  episodes_watched: number | null; // Only for tv
  episodes_total: number | null;
}

// Somebody asked for it in Seerr
export interface TitleRequest {
  by: string; // The name shown in Seerr
  at: string | null;
  seasons: number[] | null; // Only for tv. Null: everything, or not known
  viewed: boolean | null; // Whether that person has watched any of it. Null: we can't tell
}

// One of the folders in the libraries that have the same film or series, as the same files
export interface LibraryFolder {
  path: string;
  library: { id: string; name: string } | null;
  app: "radarr" | "sonarr" | null; // Which of them uses this folder
  in_plex: boolean | null; // Null: Plex is off or hasn't answered
}

export interface Title {
  id: string;
  kind: Kind;
  name: string;
  year: number | null;
  sort_name: string; // Lower case, without a leading article
  library: { id: string; name: string } | null; // Null when it is only in the downloads
  path: string | null; // Of the library folder, or of the first download entry
  location: Location;
  size: number; // library_only + linked + downloads_only
  sizes: { library_only: number; linked: number; downloads_only: number; duplicate: number };
  file_count: number;
  season_count: number | null; // Only for tv
  resolution: string | null; // "2160p", "1080p", ... The best one, from the file names
  added_at: string | null; // From Plex, or else the newest main file's date
  watch: Watch;
  torrents: Torrent[];
  ratio: number | null; // All its torrents together. Null without torrents
  ratio_min: number | null; // The lowest of them
  // quality as the app names it, e.g. "Bluray-1080p"; for series the most common. ended: only for series
  arr: { app: "radarr" | "sonarr"; monitored: boolean; quality: string | null; ended: boolean | null } | null;
  requests: TitleRequest[]; // Newest first. Empty when nobody asked, or Seerr is off
  related_id: string | null; // Downloads only: the library title it belongs to, from Radarr/Sonarr's history or the same name and year
  has_symlinks: boolean;
  folders: LibraryFolder[]; // Empty unless there are several. The first one stays when the extra ones are removed
  cleanup_problem: string | null; // Why the extra folders can't be removed by themselves, ready to show. Null: they can
}

export interface TitlesResponse {
  revision: number;
  libraries: { id: string; name: string; kind: Kind }[]; // Any number of each kind, in the order of the configuration
  titles: Title[]; // All kinds in one list. The page filters and sorts
}

// ---- GET /api/titles/{id} ----

export interface TitleFile {
  path: string;
  place: "library" | "downloads";
  size: number;
  file_id: string; // Names with the same id are the same file. A symlink has the id of what it points to
  links: number; // Names this file has
  // copy: in the downloads, with a separate file in the library that has the same content
  state: "library_only" | "linked" | "downloads_only" | "copy" | "symlink" | "broken_symlink";
  main: boolean; // A video that isn't a sample or an extra
  season: number | null;
  download_id: string | null;
}

// One main file of a series, however many names it has
export interface Episode {
  file_id: string; // As in TitleFile
  season: number | null; // Null: couldn't be told from the names
  episodes: number[]; // [1, 2] for S01E01E02. Empty when it couldn't be told
  title: string | null; // From Plex
  file_name: string; // Of the library file, or else of the download
  size: number;
  location: Location; // Never partial
  resolution: string | null;
  watch: Watch; // Without the episode counts
  torrents: string[]; // Hashes of those that have this file, found in Title.torrents. The ratio is the whole torrent's
}

export interface Season {
  number: number; // 0 is specials
  size: number;
  location: Location;
  episode_count: number;
  watch: Watch;
  ratio_min: number | null;
  torrent_count: number;
}

export interface Download {
  id: string;
  path: string;
  size: number;
  linked_size: number; // The part that is also in the library
  torrents: string[]; // Hashes, found in Title.torrents
  shared_with: { id: string; name: string }[]; // Other titles that have files from it
}

export interface TitleDetail extends Title {
  files: TitleFile[];
  episodes: Episode[]; // Empty unless tv. By season and episode
  seasons: Season[]; // Empty unless tv. Also for series that are only in the downloads
  downloads: Download[];
}

// ---- POST /api/plan ----
// Posts need the header X-Cleanout: 1

export interface PlanRequest {
  items: { id: string; seasons: number[] | null }[]; // null: the whole title
  places: Place[];
  include_shared: boolean;
  // Only the extra folders of titles that have several, and the first one stays. Needs whole titles, and only the library
  only_duplicates: boolean;
}

export interface PlanMessage {
  code: string;
  level: "info" | "warning" | "danger";
  message: string; // Ready to show
  title_id: string | null;
}

export interface PlanPlace {
  available: boolean; // False when there is nothing there, or it can't be used now
  selected: boolean;
  forced: boolean; // Selected because of another choice. The reason is in `reason`
  reason: string | null; // Why it is forced or not available
  count: number; // Files for library and downloads, torrents, or titles in Radarr/Sonarr
  bytes: number; // Size of the files there, whether or not it would be freed
  frees_alone: number; // What choosing only this place would free
}

export interface PlanTorrent {
  hash: string;
  name: string;
  ratio: number;
  seeding_seconds: number;
  goal_met: boolean;
  state: Torrent["state"];
}

export interface Plan {
  id: string;
  expires_at: string;
  title_count: number;
  places: Record<Place, PlanPlace>;
  freed_bytes: number;
  // Everything that goes is in these four lists, and nothing else is ever touched
  files: { path: string; size: number; place: "library" | "downloads"; frees: boolean; symlink: boolean }[];
  folders: string[]; // Removed when they are empty after that. A folder that gets something new stays
  torrents: PlanTorrent[]; // Will be removed
  shared: { download_path: string; size: number; torrents: PlanTorrent[]; titles: string[]; included: boolean }[];
  // What Radarr and Sonarr are told. remove: also puts it on their exclusion list, so that no import list adds it again
  arr: { app: "radarr" | "sonarr"; title: string; year: number | null; action: "remove" | "unmonitor"; seasons: number[] | null }[];
  messages: PlanMessage[];
  blockers: string[]; // Ready to show. It can't be carried out when there are any
}

// ---- POST /api/delete {plan_id} -> 202 Job, then GET /api/jobs/{id} ----

export interface JobStep {
  name: "arr" | "torrents" | "downloads" | "library" | "plex";
  state: "pending" | "running" | "done" | "failed" | "skipped";
  done: number;
  total: number;
}

export interface Job {
  id: string;
  state: "running" | "done" | "partial" | "failed"; // partial: something was deleted, but not all
  started_at: string;
  finished_at: string | null;
  titles: string[];
  places: Place[];
  freed_bytes: number; // So far
  deleted_files: number;
  removed_torrents: number;
  steps: JobStep[];
  errors: string[];
}

// ---- GET /api/history -> { jobs: Job[] }, newest first ----

// ---- Errors: any 4xx or 5xx has { error: string }, ready to show. An unknown or used plan is 409 ----
