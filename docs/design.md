# Cleanout: design

A web app for one power user who wants to free space where their films and series are. It lists every film and series, in a
view each, with the space it takes, when anyone last watched it, whether it is in the library, the
downloads or both, and how its torrents are doing. It deletes from one of those places or all of them.

This file is the contract between the parts. `frontend/src/api/types.ts` is the API, and wins if the
two disagree.

## The world it runs in

Nothing about one person's setup may be built in. Others have other names, and **any number of
libraries**: none, one or ten of each kind (`movie`, `tv`, `other`), on one share or on several mounts.
They all come from the configuration. Nor may it matter where the files are: on a local disk, or on a share from any NAS
or server. The examples and most of the fake data use one file system, mounted in the container as `/mnt/share`:

```text
/mnt/share/movies/Some Film (2019)/Some Film (2019) Bluray-1080p.mkv    library, films
/mnt/share/kids/...                                                     library, films
/mnt/share/concerts/...                                              library, films
/mnt/share/shows/Some Show/Season 01/Some Show - S01E01 - ....mkv       library, series
/mnt/share/tv-kids/...                                                  library, series
/mnt/share/DL/...                                                       downloads, Transmission
/mnt/share/DL/radarr, DL/sonarr, ...                                    downloads by category
```

- **Hard links.** Radarr and Sonarr import by hard link: the library file and the download are the same
  file with two names. They take up space once, and space is freed only when the **last** name is gone.
  This is the most important fact in the product. Files are the same when `(st_dev, st_ino)` match.
- **Network shares** can be wrong about links. On an SMB share that was measured, `(st_dev, st_ino)` was reliable, but
  `st_nlink` was often too low: right after a folder was listed, a third of the linked files said 1. Asked again after the
  client's cache time (`actimeo`, 1 second there) nearly all were right, but not every one. So it never proves that there is no other name. Use
  `links = max(st_nlink, names we found)`, and in a plan ask with `lstat` more than a second after the listing. If
  `st_nlink` is higher than the names we found, there is a name outside the folders we scan, and
  deleting ours frees nothing.
- **Symlinks** in the library into the downloads are supported too, but are rare.
- **Copies:** sometimes an import becomes a copy. Same content twice, twice the space.
- A network share can be mounted `soft`. When its server is slow or away, a single call can fail with `EIO` or `ETIMEDOUT` in the middle of a scan.
  A folder that can't be read is unknown, not empty.
- Torrents can also seed straight from a library folder, with no name in the downloads.
- Nobody may assume the files are there. If a disk or share isn't mounted, the folder is missing or empty.
- Sizes are `st_size`. Never read the contents of a file.
- Names can have any Unicode, quotes, `#`, `%`, newlines are not expected, and invalid UTF-8 must not
  crash anything (`surrogateescape` inside, replaced in JSON, and files are addressed by ID).
- Scale: 3000 films, 400 series, 40 000 files, 3000 torrents. The list must stay quick.

Other services, each optional (`off` when it has no URL) and each allowed to be down:

| Service | Used for |
| --- | --- |
| Transmission 4.0.5 (RPC) | Torrents, state, ratio, seeding time; removing torrents |
| Plex | Last viewed by anyone, plays, when it was added; asked to rescan a folder after a delete |
| Radarr, Sonarr (v3 API) | What a title and a download are, quality, whether it is monitored; removing the title, so that it isn't downloaded again |
| Seerr (v1 API, also Overseerr and Jellyseerr) | Who asked for a title, and when. Only read |

Each has its own idea of paths, so each but Seerr has a `path_map` (longest prefix wins). Plex sees
`/movies/...` where we see `/mnt/share/movies/...`.

## Titles

**Library title:** one folder (or one loose video file) directly in a library. Name and year come from
`Name (Year)`. Season comes from the folder (`Season 1`, `Season 01`, `Specials` = 0) or else from `S01E02` in the file's name, or `S01` in
the name of a folder such as `Some.Show.S01.1080p-GRP`.

