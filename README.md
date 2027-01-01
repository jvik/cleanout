# Cleanout

Shows every film and series you have with the space it takes, when anyone last watched it, whether it is in
the library, the downloads or both, and how its torrents are doing. And deletes it, from one of those places
or from all of them.

It works with Plex, Transmission, Radarr, Sonarr and Seerr, and each of them is optional. The files can be on a
local disk, or on a share from a NAS or another server. Cleanout only needs them mounted where it runs.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/films-dark.png">
  <img alt="The list of films, with their size, location, last view, torrents and ratio" src="docs/screenshots/films-light.png">
</picture>

<details>
<summary>More screenshots</summary>

A series, with its seasons:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/series-dark.png">
  <img alt="The list of series, with the details of one of them next to it" src="docs/screenshots/series-light.png">
</picture>

Everything that goes is shown before you delete it:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/delete-dark.png">
  <img alt="The dialog for deleting a film, with every file, folder and torrent that goes" src="docs/screenshots/delete-light.png">
</picture>

</details>

## Hard links

Radarr and Sonarr import by hard link: the file in the library and the download are the same file with two
names. That takes up space once, and it is freed only when the **last** name is gone. Cleanout finds these by
comparing the files themselves, not their names, and shows what a deletion really frees before you do it.

| Location | Meaning |
| --- | --- |
| Library only | Not in the downloads |
| Linked | In both, as the same file |
| Partly linked | Some episodes are in both, others only in the library |
| Copied | In both, as separate files. Takes up the space twice |
| Downloads only | Not in the library |

## Trying it

