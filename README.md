# Cleanout

Shows every film and series on a NAS with the space it takes, when anyone last watched it, whether it is in
the library, the downloads or both, and how its torrents are doing. And deletes it, from one of those places
or from all of them.

It works with Plex, Transmission, Radarr, Sonarr and Seerr, and each of them is optional.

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

Needs Docker, [just](https://just.systems) and Python. This starts it with a fake NAS, real Transmission and
fake Plex, Radarr and Sonarr, at <http://127.0.0.1:8484>:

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
| `just verify-delete` | Delete in many ways, and check that nothing else was touched |
| `just logs app` | Follow the log |
| `just down` | Stop |

## Setting it up

1. Copy [config.example.yml](config.example.yml) and change it. Add as many libraries as you have.
2. Mount the folders with the libraries and the downloads. Put them in **one** mount when they are on the same
   file system, and use the paths that the other services use, or fill in `path_map`. Mount the **whole share**, also if
   Cleanout only looks in some of its folders. Then it can see that a torrent with your music is somewhere else, and doesn't
   refuse to delete a film because an album has the same name.
3. Run the container as the user that owns the files, with a folder for its own data:

   ```yaml
   services:
     cleanout:
       image: ghcr.io/jvik/cleanout:0.1.0
       user: "1000:1000"
       read_only: true
       cap_drop: [ALL]
       security_opt: ["no-new-privileges:true"]
       volumes:
         - ./config.yml:/config/config.yml:ro
         - ./secrets:/run/secrets:ro
         - ./data:/data
         - /mnt/download:/media/share
   ```

4. Put it behind a login. **It has none of its own**, and whoever can open it can delete everything in the
   configured folders.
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
- **Radarr and Sonarr:** a title you delete is removed there too, unless you turn that off. Otherwise they may
  download it again.
- **Recycle bins and snapshots** on the NAS can hold on to what you delete. Then the space comes back later.
- **The NAS is away:** the last list stays, and nothing can be deleted until it is back.

`/data` holds the last scan and `history.jsonl`, a record of everything that was deleted.

## How it is made

[docs/design.md](docs/design.md) says what every part does and why. Read it before you change how files are matched or
deleted. `backend/` is Python with FastAPI, `frontend/` is React, and `dev/` has the fake NAS.

### Releasing

GitHub Actions runs every test on each push, also the deletions on the fake NAS, and publishes an image to
`ghcr.io` under the name of the repo only if all of them pass:

| Push | Image tag |
| --- | --- |
| A commit on `main` | `main` |
| The tag `v1.2.3` | `1.2.3` and `latest` |

To release, change `__version__` in `backend/cleanout/__init__.py`, commit, and push a tag with the same version.