A library of kind `other` (courses, home videos, ...) works the same, without seasons. It is shown in the view Other.

**Download entry:** one entry directly in a downloads folder. Folders that only group entries are looked
into, not listed: the configured `containers` (`radarr`, `sonarr`), and every `downloadDir` that
Transmission reports inside the downloads, and the folders around a container. A container can also be for something else (`lidarr`, `readarr`), whose entries are of kind `other`. Each entry knows the torrents whose files are in it. Several
torrents can share the same files (cross-seeding). Transmission's folders can have `..` or lead through symlinks, so they are
compared by where they really are. So are the folders inside a torrent, when one of them is a symlink. An error while looking
is an error for Transmission as a whole: a torrent that uses our files would otherwise seem to be somewhere else.

A symlink to a *configured* container, or to a whole library or downloads folder, belongs to no title. One to a folder that is
only a container because a torrent has it as its `downloadDir` does: it can just as well be a season whose torrents have no
folder of their own, and then the season would be emptied without a word.

An entry is attached to each library title it shares a file with (hard link, or symlink target). If it
shares none, but a video in it has the same size (over 10 MB) as a video in a library title, and the
parsed name matches or the file name is the same, it is a **copy** and is attached too.

**Packs and single episodes.** A series can come as one torrent for everything, one per season, one per
episode, and any mix of them, also within one season and with the same episode in several. So the link
between series and downloads is always per file, never per folder name. `S01E01E02` and `S01E01-E03` are one file
with several episodes. A single episode can be a loose file directly in the downloads, or a folder with one video.

**Downloads-only title:** what is left, grouped by parsed name and year (films) or parsed name (series). A file whose name says
nothing (`S01E01.mkv`) has the name of its folder. Entries are never grouped only because the history has them as the same title.
Its kind comes from, in order: `SxxEyy`/`Season n`/`SxxE..` pattern → tv; container or label (`radarr`,
`sonarr`, `tv-sonarr`, ...); a year and a video file → movie; else `other`. If a library title has the same
name and year, `related_id` points to it: typically an old version left after an upgrade.
A downloads-only series is **one** title however many packs and episodes it consists of. It has seasons like any other, from
the file names, and they can be chosen when deleting.

`location` of a title, decided by its main files (videos that aren't samples or extras; all files if
there are none):

| Value | Meaning | Shown as |
| --- | --- | --- |
| `library` | No main file is in the downloads | Library only |
| `linked` | Every main file is also in the downloads, as the same file | Linked |
| `partial` | Some are linked, others only in the library | Partly linked |
| `copied` | At least one is in the downloads as a separate copy | Copied |
| `downloads` | Not in the library | Downloads only |

Sizes count each file once however many names it has: `library_only + linked + downloads_only = size`.
`duplicate` is the part of `downloads_only` that is a copy of a library file. A download entry shared by
several titles gives each title the files linked to it; its other files belong to the first title by name.

**The same files in several folders** are one title. It happens when Radarr begins to use another naming format and the old
folder is left, or when a film is in two libraries on purpose. Folders, in one library or several, are put together when they are of
the same kind, share at least one main file (the same file on the disk, not a symlink), and either have the same main files or the
same name, without things like `{tmdb-123}`, and a year that doesn't contradict it. So a folder with a whole trilogy isn't put together
with its films, and the same film as two different files is still two titles.

`folders` has all of them, and is empty for everything that is in one folder. The first is the one that stays in a cleanup: the one that Radarr or
Sonarr knows, or else has all the files, or has a torrent that seeds straight from it, or is in Plex. The title has its name, ID
and path from that one, and files, downloads, torrents and views from all of them. Something watched in one of them is watched.

**What Radarr and Sonarr know** makes the guesses above better, and is never required:

- **Titles:** a library folder with the same path as one of theirs gets its name and year, quality, whether it is
  monitored, and for series whether it has ended.