Needs Docker, [just](https://just.systems) and Python. This starts it with fake films and series, real
Transmission, and fake Plex, Radarr, Sonarr and Seerr, at <http://127.0.0.1:8484>:

```sh
just up
```

Delete whatever you like there, and get it all back with `just reset`. `just seed --scale 3000` followed by
`just up` adds thousands of titles, to see how it handles a large library.

| Command | What it does |
| --- | --- |
| `just up` | Build and start everything |
| `just reset` | Make the fake data again |
| `just test` | The tests of the backend and the page, and checks of types and style |
| `just verify` | Compare what the app shows with what was seeded |
| `just verify-delete` | Delete in many ways, and check that nothing else was touched. `just verify-delete films` is only a part of it |
| `just screenshots` | Take the pictures in this file again |
| `just logs app` | Follow the log |
| `just down` | Stop |

## Requirements

This is what it supports for now:

| What | Needs |
| --- | --- |
| Machine | 64-bit x86 (amd64) with Docker. There is no image for ARM, such as a Raspberry Pi |
| Files | A file system with inode numbers that stay the same, or hard links can't be found. Made for local disks and SMB shares. NFS isn't tested |
| Address | A host name of its own, such as `cleanout.example.com`. It can't be in a folder, such as `example.com/cleanout` |
| Login | Something in front that asks for one, such as a reverse proxy |

The services are all optional, and there can be one of each:

| Service | Supported | Not supported |
| --- | --- | --- |
| Downloads | Transmission, tested with 4.0.5 | Other torrent clients, such as qBittorrent, and Usenet |
| Watch history | Plex, with the token of the account that owns the server | Jellyfin and Emby |
| Library | Radarr and Sonarr, with their v3 API | A second Radarr or Sonarr, such as one for 4K |
| Requests | Seerr, Overseerr and Jellyseerr | |

Cleanout must be able to read every folder in the libraries and downloads, or the scan fails. Add those it can't read,
such as `lost+found` at the top of a disk, to `ignore` in the configuration. By default, that only has the folders that
QNAP and Synology use for recycle bins, and QNAP's for snapshots and thumbnails.

**Without support for your download client, Cleanout can't see what is being seeded**, and doesn't warn you before it
deletes those files.

## Setting it up

1. Copy [config.example.yml](config.example.yml) and change it. Add as many libraries as you have.
2. Mount the folders with the libraries and the downloads. Put them in **one** mount when they are on the same
   file system, and use the paths that the other services use, or fill in `plex_path` and `path_map`. Mount the
   **folder around them all**, also if Cleanout only looks in some of what is in it. Then it can see that a torrent with
   your music is somewhere else, and doesn't refuse to delete a film because an album has the same name.
3. Run the container as the user that owns the files, with a folder for its own data:

   <!-- x-release-please-start-version -->

   ```yaml
   services:
     cleanout:
       image: ghcr.io/jvik/cleanout:0.2.0
       user: "1000:1000"
       read_only: true
       cap_drop: [ALL]
       security_opt: ["no-new-privileges:true"]
       volumes:
         - ./config.yml:/config/config.yml:ro
         - ./secrets:/run/secrets:ro
         - ./data:/data
         - /path/to/media:/mnt/share # The same as `share` in the configuration
   ```

   <!-- x-release-please-end -->

   If the folder is a network share, mount it on the machine that runs Docker first.

4. Put it behind a login, such as a reverse proxy that asks for one. **It has none of its own**, and whoever can open
   it can delete everything in the configured folders.
5. Look around. Deleting is off until you set `allow_delete: true`, but you can already open the dialog and
   see what would happen.

It only deletes inside the libraries and downloads in the configuration. If Radarr or Sonarr uses a folder that
isn't there, it says so, but never adds it by itself.

## Good to know

- **Deleting only the library copy of a linked title frees nothing.** Delete the download too, or only the
  torrent's files if you want to keep seeding.
- **Seeding goal:** `seeding` in the configuration is your own rule for when a torrent has given enough back. It
  only decides the warnings and filters. Cleanout doesn't know the rules of your trackers.
- **Packs:** when a torrent also has seasons or films that you keep, it stays unless you choose to include it.
- **Duplicate folders:** a title with the same files in several library folders is shown once, with a mark. Open it to
  remove only the extra folders. The one that Radarr or Sonarr uses stays. It tidies up, but frees almost nothing, as the
  files take up space only once. Deleting the title itself takes all of its folders.
- **Radarr and Sonarr:** a title you delete is removed there too, unless you turn that off. Otherwise they may
  download it again.
- **Recycle bins and snapshots** where the files are can hold on to what you delete. Then the space comes back later.
- **Folders that a NAS makes by itself**, such as recycle bins, are left out of the list. `ignore` in the configuration
  says which names. Your own list replaces the default one. Those inside a title still go when you delete all of it.
- **The files are away**, such as when a disk or share isn't mounted: the last list stays, and nothing can be deleted
  until they are back.

`/data` holds the last scan and `history.jsonl`, a record of everything that was deleted.

## How it is made

[docs/design.md](docs/design.md) says what every part does and why. Read it before you change how files are matched or
deleted. `backend/` is Python with FastAPI, `frontend/` is React, and `dev/` has the fake data and services.

### Screenshots

`just screenshots` takes the pictures in `docs/screenshots`, in light and dark. They show made-up titles, never your own.
GitHub Actions runs it when `frontend/` changes on `main`, and commits the pictures that changed. So pull before you go on
working, and run it yourself only to see them first. To add a picture, add it to `SHOTS` in `frontend/screenshots.mjs`, with the
address it starts at, and `steps` if something must be clicked first:

```js
history: { at: "/?view=history" },
```

Then show it here, in the colours that the reader uses:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/history-dark.png">
  <img alt="What was deleted earlier" src="docs/screenshots/history-light.png">
</picture>
```

### Releasing

GitHub Actions runs every test on each push, also the deletions on the fake data, and publishes an image to
`ghcr.io` under the name of the repo only if all of them pass. It skips a push that only changes this file or `docs/`.

| What | Image tag |
| --- | --- |
| A commit on `main` | `main` |
| A release | `1.2.3` and `latest` |

[release-please](https://github.com/googleapis/release-please) makes the releases. It keeps a pull request open with the
next version and its changelog. **Merge that to release.** It changes the version in the code and here, and makes the tag.

It reads the commit messages on `main`, so start them with what they are:

| Commit | Next version after 0.1.0 |
| --- | --- |
| `fix: Keep the order of the columns` | 0.1.1 |
| `feat: Show who asked for a film` | 0.2.0 |
| `feat!: Rename a setting`, for what breaks a set-up that works | 0.2.0, and 2.0.0 after 1.0.0 |
| `docs:`, `test:`, `refactor:`, `ci:`, `chore:` | No release by itself |

A message without any of these is left out of the changelog, and makes no release. GitHub must allow the pull request:
Settings > Actions > General > Allow GitHub Actions to create and approve pull requests. It opens
without waiting for the tests. They run again when it is merged, and nothing is released unless they pass.
