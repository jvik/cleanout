"""The building blocks that dev/seed.py makes the fake NAS from.

Paths are always written as the containers see them, /mnt/share/... and /mnt/archive/...

What the app should find is added up here while the files are made, from what each scenario says that
it makes. It is never read back from the disk, so that it stays a check on the app.
"""

import hashlib
import json
import os
import random
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

SHARE = "/mnt/share"
ARCHIVE = "/mnt/archive"
GB = 1000**3
MB = 1000**2
KB = 1000
DAY = 86400
BLOCK = 16 * 1024  # Transmission counts what it has in blocks of this size

# The first is the owner of the token, who is number 1 on every Plex server
USERS = {"kaptein": 1, "bestemor_lise": 31415926, "tor-erik": 27182818, "mathilde.s": 16180339}
USERS |= {
    name: 20000003 + 1234577 * number
    for number, name in enumerate(
        ("Åse Marie", "oyvind_h", "familien-nord", "sindre", "Nina & Per", "onkel.arne", "solveig99")
        + ("jonas k", "hytta", "emil", "ingrid.t")
    )
}
OWNER = "kaptein"
# The name shown in Seerr, and the account in Plex, which one of them doesn't have
PEOPLE = {
    "Kapteinen": OWNER,
    "Bestemor Lise": "bestemor_lise",
    "tor-erik": "tor-erik",
    "mathilde.s": "mathilde.s",
    "Onkel Arne": "onkel.arne",
    "Berit på hytta": None,
}

SOURCES = {  # Release name: (name in Radarr and Sonarr, source)
    "BluRay": ("Bluray", "bluray"),
    "WEB-DL": ("WEBDL", "webdl"),
    "WEBRip": ("WEBRip", "webrip"),
    "HDTV": ("HDTV", "tv"),
    "DVDRip": ("DVD", "dvd"),
}


@dataclass(frozen=True)
class Library:
    name: str
    kind: str
    path: str
    plex_path: str | None


NORDBITS, TVILLING = "announce.nordbits.invalid", "tracker.tvilling.invalid"
NAMELESS = "peers.nameless.invalid"
INDEXERS = {  # Tracker host: its name in Radarr, and in Sonarr. Nothing was ever grabbed from NAMELESS
    "tracker.example.invalid": ("Example", "Example"),
    NORDBITS: ("NordBits", "NordBits"),
    "gone.example.invalid": ("Example Archive", "Example Archive"),
    TVILLING: ("Tvilling", "Tvilling RSS"),
}


def passkey(host):
    """What a private tracker knows its user by, so it must never leave the backend."""
    return hashlib.md5(f"passkey for {host}".encode()).hexdigest()


def announce(host):
    """Trackers put the passkey in different places, and some have a port."""
    if host == NORDBITS:
        return f"http://{host}/announce?passkey={passkey(host)}"
    return f"http://{host}{':80' if host == TVILLING else ''}/{passkey(host)}/announce"


@dataclass
class T:
    """A torrent, and how it is doing."""

    ratio: float = 2.0
    days: float = 60  # Seeding time
    state: str = "seeding"  # Or stopped, downloading, error, and gone: known to the history only
    have: float = 1.0
    tracker: str | None = "tracker.example.invalid"
    source: str | None = None  # Another value gives the same files another hash, as trackers do
    labels: tuple = ()


@dataclass
class Release:
    """One entry in the downloads: a folder, or one loose file."""

    nas: "Nas"
    path: str
    loose: bool = False
    files: list = field(default_factory=list)  # (path inside the release, size, mtime)
    torrents: list = field(default_factory=list)
    linked: int = 0
    shared_with: list = field(default_factory=list)
    torrent_name: str | None = None  # When it isn't the name on the disk
    paths: list = field(default_factory=list)

    def add(self, inside, size=None, link=None, age=60):
        path = self.path if self.loose else f"{self.path}/{on_disk(inside)}"
        if link:
            self.nas.link(link, path)
        else:
            self.nas.file(path, size, age)
        self.files.append((inside, self.nas.sizes[path], self.nas.mtimes[path]))
        self.paths.append(path)
        return path

    def seed(self, t):
        torrent = self.nas.torrent(self.path, self.files, t, self.loose, self.torrent_name)
        self.torrents.append(torrent)
        return torrent

    @property
    def live(self):
        return [torrent for torrent in self.torrents if torrent["state"] != "gone"]

    def expected(self):
        return {
            "path": self.path,
            "size": sum(size for _, size, _ in self.files),
            "linked_size": self.linked,
            "torrents": sorted(torrent["hash"] for torrent in self.live),
            "shared_with": sorted(self.shared_with),
        }