- **History:** an import has the torrent's hash in `downloadId`. So a download that isn't linked to anything gets its kind, name and
  `related_id` from the title it was imported to or grabbed for, before any guess from the release name. That is how an
  old version left after an upgrade is found for sure.
- **Root folders** that aren't in our configuration are suggested in the status. They are never added by themselves,
  because the configuration decides where files may be deleted.

They never decide whether two names are the same file, what is deleted, or what is freed. Only the disk does.

**Watched:** by anyone on the server, not only the owner of the token. Plex's `lastViewedAt` on an item is only
the token owner's, so the history (`/status/sessions/history/all`) is read too and the newest wins. A
series counts episodes.

**Requests:** Seerr knows titles only by their IDs, never by path or name. So a request belongs to the title with the same
TMDB or TVDB ID, which comes from Radarr and Sonarr, or from Plex (`includeGuids=1`) for what those don't
have. Whether the person who asked has watched it comes from Plex's history, by their Plex account (`plexId`). It is null
when that can't be told. A plan says who asked for what is deleted, as information, and says it if they haven't watched
it. Like the other apps, Seerr never decides what is deleted. It finds out by itself that a title is gone.

- TMDB numbers films and series separately, so the kind must match too.
- The owner of the server is account 1 in Plex and has another number in `plexId`. They are recognized by `plexUsername`
  being the name of account 1.
- A request for some seasons counts as viewed when any episode of those seasons is. Other seasons don't count.
- Two titles with the same ID, such as the same film as two different files, both have the request. One that is only in the downloads has it only if Radarr or Sonarr
  says what it is, and it isn't an old version of a library title (`related_id`).

**Episodes:** the details of a series have one entry for each main file, with its own location, watch state and the
torrents that have that very file. A season pack is then on every episode in it, and a single only on its own.

- A copied episode is two files, so it has two entries, both with the location `copied`.
- A file with several episodes has their names joined with ` / `, and its plays are the sum, as for a season.
- A version that Plex doesn't have is `not_in_plex` and has no name, also when Plex knows another version of it.

**Indexer:** where a torrent came from, in order:

1. The `indexer` in the newest `grabbed` event of Radarr or Sonarr for its hash, without the ` (Prowlarr)` that Prowlarr
   adds.
2. The name that all other torrents with the same tracker host have from 1, if they agree. Cross-seeds and torrents
   added by hand have no history of their own. Only torrents that are in Transmission now count, since the history doesn't
   say which tracker the others had. So the name can become the host name when the last of them is removed.
3. The host name of its first tracker.

It is only for showing and filtering, and never decides what is deleted. A title shows the indexers of the torrents it has
now, so one without torrents has none.

**Torrent ratio** is `uploadedEver / sizeWhenDone`, because `uploadRatio` is meaningless for cross-seeds. A
torrent has met its goal when `ratio >= min_ratio` or `seeding time >= min_days` (from the config).

## Deleting

Two steps. `POST /api/plan` works out exactly what would happen, and `POST /api/delete` does only that.

**Everything that goes is shown before it is confirmed:** each file, symlink, folder, torrent and title in Radarr or
Sonarr, by its full name, open and without leaving any out. Ignored files and small ones are no exception. What isn't in
the plan that the person confirmed is never deleted: if something new has to go too, the answer is 409 and a new plan.
`files`, `folders`, `torrents` and `arr` in the answer are made from the very lists that the job works through. A folder is only in
`folders` if everything in it goes. Only `messages` are put together when there are many of a kind. The tests, also those with random worlds, check
that what a job has deleted, removed and told Radarr and Sonarr is in those four lists.

A plan is valid for 10 minutes and once.

**It is planned again when the person confirms.** `POST /api/delete` scans everything, asks Transmission for all torrents with
all their files, and makes the plan once more from the same choices. If the files (path, size, time, which file it is), folders,
torrents, actions in Radarr and Sonarr, shared downloads or the freed space differ, nothing is deleted. Nor if something that was to
stay is gone, which is another name of a file or a copy of it, or if there is a warning that the person hasn't seen. The answer is 409, as for an
expired plan, and says what has changed. A new ratio or upload rate is no difference, and warnings are compared by their code and
title, since the number of days in them goes up by itself. So the request takes as long as a
scan. A scan that started earlier but ends later doesn't replace what it found. All other open plans are dropped when a job starts. A file that is still being downloaded grows all the time, so its torrent has
to be paused first, and the answer says that.

**Places** the user can choose, one or several:

| Place | What it does |
| --- | --- |
| `library` | Deletes the library folder (or the chosen seasons) |
| `downloads` | Deletes the attached download entries (for chosen seasons, those with files from them) |
| `torrents` | Removes the torrents from Transmission; the files stay unless `downloads` is chosen too |
| `arr` | Removes it from Radarr/Sonarr with an import exclusion; for chosen seasons, unmonitors them |

**Rules**

1. `downloads` forces `torrents` when a torrent uses the files. A torrent without files is an error forever. So
   does `library`, when a torrent seeds straight from the library folder.
2. A library symlink whose target is deleted would be left dangling: `library` is forced, but takes only those symlinks, never
   other library files, and the plan says which titles lose some. If the symlink belongs to a title that isn't selected, or a torrent that stays needs it,
   that is a blocker. Every step counts when a symlink leads to another, and a symlink to a folder leads to all that is in it.
3. A download entry is **shared** when it also has files linked to a title, or a season, that isn't
   selected. Shared entries and their torrents are kept, and the plan says so, unless `include_shared` is
   true. The library copies of the others survive in any case, since they are hard links. For this and for the warnings, every file
   that is large (10 MB) or has the number of another season counts, not only the main ones. An `.iso` can be a whole film, and so can a
   video in a folder called `Other`. Small files count when they add up to that, as the songs of an album do.
   A sample is the exception: nearly every scene release has one, and a warning about each would teach people to ignore them. A
   video under 300 MB with `sample` in its name, or in a folder `Sample`, gives no warning and doesn't make anything shared, unless
   the library has the same file, or it is all that a library title has. It is listed in the plan like every other file.
4. A plan reads the disk again (`lstat`, and a new listing of the folders) and asks Transmission again, with all lists of files. It never
   trusts the last scan.
5. If Transmission can't be reached, `downloads` and `torrents` are blocked, since we can't know what is
   being seeded. `library` still works, unless there has never been an answer, not even a saved one: a torrent can
   seed straight from the library. If Transmission is `off`, everything can be deleted.
6. `freed_bytes` counts a file only when every name it has is in the plan, and `links` says there is no other.
7. Warnings, at least: the freed space is 0 or less than expected because of remaining links; a torrent hasn't met its
   goal; a torrent is still downloading; `library` without `arr` while it is monitored
   (it will be downloaded again); a download has something that the library doesn't; shared entries kept or included; names outside the scanned folders; Transmission had torrents
   before and has none now.
8. What may be a torrent's file, but can't be told for sure, blocks: a torrent whose files aren't on our disk where Transmission says
   (a missing `path_map`) with a name that is also in the plan, or a path that differs from ours only in upper and lower case. When
   the files are there, and aren't the same files as ours, the path is right and the torrent has nothing to do with the plan. So the
   whole share should be mounted, or an album with the name of a film blocks it. All files of a finished torrent must be there, since
   one of them can be a leftover. A torrent in one of our own folders, where nothing of it is found, is checked in the same way.
9. A finished torrent without a list of files is an error for Transmission as a whole, and not a torrent that uses nothing.

**Cleaning up a duplicate**

Deleting a title that is in several folders takes all of them, and the plan lists every file, as always. With `only_duplicates` a plan takes only
the extra folders, whole, and nothing else: `places` must be `library` alone, and no seasons can be chosen. Downloads, torrents, Radarr and Sonarr are left as
they are.