class Nas:
    def __init__(self, out, now):
        self.out = out
        self.now = now
        self.sizes, self.mtimes = {}, {}
        self.titles, self.torrents = [], []
        self.plex_sections, self.plex_history = {}, []
        self.radarr, self.sonarr = new_arr("5.28.0.10274"), new_arr("4.0.15.2941")
        self.sonarr |= {"episode": [], "episodefile": []}
        self.seerr = []
        self.cross_seeded = set()  # Hashes of what neither Radarr nor Sonarr knows
        self.grabbed_from = {}  # Hash: the indexer's name
        self.numbers = {"movie": {}, "tv": {}}
        self.next_id = defaultdict(int)
        self.made_folders = set()

    def id(self, kind, start=1):
        self.next_id[kind] += 1
        return self.next_id[kind] + start - 1

    def number(self, kind, title, year):
        """What the IDs of a title are made from. TMDB numbers films and series each for themselves, so
        here every series has the same ID as some film."""
        known = self.numbers[kind]
        return known.setdefault((title, year), len(known) + 1)

    def random(self, *key):
        return random.Random("/".join(map(str, key)).encode("utf-8", "surrogateescape"))

    def ago(self, days):
        return int(self.now - days * DAY)

    def iso(self, days):
        return datetime.fromtimestamp(self.ago(days), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- Files ----

    def host(self, path):
        for root in (SHARE, ARCHIVE):
            if path.startswith(root + "/"):
                return os.path.join(self.out, os.path.basename(root), path[len(root) + 1 :])
        raise ValueError(f"{path} isn't in a folder that the containers mount")

    def folder(self, path):
        if path not in self.made_folders:
            os.makedirs(self.host(path), exist_ok=True)
            self.made_folders.add(path)

    def file(self, path, size, age=60):
        self.folder(os.path.dirname(path))
        host = self.host(path)
        with open(host, "xb") as file:
            file.truncate(size)
        mtime = self.ago(age)
        os.utime(host, (mtime, mtime))
        self.sizes[path], self.mtimes[path] = int(size), mtime
        return path

    def link(self, old, new):
        self.folder(os.path.dirname(new))
        os.link(self.host(old), self.host(new))
        self.sizes[new], self.mtimes[new] = self.sizes[old], self.mtimes[old]
        return new

    def symlink(self, target, path):
        self.folder(os.path.dirname(path))
        os.symlink(target, self.host(path))
        self.sizes[path] = self.sizes.get(target, 0)

    def audience(self, added, most, *key):
        """Plays by others than the owner, as (user, days ago)."""
        rng = self.random("audience", *key)
        users = [user for user in USERS if user != OWNER]
        return [(rng.choice(users), rng.uniform(0.5, added - 1)) for _ in range(rng.randint(1, most))]

    def size_near(self, gb, *key):
        """About this many GB, but never the same for two files, as equal sizes mean something to the app."""
        return int(gb * GB) + self.random("size", *key).randrange(1, 40 * MB)

    def release(self, folder, name, loose=False):
        return Release(self, f"{SHARE}/{folder}/{on_disk(name)}", loose, torrent_name=name)

    # ---- Transmission ----

    def torrent(self, path, files, t, loose, torrent_name=None):
        total = sum(size for _, size, _ in files)
        piece = 16 * MIB if total > 16 * GB else 4 * MIB if total > GB else MIB
        folder, name = os.path.split(path)
        name = torrent_name or name
        info = {"name": name, "piece length": piece, "pieces": zero_pieces(total, piece), "private": 1}
        if loose:
            info["length"] = total
        else:
            # Transmission itself adds .part to the name of a file that isn't complete
            info["files"] = [
                {"length": size, "path": inside.removesuffix(".part").split("/")} for inside, size, _ in files
            ]
        if t.source:
            info["source"] = t.source
        digest = hashlib.sha1(bencode(info)).hexdigest()
        uploaded = int(total * t.ratio)
        torrent = {
            "hash": digest,
            "name": name,
            "state": t.state,
            "size": total,
            "uploaded": uploaded,
            "ratio": uploaded / total,
            "goal_met": t.ratio >= 1.0 or t.days >= 14,
            "trackers": [t.tracker] if t.tracker else [],
        }
        if t.state == "gone":
            return torrent
        meta = {"created by": "cleanout seed", "info": info}
        if t.tracker:
            meta["announce"] = announce(t.tracker)
        meta["creation date"] = self.ago(t.days + 2)
        done = t.have >= 1
        blocks = -(-total // BLOCK)
        resume = {
            "activity-date": self.ago(min(t.days, self.random("active", digest).uniform(0, 20))),
            "added-date": self.ago(t.days + 1),
            "corrupt": 0,
            "destination": folder,
            "done-date": self.ago(t.days) if done else 0,
            "downloaded": int(total * t.have),
            "downloading-time-seconds": 5400,
            "labels": list(t.labels) or self.category(folder, digest),
            "max-peers": 50,
            "name": name,
            "paused": int(t.state == "stopped"),
            # With the files' own times here, Transmission trusts what it is told and checks nothing
            "progress": {
                "blocks": "all" if done else bitfield(int(blocks * t.have), blocks),
                "mtimes": [mtime for _, _, mtime in files],
                "pieces": "all" if done else bitfield(int(total * t.have) // piece, -(-total // piece)),
            },
            "seeding-time-seconds": int(t.days * DAY) if done else 0,
            "uploaded": uploaded,
        }
        for kind, content in (("torrents", meta), ("resume", resume)):
            suffix = "torrent" if kind == "torrents" else "resume"
            target = os.path.join(self.out, "transmission", kind, f"{digest}.{suffix}")
            with open(target, "xb") as file:
                file.write(bencode(content))
        self.torrents.append(torrent)
        return torrent

    def category(self, folder, digest):
        """Radarr and its relatives label what they add, but only some of what is there came from them."""
        name = os.path.basename(folder)
        return [name] if name.endswith("arr") and self.random("label", digest).random() < 0.6 else []

    def cross_seed(self, entry, ratio, folder=None, tracker=NORDBITS):
        """The same content for another tracker: from the same files, or from a folder with hard links
        to them. Returns the release that has the new torrent."""
        t = T(ratio=ratio, days=35, source=tracker, tracker=tracker, labels=("cross-seed",))
        if folder:
            other = self.release(folder, entry.torrent_name, entry.loose)
            for inside, *_ in entry.files:
                other.add(inside, link=entry.path if entry.loose else f"{entry.path}/{on_disk(inside)}")
            other.linked = entry.linked
            entry = other
        self.cross_seeded.add(entry.seed(t)["hash"])
        return entry

    # ---- Plex ----

    def plex_section(self, library):
        if library.name not in self.plex_sections:
            tv = library.kind == "tv"
            self.plex_sections[library.name] = {
                "key": str(len(self.plex_sections) + 1),
                "type": "show" if tv else "movie",
                "title": library.name,
                "path": library.plex_path,
                "local_path": library.path,
                "items": {"2": [], "4": []} if tv else {"1": []},
            }
        return self.plex_sections[library.name]

    def plex_item(self, library, kind, title, files, added, views, **extra):
        """A film or an episode. `views` is (user, days ago) for everyone who watched it."""
        section = self.plex_section(library)
        key = str(self.id("plex", 1001))
        # An episode has IDs of its own, which aren't those of the series
        extra.setdefault("Guid", guids(tmdb=2000000 + int(key), tvdb=3000000 + int(key)))
        media = []
        for path, size, resolution in files:
            number = self.id("media", 5001)
            part = {
                "id": number + 40000,
                "key": f"/library/parts/{number + 40000}/{self.ago(added)}/file{os.path.splitext(path)[1]}",
                "duration": 5400000,
                "file": library.plex_path + path[len(library.path) :],
                "size": size,
                "container": os.path.splitext(path)[1][1:],
            }
            height = int((resolution or "480p")[:-1])
            media.append(
                {
                    "id": number,
                    "duration": 5400000,
                    "bitrate": 8000,
                    "width": height * 16 // 9,
                    "height": height,
                    "videoCodec": "h264",
                    "videoResolution": {2160: "4k", 480: "sd"}.get(height, str(height)),
                    "container": part["container"],
                    "Part": [part],
                }
            )
        item = {
            "ratingKey": key,
            "key": f"/library/metadata/{key}",
            "guid": f"plex://{kind}/{hashlib.md5(key.encode()).hexdigest()[:24]}",
            "type": kind,
            "title": title,
            "summary": "",
            "thumb": f"/library/metadata/{key}/thumb/{self.ago(added)}",
            "duration": 5400000,
            "addedAt": self.ago(added),
            "updatedAt": self.ago(added),
            "Media": media,
            **extra,
        }
        own = [days for user, days in views if user == OWNER]
        if own:  # What others watched is only in the history
            item |= {"viewCount": len(own), "lastViewedAt": self.ago(min(own))}
        section["items"]["1" if kind == "movie" else "4"].append(item)
        for user, days in views:
            number = self.id("history", 90001)
            row = {
                "historyKey": f"/status/sessions/history/{number}",
                "key": item["key"],
                "ratingKey": key,
                "librarySectionID": section["key"],
                "title": title,
                "type": kind,
                "thumb": item["thumb"],
                "viewedAt": self.ago(days),
                "accountID": USERS[user],
                "deviceID": 7,
            }
            for name in (
                "grandparentTitle",
                "grandparentKey",
                "parentTitle",
                "parentKey",
                "index",
                "parentIndex",
            ):
                if name in extra:
                    row[name] = extra[name]
            self.plex_history.append(row)
        return item

    # ---- Radarr and Sonarr ----

    def history(
        self, app, event, owner, source_title, days, quality, data, download_id=None, episode_id=None
    ):
        row = {
            "id": self.id(f"{app}-history"),
            "sourceTitle": source_title,
            "languages": [{"id": 1, "name": "English"}],
            "quality": quality,
            "customFormats": [],
            "customFormatScore": 0,
            "qualityCutoffNotMet": False,
            "date": self.iso(days),
            "eventType": event,
            "data": {key: str(value) for key, value in data.items()},
        }
        row["movieId" if app == "radarr" else "seriesId"] = owner
        if download_id:
            row["downloadId"] = download_id.upper()
        if episode_id:
            row["episodeId"] = episode_id
        getattr(self, app)["history"].append(row)

    def downloaded(self, app, owner, release, torrent, quality, days, files=(), episode_id=None):
        """What Radarr or Sonarr writes down for a download. `files` is (name in the downloads, name in
        the library) for what it imported; without any, it was only grabbed."""
        if torrent["hash"] in self.cross_seeded:
            return
        title = os.path.splitext(torrent["name"])[0] if release.loose else torrent["name"]
        host = torrent.get("trackers", ["tracker.example.invalid"])[0]
        indexer = self.grabbed_from[torrent["hash"]] = INDEXERS[host][app == "sonarr"]
        if self.random("prowlarr", torrent["hash"]).random() < 0.5:  # Some were there before Prowlarr
            indexer += " (Prowlarr)"
        client = {
            "downloadClient": "Transmission",
            "downloadClientName": "Transmission",
            "releaseGroup": "GRP",
        }
        grabbed = {
            "indexer": indexer,
            "protocol": 2,
            "size": torrent["size"],
            "torrentInfoHash": torrent["hash"].upper(),
        }
        digest = torrent["hash"]
        self.history(app, "grabbed", owner, title, days + 0.1, quality, client | grabbed, digest, episode_id)
        for dropped, imported in files:
            data = {
                "fileId": self.id(f"{app}-file"),
                "droppedPath": arr_path(app, dropped),
                "importedPath": arr_path(app, imported),
                "size": self.sizes.get(dropped, torrent["size"]),
            }
            self.history(
                app, "downloadFolderImported", owner, title, days, quality, client | data, digest, episode_id
            )

    def radarr_movie(self, title, year, path, monitored, quality=None, main=None, added=100):
        number, tmdb = self.id("movie"), tmdb_id(self.number("movie", title, year))
        movie = {
            "id": number,
            "title": title,
            "originalTitle": title,
            "sortTitle": title.lower(),
            "status": "released",
            "year": year,
            "tmdbId": tmdb,
            "titleSlug": str(tmdb),
            "path": arr_path("radarr", path),
            "rootFolderPath": arr_path("radarr", os.path.dirname(path)),
            "folderName": arr_path("radarr", path),
            "qualityProfileId": 4,
            "monitored": monitored,
            "minimumAvailability": "released",
            "isAvailable": True,
            "hasFile": main is not None,
            "movieFileId": 0,
            "sizeOnDisk": 0,
            "runtime": 90,
            "tags": [],
            "added": self.iso(added),
        }
        if main:
            size = self.sizes[main]
            movie |= {"sizeOnDisk": size, "movieFileId": number + 3000}
            movie["movieFile"] = {
                "id": number + 3000,
                "movieId": number,
                "relativePath": os.path.basename(main),
                "path": arr_path("radarr", main),
                "size": size,
                "dateAdded": self.iso(added),
                "languages": [{"id": 1, "name": "English"}],
                "quality": quality,
                "qualityCutoffNotMet": False,
            }
        self.radarr["items"].append(movie)
        return number

    # ---- Seerr ----

    def request(self, kind, tmdb, tvdb, who, days, seasons=(), status=2):
        """`status` is 1 when it waits for an answer, 2 approved, 3 declined and 5 completed."""
        at = self.iso(days).replace("Z", ".000Z")
        number, user, account = self.id("request"), list(PEOPLE).index(who) + 1, PEOPLE[who]
        person = {
            "id": user,
            "email": f"person{user}@example.org",
            "plexUsername": account,
            "username": who if who != account else None,
            "userType": 1 if account else 2,
            # The owner's number at plex.tv. On the server itself the owner is 1
            "plexId": 55501234 if account == OWNER else USERS.get(account),
            "permissions": 2 if account == OWNER else 32,
            "avatar": "/avatarproxy/none",
            "displayName": who,
        }
        media = {"id": number + 500, "mediaType": kind, "tmdbId": tmdb, "tvdbId": tvdb}
        self.seerr.append(
            {
                "id": number,
                "status": status,
                "type": kind,
                "is4k": False,
                "createdAt": at,
                "updatedAt": at,
                "media": media | {"status": 5, "status4k": 1},
                "requestedBy": person,
                "modifiedBy": None,
                "seasons": [
                    {"id": self.id("season request"), "seasonNumber": n, "status": status} for n in seasons
                ],
                "seasonCount": len(seasons),
            }
        )

    def ask(self, asked, who, days, seasons=None, status=2, tvdb=True):
        """Somebody asks for a title that is on the disk."""
        kind, tmdb = asked["kind"], asked["tmdb"]
        self.request(kind, tmdb, asked["tvdb"] if tvdb else None, who, days, seasons or (), status)
        if status == 3:
            return
        for title in self.titles:  # The same film can be in two libraries
            if title["kind"] == kind and title["tmdb"] == tmdb:
                viewed = PEOPLE[who] in title["viewers"] if PEOPLE[who] else None
                title["requests"].append(
                    {"by": who, "at": self.ago(days), "seasons": seasons, "viewed": viewed}
                )

    # ---- What the app should find ----

    def expect(
        self,
        case,
        kind,
        name,
        year,
        library,
        paths,
        location,
        files,
        *,
        resolution=None,
        releases=(),
        watch=None,
        **more,
    ):
        """`files` has (size, class) for each file once. The class is library_only, linked,
        downloads_only or copy, which is a file in the downloads with a twin in the library.

        A scenario can change `files`, `releases` and the rest until finish_titles() adds them up."""
        title = {
            "case": case,
            "kind": kind,
            "name": name,
            "year": year,
            "library": library.name if library else None,
            "paths": paths,
            "location": location,
            "season_count": None,
            "resolution": resolution,
            "watch": watch
            or {"state": "not_in_plex", "plays": 0, "last_viewed_at": None, "last_viewed_by": None},
            "arr": None,
            "related": None,
            "has_symlinks": False,
            "folders": [],
            "cleanable": True,
            "requests": [],
            "tmdb": None,
            "tvdb": None,
            "viewers": (),
            "files": list(files),
            "releases": list(releases),
            **more,
        }
        self.titles.append(title)
        return title

    def finish_indexers(self):
        """The name in the history, or else the only one that others with the same host have, or else the host."""
        names = defaultdict(set)
        for torrent in self.torrents:
            if torrent["hash"] in self.grabbed_from:
                names[torrent["trackers"][0]].add(self.grabbed_from[torrent["hash"]])
        for torrent in self.torrents:
            host = next(iter(torrent["trackers"]), None)
            known = names.get(host, ())
            torrent["indexer"] = self.grabbed_from.get(
                torrent["hash"], next(iter(known)) if len(known) == 1 else host
            )

    def finish_titles(self):
        self.finish_indexers()
        for title in self.titles:
            files, releases = title.pop("files"), title.pop("releases")
            seeded = title.pop("seeded", [])  # Torrents that use the library's own files
            sizes = dict.fromkeys(("library_only", "linked", "downloads_only", "duplicate"), 0)
            for size, group in files:
                sizes["downloads_only" if group == "copy" else group] += size
                if group == "copy":
                    sizes["duplicate"] += size
            torrents = {torrent["hash"]: torrent for release in releases for torrent in release.live}
            torrents |= {torrent["hash"]: torrent for torrent in seeded}
            del title["viewers"]
            title["requests"].sort(key=lambda request: -request["at"])
            self.finish_episodes(title, releases)
            total = sum(torrent["size"] for torrent in torrents.values())
            title |= {
                "size": sizes["library_only"] + sizes["linked"] + sizes["downloads_only"],
                "sizes": sizes,
                "file_count": len(files),
                "torrents": sorted(torrents.values(), key=lambda torrent: torrent["hash"]),
                "ratio": sum(t["uploaded"] for t in torrents.values()) / total if torrents else None,
                "ratio_min": min((t["ratio"] for t in torrents.values()), default=None),
                "downloads": [release.expected() for release in releases],
            }
        return self.titles

    def finish_episodes(self, title, releases):
        """An episode has the torrents that have its very file, by any of its names."""
        torrents = defaultdict(set)
        for release in releases:
            for path in release.paths:
                torrents[self.inode(path)] |= {torrent["hash"] for torrent in release.live}
        for digest, paths in title.pop("seeded_paths", {}).items():
            for path in paths:
                torrents[self.inode(path)].add(digest)
        for episode in title.get("episodes", ()):
            episode["torrents"] = sorted(torrents[self.inode(episode["path"])])

    def inode(self, path):
        return os.stat(self.host(path)).st_ino


MIB = 1024 * 1024


def new_arr(version):
    return {"version": version, "items": [], "history": [], "root_folders": []}


def tmdb_id(number):
    return 700000 + number


def tvdb_id(number):
    return 400000 + number


def guids(**ids):
    return [{"id": f"{site}://{value}"} for site, value in ids.items()]


def arr_path(app, path):
    """Sonarr has the share in another place than we do, so that the path map is tested."""
    return path.replace(SHARE + "/", "/data/", 1) if app == "sonarr" else path


def bencode(value):
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode("utf-8", "surrogateescape")
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(map(bencode, value)) + b"e"
    return b"d" + b"".join(bencode(key) + bencode(value[key]) for key in sorted(value)) + b"e"


def bitfield(have, total):
    bits = bytearray(-(-total // 8))
    for number in range(have):
        bits[number >> 3] |= 0x80 >> (number & 7)
    return bytes(bits)


ZEROS = bytes(MIB)
ZERO_HASHES = [hashlib.sha1()]  # The state after 0, 1, 2 ... MiB of zeros


def zero_hash(length):
    """SHA-1 of this many zeros. Hashing every last piece from the start would take most of the time."""
    whole, rest = divmod(length, MIB)
    while len(ZERO_HASHES) <= whole:
        state = ZERO_HASHES[-1].copy()
        state.update(ZEROS)
        ZERO_HASHES.append(state)
    state = ZERO_HASHES[whole].copy()
    state.update(ZEROS[:rest])
    return state.digest()


def zero_pieces(total, piece):
    whole, rest = divmod(total, piece)
    return zero_hash(piece) * whole + (zero_hash(rest) if rest else b"")


def quality(source, resolution):
    """Radarr and Sonarr's quality model, such as Bluray-1080p."""
    name, kind = SOURCES[source]
    if source != "DVDRip":
        name = f"{name}-{resolution}"
    height = int(resolution[:-1])
    return {
        "quality": {
            "id": 1 + sorted(SOURCES).index(source) * 4 + height // 720,
            "name": name,
            "source": kind,
            "resolution": height,
            "modifier": "none",
        },
        "revision": {"version": 1, "real": 0, "isRepack": False},
    }


def on_disk(name):
    """Transmission replaces these in file names, but its API still gives the torrent's name with them."""
    return re.sub(r'[<>:"|?*\\]', "_", name)


def dots(text):
    """A name the way releases write it."""
    return re.sub(r"[^\w-]+", ".", re.sub(r"['\"!?]", "", text)).strip(".")


def release_name(title, year, resolution, source, group="GRP"):
    parts = [
        dots(title),
        str(year) if year else None,
        resolution if source != "DVDRip" else None,
        source,
        f"x264-{group}",
    ]
    return ".".join(part for part in parts if part)


def watched(views, nas):
    """Expected watch of one film, from (user, days ago)."""
    if not views:
        return {"state": "never", "plays": 0, "last_viewed_at": None, "last_viewed_by": None}
    user, days = min(views, key=lambda view: view[1])
    return {"state": "watched", "plays": len(views), "last_viewed_at": nas.ago(days), "last_viewed_by": user}


# ---- Films ----


def film(
    nas, library, title, year, gb, how="linked", *, case=None, resolution="1080p", source="BluRay", dl="DL/radarr",
    loose=False, torrents=(T(),), views=(), plex=True, added=100, arr=True, monitored=True, folder=None,
    release=None, extras=(), downloads_extras=(("release.nfo", 4 * KB),), group="GRP", same_as=None, second=None, known_as=None,
):  # fmt: skip
    """An ordinary film. `how` is library, linked, copied or symlinked. With `same_as` its file is
    another name for that one. `second` is the resolution and GB of another version beside it.
    `known_as` is its title in Radarr, when the folder has another."""
    folder = folder or f"{title} ({year})"
    model = quality(source, resolution)
    base = library.path if loose else f"{library.path}/{folder}"
    name = f"{folder} {model['quality']['name']}.mkv"
    main = f"{base}/{name}"
    size = nas.size_near(gb, library.name, folder, name)
    rng = nas.random("extras", library.name, folder)
    files = [(size, "library_only" if how in ("library", "copied") else "linked")]
    releases = []

    if same_as:
        nas.link(same_as, main)
        size = nas.sizes[same_as]
        files = [(size, files[0][1])]
    elif how != "symlinked":
        nas.file(main, size, added)
    versions = [(main, size, resolution)]
    if second:
        other = f"{base}/{folder} {quality(source, second[0])['quality']['name']}.mkv"
        nas.file(other, nas.size_near(second[1], other), added)
        versions.append((other, nas.sizes[other], second[0]))
        files.append((nas.sizes[other], "library_only"))
    if not loose:
        for extra, extra_size in (
            ("poster.jpg", rng.randrange(150, 400) * KB),
            ("movie.nfo", rng.randrange(2000, 9000)),
            *extras,
        ):
            nas.file(f"{base}/{extra}", extra_size, added)
            files.append((extra_size, "library_only"))

    if how != "library":
        name = release or release_name(title, year, resolution, source, group)
        entry = nas.release(dl, f"{name}.mkv" if loose else name, loose)
        inside = f"{name}.mkv" if loose else f"{name.lower()}.mkv"
        if how == "linked":
            dropped = entry.add(inside, link=main)
        else:
            dropped = entry.add(inside, size, age=added)
            if how == "symlinked":
                nas.symlink(dropped, main)
            else:
                files.append((size, "copy"))
        if how != "copied":
            entry.linked = size
        if not loose:
            for extra, extra_size in downloads_extras:
                entry.add(extra, extra_size, age=added)
                files.append((extra_size, "downloads_only"))
        for t in torrents:
            entry.seed(t)
        releases.append(entry)

    tmdb = tmdb_id(nas.number("movie", known_as or title, year))
    if plex:
        nas.plex_item(
            library, "movie", known_as or title, versions, added, views, year=year, Guid=guids(tmdb=tmdb)
        )
    known = None
    if arr:
        number = nas.radarr_movie(
            known_as or title, year, main if loose else base, monitored, model, main, added
        )
        known = {"app": "radarr", "monitored": monitored, "quality": model["quality"]["name"], "ended": None}
        for entry in releases:
            for torrent in entry.torrents:
                nas.downloaded("radarr", number, entry, torrent, model, added, [(dropped, main)])
        if how == "library":
            # It was downloaded once too, but the torrent and its files are long gone
            name = release_name(title, year, resolution, source, group)
            entry = nas.release(dl, name)
            torrent = {
                "name": name,
                "hash": hashlib.sha1(name.encode("utf-8", "replace")).hexdigest(),
                "size": size,
            }
            nas.downloaded(
                "radarr", number, entry, torrent, model, added, [(f"{entry.path}/{name}.mkv", main)]
            )
    return nas.expect(
        case, "movie", (known_as if arr else None) or title, year, library, [main if loose else base],
        "linked" if how == "symlinked" else how, files, resolution=resolution if source != "DVDRip" else None, releases=releases,
        watch=watched(views, nas) if plex else None, arr=known, has_symlinks=how == "symlinked",
        added_at=nas.ago(added), main=main, main_size=size, arr_id=number if arr else None,
        tmdb=tmdb if arr or plex else None, viewers={user for user, _ in views if plex},
    )  # fmt: skip


def lone_download(
    nas, title, year, gb, *, case=None, resolution="1080p", source="BluRay", dl="DL/radarr", release=None,
    torrent=T(), loose=False, related=None, arr_id=None, days=200, size=None, part="",
):  # fmt: skip
    """A film that is only in the downloads. With `arr_id` the history says what it was for."""
    name = release or release_name(title, year, resolution, source)
    entry = nas.release(dl, f"{name}.mkv" if loose else name, loose)
    size = size or nas.size_near(gb, dl, name)
    main = entry.add(f"{name.lower()}.mkv{part}", size, age=days)
    files = [(size, "downloads_only")]
    if not loose and not part:
        entry.add("release.nfo", 4 * KB, age=days)
        files.append((4 * KB, "downloads_only"))
    if torrent:
        made = entry.seed(torrent)
        if arr_id:
            imported = [] if part else [(main, f"{related}/{os.path.basename(main)}")]
            nas.downloaded("radarr", arr_id, entry, made, quality(source, resolution), days, imported)
    return nas.expect(
        case, "movie", title, year, None, [entry.path], "downloads", files,
        resolution=resolution if not release or resolution in release else None, releases=[entry], related=related,
        added_at=nas.ago(days),
    )  # fmt: skip


# ---- Series ----


@dataclass
class Episodes:
    """One file, with one or more episodes."""

    season: int
    code: str  # E01, E01E02 or E03-E04
    size: int
    path: str | None = None  # Its first name, which the others are linked to
    group: str = "library_only"

    @property
    def numbers(self):
        found = [int(number) for number in re.findall(r"\d+", self.code)]
        return list(range(found[0], found[-1] + 1))


WORDS = "Arrival,Cold Water,The Letter,Low Tide,Northbound,Paper Walls,The Guest,Small Hours,Driftwood,Ashore".split(
    ","
)


class Series:
    """Say which seasons there are with season(), how they were downloaded with pack(), single() and
    complete(), and end with finish(). Without a library it is only in the downloads."""

    def __init__(
        self,
        nas,
        library,
        title,
        year,
        *,
        folder=None,
        resolution="1080p",
        source="WEB-DL",
        added=300,
        arr=True,
        monitored=True,
        ended=True,
        case=None,
    ):
        self.nas, self.library, self.title, self.year, self.case = nas, library, title, year, case
        self.resolution, self.source, self.added = resolution, source, added
        self.arr, self.monitored, self.ended = arr, monitored, ended
        self.folder = folder or (f"{title} ({year})" if year else title)
        self.path = f"{library.path}/{self.folder}" if library else None
        self.files, self.extra = [], []
        self.extra_files = []  # (episodes, class) for other versions of what is in self.files
        self.seeded_paths = {}
        number = nas.number("tv", title, year)
        self.tmdb, self.tvdb = tmdb_id(number), tvdb_id(number)
        self.releases, self.torrents = [], defaultdict(dict)
        self.folders, self.seeded, self.season_extra = {}, [], defaultdict(int)
        self.episode_ids, self.grabs = {}, []
        self.quality = quality(source, resolution)
        if library:
            rng = nas.random("extras", library.name, self.folder)
            for name, size in (
                ("poster.jpg", rng.randrange(150, 400) * KB),
                ("tvshow.nfo", rng.randrange(2000, 9000)),
            ):
                nas.file(f"{self.path}/{name}", size, added)
                self.extra.append((size, "library_only"))

    def season(self, number, episodes, gb, folder=None):
        """`episodes` is how many, or a list such as ["E01E02", "E03"]. `folder` is the season's folder
        when it isn't the usual one, or "release" when it is a download that somebody moved there."""
        codes = [f"E{n:02}" for n in range(1, episodes + 1)] if isinstance(episodes, int) else episodes
        moved = folder == "release"
        usual = "Specials" if number == 0 else f"Season {number:02}"
        self.folders[number] = self.name(f"S{number:02}") if moved else folder or usual
        for code in codes:
            file = Episodes(number, code, 0)
            share = len(file.numbers) * self.nas.random("share", self.title, number, code).uniform(0.85, 1.15)
            file.size = self.nas.size_near(gb * share, self.title, number, code)
            if self.library:
                words = " + ".join(self.episode_title(number, n) for n in file.numbers)
                name = f"{self.title} - S{number:02}{code} - {words} {self.quality['quality']['name']}.mkv"
                if moved:
                    name = f"{self.name(f'S{number:02}{code}')}.mkv"
                file.path = self.nas.file(
                    f"{self.path}/{self.folders[number]}/{name}",
                    file.size,
                    self.age(number, file.numbers[0]),
                )
            self.files.append(file)
        return self

    def age(self, season, episode):
        return max(self.added - season * 20 - episode * 0.5, 1)

    def episode_title(self, season, number):
        return WORDS[(season * 3 + number) % len(WORDS)]

    def chosen(self, season, codes=None):
        return [f for f in self.files if f.season == season and (codes is None or f.code in codes)]

    def name(self, rest, group="GRP"):
        resolution = "" if self.source == "DVDRip" else f".{self.resolution}"
        return f"{dots(self.title)}.{rest}{resolution}.{self.source}.x264-{group}"

    def place(self, entry, file, inside, copy=False):
        if file.path and not copy:
            path = entry.add(inside, link=file.path)
            file.group = "linked" if self.library else "downloads_only"
            if self.library:
                entry.linked += file.size
        else:
            path = entry.add(inside, file.size, age=self.age(file.season, file.numbers[0]))
            if copy:
                self.extra_files.append((replace(file, path=path), "copy"))
            else:
                file.path, file.group = path, "downloads_only"
        self.grabs.append((entry, file, path))

    def seed_from_library(self, number, t, subtitles="Subs/2_English.srt"):
        """A torrent of the season's own folder in the library, with nothing in the downloads. Only the
        folder's name says which season the subtitles belong to."""
        nas, folder = self.nas, f"{self.path}/{self.folders[number]}"
        path = nas.file(f"{folder}/{subtitles}", 61 * KB, self.added)
        self.extra.append((nas.sizes[path], "library_only"))
        self.season_extra[number] += nas.sizes[path]
        paths = [file.path for file in self.chosen(number)] + [path]
        files = [(path[len(folder) + 1 :], nas.sizes[path], nas.mtimes[path]) for path in paths]
        torrent = nas.torrent(folder, files, t, False)
        self.seeded.append(torrent)
        self.seeded_paths[torrent["hash"]] = paths
        self.torrents[number][torrent["hash"]] = torrent

    def cross_seed(self, entry, seasons, ratio, folder=None):
        other = self.nas.cross_seed(entry, ratio, folder)
        if other is not entry:
            self.releases.append(other)
        for season in seasons:
            self.torrents[season][other.torrents[-1]["hash"]] = other.torrents[-1]

    def finish_release(self, entry, torrents, seasons):
        for t in torrents:
            torrent = entry.seed(t)
            if torrent["state"] != "gone":
                for season in seasons:
                    self.torrents[season][torrent["hash"]] = torrent
        self.releases.append(entry)
        return entry

    def pack(
        self,
        *seasons,
        dl="DL/sonarr",
        torrents=(T(),),
        other=(),
        copy=False,
        name=None,
        subfolders=False,
        codes=None,
        group="GRP",
    ):
        """One folder with one or more whole seasons. The episodes in `other` are of another release
        than the ones in the library, so they aren't the same files."""
        label = f"S{seasons[0]:02}" if len(seasons) == 1 else f"S{seasons[0]:02}-S{seasons[-1]:02}.COMPLETE"
        entry = self.nas.release(dl, name or self.name(label, group))
        for season in seasons:
            for file in self.chosen(season, codes):
                inside = f"{self.name(f'S{season:02}{file.code}', group)}.mkv"
                if subfolders:
                    inside = f"Season {season}/{inside}"
                if file.code in other:
                    size = self.nas.size_near(file.size / GB * 1.4, "other", self.title, season, file.code)
                    path = entry.add(inside, size, age=self.age(season, file.numbers[0]))
                    self.extra_files.append((Episodes(season, file.code, size, path), "downloads_only"))
                else:
                    self.place(entry, file, inside, copy)
        return self.finish_release(entry, torrents, seasons)

    def single(self, season, codes, *, dl="DL/sonarr", loose=False, torrent=T(), lower=False):
        """One download for each file, as a folder or a loose file."""
        for file in self.chosen(season, codes):
            name = self.name(f"S{season:02}{file.code}")
            name = name.lower() if lower else name
            entry = self.nas.release(dl, f"{name}.mkv" if loose else name, loose)
            self.place(entry, file, f"{name}.mkv")
            self.finish_release(entry, [torrent] if torrent else [], [season])

    def finish(
        self,
        location,
        *,
        views=(),
        plex=True,
        kind="tv",
        related=None,
        season_locations=None,
        resolution="same",
        paths=None,
    ):
        """`views` is (user, season, episodes, days since the last of them)."""
        nas = self.nas
        plays = []  # user, season, episode, days ago
        for user, season, episodes, days in views:
            episodes = list(episodes)
            plays += [(user, season, n, days + (len(episodes) - 1 - i) * 0.5) for i, n in enumerate(episodes)]
        every = sorted({(file.season, n) for file in self.files for n in file.numbers})
        if self.library and plex:
            self.add_to_plex(every, plays)
        known = self.add_to_sonarr(every) if self.arr and self.library else None

        def watch(pairs):
            own = [play for play in plays if (play[1], play[2]) in pairs]
            seen = {(season, n) for _, season, n, _ in own}
            last = min(own, key=lambda play: play[3], default=None)
            return {
                "state": "never" if not seen else "watched" if len(seen) == len(pairs) else "partial",
                "plays": len(own),
                "last_viewed_at": nas.ago(last[3]) if last else None,
                "last_viewed_by": last[0] if last else None,
                "episodes_watched": len(seen),
                "episodes_total": len(pairs),
            }

        in_plex = self.library and plex
        seasons = []
        for number in sorted({file.season for file in self.files}):
            own = [file for file in self.files if file.season == number]
            extra = [(file, group) for file, group in self.extra_files if file.season == number]
            pairs = [pair for pair in every if pair[0] == number]
            torrents = self.torrents[number].values()
            groups = {file.group for file in own}
            guess = (
                "partial"
                if len(groups) > 1
                else {"library_only": "library", "linked": "linked", "downloads_only": "downloads"}[
                    groups.pop()
                ]
            )
            seasons.append(
                {
                    "number": number,
                    "folder": f"{self.path}/{self.folders[number]}" if self.library else None,
                    "size": sum(file.size for file in own)
                    + sum(file.size for file, _ in extra)
                    + self.season_extra[number],
                    "location": (season_locations or {}).get(number, guess),
                    "episode_count": len(pairs),
                    "watch": watch(pairs) if in_plex else {"state": "not_in_plex"},
                    "ratio_min": min((torrent["ratio"] for torrent in torrents), default=None),
                    "torrent_count": len(torrents),
                }
            )
        resolution = self.resolution if resolution == "same" else resolution
        copied = {(file.season, file.code) for file, group in self.extra_files if group == "copy"}
        episodes = []
        for file, other in [(f, False) for f in self.files] + [(f, True) for f, _ in self.extra_files]:
            episode = {
                "path": file.path,
                "season": file.season,
                "episodes": file.numbers,
                "file_name": os.path.basename(file.path),
                "size": file.size,
                "resolution": resolution,
            }
            # The contract doesn't say what either half of a copy is, or what Plex's view is of a version
            # that it doesn't have
            if (file.season, file.code) not in copied:
                group = "downloads_only" if other else file.group
                names = {"library_only": "library", "downloads_only": "downloads"}
                episode["location"] = names.get(group, group)
            if not other and not in_plex:
                episode |= {"title": None, "watch": {"state": "not_in_plex"}}
            elif not other:
                seen = watch({(file.season, n) for n in file.numbers})
                episode["watch"] = seen | {"episodes_watched": None, "episodes_total": None}
                if len(file.numbers) == 1:
                    episode["title"] = self.episode_title(file.season, file.numbers[0])
                else:  # One play of the file, or one for each episode? It doesn't say
                    del episode["watch"]["plays"]
            episodes.append(episode)
        files = [(file.size, file.group) for file in self.files]
        files += [(file.size, group) for file, group in self.extra_files] + self.extra
        # Sonarr knows the year also when the folder doesn't say it
        year = self.year if known or f"({self.year})" in (self.folder or "") else None
        return nas.expect(
            self.case, kind, self.title, year, self.library, paths or ([self.path] if self.path else [r.path for r in self.releases]),
            location, files, resolution=resolution, releases=self.releases,
            watch=watch(every) if in_plex else None, season_count=len(seasons), seasons=seasons, arr=known, related=related,
            arr_id=self.arr_id if known else None, seeded=self.seeded, seeded_paths=self.seeded_paths, episodes=episodes,
            tmdb=self.tmdb if known or in_plex else None, tvdb=self.tvdb if known or in_plex else None,
            viewers={play[0] for play in plays if in_plex},
            # Without Plex it is the date of the newest file
            added_at=nas.ago(self.added if in_plex else min(self.age(f.season, f.numbers[0]) for f in self.files)),
        )  # fmt: skip

    def add_to_plex(self, every, plays):
        nas = self.nas
        section = nas.plex_section(self.library)
        key = str(nas.id("plex", 1001))
        show = {
            "ratingKey": key,
            "key": f"/library/metadata/{key}/children",
            "guid": f"plex://show/{hashlib.md5(key.encode()).hexdigest()[:24]}",
            "type": "show",
            "title": self.title,
            "summary": "",
            "index": 1,
            "duration": 2700000,
            "addedAt": nas.ago(self.added),
            "updatedAt": nas.ago(2),
            "Guid": guids(imdb=f"tt{self.tvdb}", tmdb=self.tmdb, tvdb=self.tvdb),
        }
        if self.year:
            show["year"] = self.year
        own = [play[3] for play in plays if play[0] == OWNER]
        if own:
            show |= {"viewCount": len(own), "lastViewedAt": nas.ago(min(own))}
        section["items"]["2"].append(show)
        season_keys = {season: str(nas.id("plex", 1001)) for season, _ in every}
        for season, number in every:
            file = next(f for f in self.files if f.season == season and number in f.numbers)
            views = [(user, days) for user, s, n, days in plays if (s, n) == (season, number)]
            nas.plex_item(
                self.library, "episode", self.episode_title(season, number), [(file.path, file.size, self.resolution)],
                self.age(season, number), views, parentRatingKey=season_keys[season], grandparentRatingKey=key,
                parentKey=f"/library/metadata/{season_keys[season]}", grandparentKey=f"/library/metadata/{key}",
                grandparentTitle=self.title, parentTitle="Specials" if season == 0 else f"Season {season}",
                index=number, parentIndex=season,
            )  # fmt: skip

    def add_to_sonarr(self, every):
        nas = self.nas
        number = self.arr_id = nas.id("series")
        seasons = []
        for season in sorted({season for season, _ in every}):
            files = [file for file in self.files if file.season == season]
            count = sum(len(file.numbers) for file in files)
            statistics = {"episodeFileCount": count, "episodeCount": count, "totalEpisodeCount": count}
            statistics |= {
                "sizeOnDisk": sum(file.size for file in files),
                "releaseGroups": ["GRP"],
                "percentOfEpisodes": 100.0,
            }
            seasons.append({"seasonNumber": season, "monitored": self.monitored, "statistics": statistics})
        total = sum(season["statistics"]["episodeCount"] for season in seasons)
        path = arr_path("sonarr", self.path)
        nas.sonarr["items"].append(
            {
                "id": number,
                "title": self.title,
                "sortTitle": self.title.lower(),
                "status": "ended" if self.ended else "continuing",
                "ended": self.ended,
                "seasons": seasons,
                "year": self.year or 2010,
                "path": path,
                "rootFolderPath": os.path.dirname(path) + "/",
                "qualityProfileId": 4,
                "seasonFolder": True,
                "monitored": self.monitored,
                "monitorNewItems": "all",
                "runtime": 45,
                "tvdbId": self.tvdb,
                "tmdbId": self.tmdb,
                "seriesType": "standard",
                "titleSlug": dots(self.title).lower().replace(".", "-"),
                "tags": [],
                "added": nas.iso(self.added),
                "statistics": {
                    "seasonCount": sum(1 for season in seasons if season["seasonNumber"]),
                    "episodeFileCount": total,
                    "episodeCount": total,
                    "totalEpisodeCount": total,
                    "sizeOnDisk": sum(file.size for file in self.files),
                    "releaseGroups": ["GRP"],
                    "percentOfEpisodes": 100.0,
                },
            }
        )
        for file in self.files:
            file_id = nas.id("episodefile")
            nas.sonarr["episodefile"].append(
                {
                    "id": file_id,
                    "seriesId": number,
                    "seasonNumber": file.season,
                    "relativePath": os.path.relpath(file.path, self.path),
                    "path": arr_path("sonarr", file.path),
                    "size": file.size,
                    "dateAdded": nas.iso(self.age(file.season, file.numbers[0])),
                    "quality": self.quality,
                    "qualityCutoffNotMet": False,
                }
            )
            for episode in file.numbers:
                self.episode_ids[file.season, episode] = nas.id("episode")
                nas.sonarr["episode"].append(
                    {
                        "id": self.episode_ids[file.season, episode],
                        "seriesId": number,
                        "episodeFileId": file_id,
                        "seasonNumber": file.season,
                        "episodeNumber": episode,
                        "title": self.episode_title(file.season, episode),
                        "hasFile": True,
                        "monitored": self.monitored,
                    }
                )
        for entry, file, dropped in self.grabs:
            for torrent in entry.torrents:
                for episode in file.numbers:
                    nas.downloaded(
                        "sonarr", number, entry, torrent, self.quality, self.age(file.season, episode),
                        [(dropped, file.path)], self.episode_ids[file.season, episode],
                    )  # fmt: skip
        known = {"app": "sonarr", "monitored": self.monitored, "ended": self.ended}
        # Without a history only a request for each series could tell, which the app may well skip
        if self.grabs:
            known["quality"] = self.quality["quality"]["name"]
        return known


def write_json(path, value):
    with open(path, "w", encoding="utf-8") as file:
        # Names that aren't valid UTF-8 are replaced, as in the app's own answers
        text = json.dumps(value, ensure_ascii=False, indent=1)
        file.write(text.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))