- It is refused when the choice isn't clear or something would be lost: Radarr or Sonarr uses an extra folder too, a torrent seeds straight from
  one, or one has a main or large file that the folder that stays doesn't have. `cleanup_problem` says why, before anyone asks for a plan.
- It is also refused when the title isn't in several folders any more, and when Radarr (for films) or Sonarr (for series) is configured but doesn't
  answer, since nobody knows then which folder it uses.
- A name of a file is only removed while the folder that stays still has the file. Another name in the downloads doesn't make up for it.
- Small files that only the extra folder has, such as a poster, go, and the plan warns about them.
- If Plex only has the extra folder, the plan warns that the title can be missing there for a while. Plex is asked to look in the folder that stays first.

**Carrying it out**

- Order: Radarr/Sonarr, torrents (`torrent-remove` with `delete-local-data: false`), download files,
  library files, empty folders, Plex rescan. If a service fails, stop before anything that depends on it, and say what was done and what was not.
- One download or title at a time, and a symlink before what it leads to. Transmission is asked right before each of them,
  and what a torrent uses by then is kept, with all that it leads to.
- Right after a start, Transmission answers before it has loaded its torrents, so all of them seem to be gone. It is therefore always
  asked for all of them. When none of those outside the plan are there any more, that counts as no answer, and no more downloads are
  deleted. If the plan removes every torrent there is, nothing is left to compare with, and the answer is believed.
- Right before each `unlink`: `lstat` again, and skip with an error if the inode, size or modification time isn't what the plan
  saw, or if the plan said that another name or a copy of the file stays and that is gone. A name outside our folders doesn't
  make up for the one in the library.
- When Cleanout is stopped, it stops before the next file, torrent or title in Radarr and Sonarr.
- A missing file counts as gone only while its library or downloads folder is still the same folder, so that an empty mount point isn't taken for it.
- A file is freed when the job removed its last name, whoever removed the others.
- Never follow symlinks. Never touch anything whose real parent folder is outside the configured
  libraries and downloads. Never delete a library or downloads folder itself, or a container. Only `unlink` files in the plan, and
  `rmdir` folders that became empty. No `rmtree`.
- Ignored folders inside a title or download that is deleted as a whole, such as the `.@__thumb` that a QNAP makes, go too, with their
  files listed in the plan. Otherwise the folder would be left behind. They are still ignored everywhere else, and when only some seasons are chosen.
- One file that fails doesn't stop the rest. The job ends as `partial` and lists the errors.
- `allow_delete: false` is the default. Plans still work, and the UI says that deleting is turned off.
- Every job is appended to `/data/history.jsonl`.

**If the files are away**, as when a disk or share isn't mounted: a scan where a configured folder is missing, where any folder can't be read for another reason than that it
was just removed, or where a library or downloads folder that had files is
empty, fails. So does one where such a folder isn't the same one at the end as at the start. The old result is kept and the UI says so. It must never look as if everything is gone, and plans are blocked.

An empty folder is believed when it has the inode that it had, and its mount is surely there: another library or downloads folder was on the same device at the last good
scan, both are on one device now, and the other one still has a file from that scan (path, inode and size). A new file proves nothing,
since a download client can write to the local disk while the share is away. The two are only compared with each other, because the
number of a device changes when a share is mounted again. Otherwise, as for the only folder or one on a mount of its own, the
person has to remove `cache.json` if they emptied it themselves, and the message says so.

## Configuration

`/config/config.yml`, or the path in `CLEANOUT_CONFIG`. Unknown keys are an error with a clear message.

```yaml
share: /mnt/share # Optional. What relative paths below start from; each can also be absolute, on another mount
libraries: # Any number of each kind: movie, tv or other. The names must be unique
  - { name: Movies, kind: movie, path: movies, plex_path: /movies }
  - { name: Kids, kind: movie, path: kids, plex_path: /kids }
  - { name: Concerts, kind: movie, path: concerts, plex_path: /concerts }
  - { name: TV Shows, kind: tv, path: shows, plex_path: /shows }
  - { name: TV Kids, kind: tv, path: tv-kids, plex_path: /tv-kids }
downloads:
  - path: DL
    containers: [radarr, sonarr] # Folders that group downloads
    exclude: [books, incomplete] # Left alone completely
ignore: ["@Recycle", "@Recently-Snapshot", ".@__thumb", "#recycle"] # Folder names, anywhere. This is the default, from QNAP and Synology
transmission:
  url: http://transmission:9091/transmission/rpc
  username: transmission
  password_file: /run/secrets/transmission # Or CLEANOUT_TRANSMISSION_PASSWORD
  path_map: {} # Their path: ours
plex:
  url: http://plex:32400
  token_file: /run/secrets/plex # Or CLEANOUT_PLEX_TOKEN
  verify_tls: true
radarr:
  url: http://radarr:7878
  api_key_file: /run/secrets/radarr # Or CLEANOUT_RADARR_API_KEY
  path_map: {}
sonarr:
  url: http://sonarr:8989
  api_key_file: /run/secrets/sonarr # Or CLEANOUT_SONARR_API_KEY
  path_map: {}
seerr:
  url: http://seerr:5055
  api_key_file: /run/secrets/seerr # Or CLEANOUT_SEERR_API_KEY
seeding: { min_ratio: 1.0, min_days: 14 }
refresh: { files_hours: 1, torrents_seconds: 60, plex_minutes: 15 }
allow_delete: false
```

No folder may be inside another one or be the same as another one, also when they have different paths, as with two volumes in Docker.
Otherwise the last name of a file would look like one of two. The configuration shows some of it, and a scan finds the rest: it fails
when one of the folders turns up inside another one, by device and inode.

Plex's path map comes from `plex_path`, which is the same as the library's path when left out. `files_hours` can be a decimal:
reading 12 000 files over SMB took 5 seconds. Secrets are never logged or sent to the browser.

## Security

It has no login of its own and must run behind one, such as a reverse proxy that asks for it. Against other web pages in the same browser:
every `POST` needs the header `X-Cleanout: 1` and `Content-Type: application/json`, and a request whose
`Sec-Fetch-Site` is present and not `same-origin` is refused. No CORS. A strict `Content-Security-Policy`
(`default-src 'self'`), `X-Frame-Options: DENY`. Everything the page needs is served by the app itself.

## Parts

| Folder | What | Made with |
| --- | --- | --- |
| `backend/` | The API, and serves the built page | Python 3.14, FastAPI, uvicorn, httpx, PyYAML; pytest |
| `frontend/` | The page | React 19, TypeScript, Vite; Vitest. No component or CSS library |
| `dev/` | The fake setup: seed data, real Transmission, fake Plex, Radarr, Sonarr and Seerr | Python standard library |
| `Dockerfile` | One image: builds the page, runs the API on port 8080 as any UID | |

The dev stack publishes only on `127.0.0.1`: the app on 8484, Transmission on 19091.

## The fake data

`dev/seed.py` builds everything from scratch in `dev/data/` (ignored by git), the same every time. Files are
sparse, so that a 60 GB film takes no space, and full of zeros, so that a torrent's piece hashes can
be computed without reading it. Dates are relative to now.

`dev/data/expected.json` has what the app should find, and `dev/verify.py` compares it with the running app.
It must cover at least:

| Case | Expected |
| --- | --- |
| Release name that can't be parsed (`xyz-abc123`), known from Radarr's history | `downloads`, kind `movie`, right name, `related_id` |
| The same for an episode, from Sonarr's history | `downloads`, kind `tv`, right series |
| A root folder in Sonarr that isn't configured | suggested in the status |
| Radarr and Sonarr down or off | the same titles, locations and sizes, apart from the two cases above |
| Torrent that seeds straight from a library folder, with no download | `library` with 1 torrent; deleting the library copy forces the torrent |
| Seasons named `Season 1`, `Season 01` and `Some.Show.S02.1080p-GRP` inside a series | all in the right season |
| Other containers in the downloads (`lidarr`, `readarr`) | entries of kind `other` |
| Requested in Seerr by someone who has watched it; by someone who hasn't; by two people; by someone without a Plex account | shown on the title, `viewed` true, false, and null |
| Requested, and not in Radarr but known to Plex | matched through Plex's IDs |
| Two seasons of a series requested by different people | `seasons` on each request |
| Requested, but not on the disk | ignored |
| Seerr down or off | everything else the same |
| A season where an episode is in both a pack and a single, one only in the pack, and one in no torrent | `torrents` on each episode |
| Torrent with an indexer in the history, with and without ` (Prowlarr)` | that name, without the suffix |
| Cross-seed without history, whose tracker host has one name in the history; two names; none | that name; the host; the host |
| Torrent without a tracker and without history | no indexer |
| Film in the library only, no torrent | `library`, watch states of every kind across several films |
| Film hard linked to a seeding torrent, high ratio | `linked` |
| The same, ratio 0.2 after two days | `linked`, goal not met |
| Linked, but the torrent is gone from Transmission | `linked`, no torrent |
| Linked, torrent stopped; another with an error | `linked` |
| Copied instead of linked | `copied`, `duplicate` > 0 |
| Symlinked into the library | `linked`, one symlink |
| Downloads only, seeding; another without a torrent | `downloads` |
| Old version left after an upgrade | `downloads` with `related_id` |
| Torrent still downloading | `downloads` |
| Torrent with three films (a trilogy), two in the library | shared entry |
| Cross-seed: one film, two torrents, two download folders, three names | `linked`, 2 torrents |
| Two torrents that use the very same files | `linked`, 2 torrents, 1 entry |
| A file with a name outside the scanned folders | deleting frees nothing |
| Film in both Movies and Kids as the same file, with and without a download | one title with two folders |
| Film in two folders of one library as the same file, where Radarr uses one and Plex shows the other | one title; a cleanup takes only Plex's folder |
| The same, with one more version in the folder that stays | a cleanup leaves it |
| The same, with one more version in the extra folder | no cleanup |
| Loose video file directly in the library and in the downloads | works like a folder |
| Library folder with no video, only leftovers | `library`, tiny |
| Names with `æøå`, `'`, `"`, `&`, `#`, `%`, `?`, `:`, Japanese, very long | shown and deletable |
| Series with every episode linked through season packs | `linked` |
| Series with some seasons linked and older ones library only | `partial` |
| Series linked through many single-episode torrents | `linked` |
| Series with a season pack for one season, single-episode torrents for the next, and one season with both, where the same episode is in a pack and a single | `linked`; deleting one season takes exactly its pack and its singles |
| Series downloaded as loose single-episode files directly in `DL`, no folder | `linked` |
| Series only in the downloads, as a season pack and a few single episodes | one title, with seasons |
| Files with several episodes, `S01E01E02` and `S01E03-E04` | counted as episodes, in the right season |
| More than one library of each kind, one of kind `other`, and one on another mount than the share | all found |
| Series with one torrent for all seasons | deleting one season keeps the shared torrent |
| Series with specials, and one half watched | season 0, `partial` watch |
| Series only in the downloads | `downloads`, kind `tv` |
| Downloads that are neither (music, software) | kind `other` |
| Excluded folder `DL/chaptarr`, `@Recycle`, a sample, subtitles, `.nfo`, posters | ignored, or not main files |
| Something watched only by another user than the owner | last viewed by them |
| Same film twice in the library in different folders, as different files | two titles |
| A title Plex doesn't know | watch state `not_in_plex` |

`dev/seed.py --scale N` also adds N generated films and N/8 series, to test speed.
