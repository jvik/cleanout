"""Random worlds, random choices, and a simple oracle that says what may never happen.

The oracle only uses `os`, and what it wrote down itself when it made the files. It shares no code with the app.

A failure names its seed. To run that world again, and see the plan:

    CLEANOUT_FUZZ_SEED=123 pytest tests/test_fuzz.py -k hard_links

CLEANOUT_FUZZ_WORLDS says how many worlds each group gets.
"""

import errno
import os
import shutil
import stat
import threading
import time
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from random import Random
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from cleanout import executor, scanner
from cleanout.state import Problem

from .conftest import MB, Nas

# What a world can have in addition to hard links, copies, packs, cross-seeds and torrents in the library.
# Each group is run by itself, so that a bug in one doesn't hide what the others find
GROUPS: dict[str, frozenset[str]] = {
    "hard_links": frozenset(),
    "symlinks": frozenset({"symlinks"}),
    "folder_symlinks": frozenset({"symlinks", "folder symlinks"}),
    "torrents_without_a_folder": frozenset({"rootless"}),
    "odd_torrent_folders": frozenset({"odd folders"}),
    "changes_before_the_plan": frozenset({"before"}),
    "changes_after_the_plan": frozenset({"after"}),
    "changes_during_the_job": frozenset({"during", "symlinks", "folder symlinks"}),
    "title_symlinks": frozenset({"symlinks", "title symlinks"}),
    "symlinks_to_a_torrents_own_folder": frozenset({"rootless", "title symlinks"}),
    "renamed_in_torrents": frozenset({"renames"}),
    "copies_that_disappear": frozenset({"copies"}),
    "other_files": frozenset({"other files"}),
    "large_extras": frozenset({"extras"}),
    "stopped_jobs": frozenset({"stop", "symlinks", "folder symlinks"}),
    "failing_deletes": frozenset({"failures", "symlinks", "folder symlinks"}),
    "folders_that_go_away": frozenset({"away", "symlinks"}),
    "wrong_services": frozenset({"services"}),
    "extra_folders": frozenset({"duplicates"}),
    "extra_folders_and_symlinks": frozenset({"duplicates", "symlinks", "folder symlinks"}),
    "extra_folders_changed_after_the_plan": frozenset({"duplicates", "after"}),
    "extra_folders_changed_during_the_job": frozenset({"duplicates", "during"}),
    "extra_folders_and_wrong_services": frozenset({"duplicates", "services"}),
}
WORLDS = int(os.environ.get("CLEANOUT_FUZZ_WORLDS", "25"))

FILMS = (
    "Alpha",
    "alpha",  # Another film, in another folder
    "Bravo 2",
    "Caf\u00e9 \u00c5rhus",
    unicodedata.normalize("NFD", "Caf\u00e9 \u00c5rhus"),
    'It\'s #1 "100%" & more?',
    "Ends with a dot.",
    "\u5343\u3068\u5343\u5c0b",
)
SHOWS = ("Zulu", "Yankee", "X\u00e6r\u00f8 [x] *")
VIDEO = ".mkv"


@dataclass(frozen=True)
class What:
    """What the oracle knows about a name, from when it was made."""

    work: str
    season: int | None
    main: bool


@dataclass(frozen=True)
class Status:
    ino: int
    size: int
    mode: int
    target: str | None

    @property
    def is_folder(self) -> bool:
        return stat.S_ISDIR(self.mode)


@dataclass
class Snapshot:
    """Everything there is, also outside the folders that the app knows."""

    names: dict[str, Status]
    # What can be opened through each name. A symlink to a folder gives all that is in it
    reach: dict[str, frozenset[int]]

    @classmethod
    def take(cls, folder: Path, skip: Path) -> Snapshot:
        names: dict[str, Status] = {}
        for parent, folders, files in os.walk(folder):
            if parent == str(skip):
                folders.clear()
                continue
            for name in folders + files:
                path = os.path.join(parent, name)
                status = os.lstat(path)
                target = os.readlink(path) if stat.S_ISLNK(status.st_mode) else None
                size = 0 if stat.S_ISDIR(status.st_mode) else status.st_size
                names[path] = Status(status.st_ino, size, status.st_mode, target)
        names.pop(str(skip), None)
        reach = {path: _reach(path) for path, status in names.items() if not status.is_folder}
        return cls(names, reach)

    def sizes(self) -> dict[int, int]:
        return {s.ino: s.size for s in self.names.values() if stat.S_ISREG(s.mode)}


def _reach(path: str) -> frozenset[int]:
    if os.path.isdir(path):
        found = [os.path.join(parent, file) for parent, _, files in os.walk(path) for file in files]
        return frozenset(os.stat(file).st_ino for file in found if os.path.exists(file))
    return frozenset({os.stat(path).st_ino}) if os.path.exists(path) else frozenset()


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "/")


@dataclass
class Choice:
    """What a person chose. Library titles go by their folder, the others by the downloads that the page shows."""

    seasons: dict[str, frozenset[int] | None] = field(default_factory=dict)  # By the path of the title
    ids: dict[str, str] = field(default_factory=dict)
    downloads: dict[str, set[str]] = field(default_factory=dict)  # Shown with each title
    in_library: set[str] = field(default_factory=set)
    places: list[str] = field(default_factory=list)
    include_shared: bool = False
    # Only the extra folders of titles that have several. By each of them, the one that the page says will stay
    keep: dict[str, str] = field(default_factory=dict)

    def add(self, detail: dict[str, Any], seasons: frozenset[int] | None) -> None:
        """A title as the page shows it. All of its folders are chosen."""
        for path in [folder["path"] for folder in detail["folders"]] or [detail["path"]]:
            self.seasons[path] = seasons
            self.ids[path] = detail["id"]
            self.downloads[path] = {download["path"] for download in detail["downloads"]}
            if detail["library"]:
                self.in_library.add(path)


class World:
    def __init__(self, folder: Path, seed: int, features: frozenset[str]) -> None:
        self.random = Random(seed)
        self.features = features
        self.nas = Nas(folder)
        self.share = str(self.nas.share)
        self.libraries = [root.path for root in self.nas.config.libraries]
        self.outside = self.nas.folder / "outside"
        self.outside.mkdir()
        self.what: dict[str, What] = {}
        self.entries: list[str] = []
        self.lies: set[str] = set()  # Names for which the server says that there is only one link
        self.changed: set[str] = set()  # Names that are another file now than when the plan was made
        self.made_for: dict[str, set[int | None]] = {}  # The seasons that each download was made with
        self.old_names: dict[str, str] = {}  # What a download was called when the page was made
        self.copies: list[tuple[str, str]] = []  # Downloads that lost their copy in the library, and that copy
        self.moods: dict[str, str] = {}  # How the services answer now
        self.is_as_planned = True  # False if somebody else changes something on the way
        self.sizes = 20 * MB
        self._downloads()
        self._library()
        self._extra_names()
        self._torrents()
        if "services" in features:
            self._services()

    def chance(self, probability: float) -> bool:
        return self.random.random() < probability

    # ---- Making the files ----

    def file(self, path: str, what: What, size: int | None = None) -> str:
        if size is None:
            # Now and then two different films have the same size
            self.sizes += 0 if self.chance(0.1) else self.random.randint(1, 50 * MB)
            size = self.sizes if what.main else self.random.randint(0, 3000)
        full = str(self.nas.file(path, size))
        self.what[full] = what
        return full

    def link(self, source: str, path: str, what: What | None = None) -> str:
        full = str(self.nas.link(source, path))
        self.what[full] = what or self.what[source]
        return full

    def symlink(self, source: str, path: str, what: What) -> str:
        full = str(self.nas.symlink(source, path))
        self.what[full] = what
        return full

    def _downloads(self) -> None:
        self.films = self.random.sample(FILMS, self.random.randint(2, 4))
        self.shows: dict[str, dict[int, int]] = {}
        for show in self.random.sample(SHOWS, self.random.randint(1, 2)):
            numbers = self.random.sample(range(4), self.random.choice([1, 2, 3]))
            self.shows[show] = {season: self.random.randint(1, 2) for season in numbers}
        # All the videos in the downloads, by what they are
        self.found: dict[tuple[str, int | None, int | None], list[str]] = defaultdict(list)
        for film in self.films:
            for number in range(self.random.choice([0, 1, 1, 1, 2])):
                release = f"{self._dotted(film)}.{self._year(film)}.{1080 if number == 0 else 2160}p.WEB-GRP{number}"
                self._entry(release, [(film, None, None)], loose=self.chance(0.2))
        if self.chance(0.25):
            self._entry("Collection.1080p.BluRay-PACK", [(film, None, None) for film in self.films])
        for show, seasons in self.shows.items():
            everything = [(show, s, e) for s, episodes in seasons.items() for e in range(1, episodes + 1)]
            if self.chance(0.3):
                self._entry(f"{self._dotted(show)}.COMPLETE.1080p-PACK", everything)
            for season in seasons:
                episodes = [key for key in everything if key[1] == season]
                if self.chance(0.4):
                    self._entry(f"{self._dotted(show)}.S{season:02}.1080p-GRP", episodes)
                for key in episodes:
                    if self.chance(0.3):
                        release = f"{self._dotted(show)}.S{season:02}E{key[2]:02}.1080p-ONE"
                        self._entry(release, [key], loose=self.chance(0.4))

    @staticmethod
    def _dotted(name: str) -> str:
        return name.replace(" ", ".")

    @staticmethod
    def _year(film: str) -> int:
        return 1990 + FILMS.index(film)

    def _entry(self, name: str, keys: list[tuple[str, int | None, int | None]], loose: bool = False) -> None:
        folder = self.random.choice(["DL", "DL/radarr", "DL/sonarr"])
        path = f"{folder}/{name}{VIDEO if loose else ''}"
        self.entries.append(f"{self.share}/{path}")
        self.made_for[f"{self.share}/{path}"] = {season for _, season, _ in keys}
        for key in keys:
            work, season, episode = key
            file = path
            if not loose:
                label = self._dotted(work) if season is None else f"{self._dotted(work)}.S{season:02}E{episode:02}"
                file = f"{path}/{label}{VIDEO}"
            what = What(work, season, True)
            # The same file under another name is how cross-seeds are made
            if self.found[key] and self.chance(0.6):
                self.found[key].append(self.link(self.random.choice(self.found[key]), file, what))
            elif self.found[key] and "symlinks" in self.features and self.chance(0.3):
                self.symlink(self.random.choice(self.found[key]), file, what)
            else:
                self.found[key].append(self.file(file, what))
        if not loose:
            nothing = What(keys[0][0], None, False)
            if self.chance(0.5):
                self.file(f"{path}/release.nfo", nothing)
            if self.chance(0.2):
                self.file(f"{path}/Sample/sample{VIDEO}", nothing)
            if self.chance(0.15):
                self.file(f"{path}/.@__thumb/thumb.jpg", nothing)
            self._bonus(path, keys)

    def _bonus(self, path: str, keys: list[tuple[str, int | None, int | None]]) -> None:
        """Something large that isn't one of the videos, and that somebody would miss."""
        work = keys[0][0]
        seasons = {season for _, season, _ in keys}
        # The name of a pack for everything doesn't say a season
        season = None if "COMPLETE" in path else next(iter(seasons))
        if "other files" in self.features and self.chance(0.4):
            if season is not None or None in seasons or self.chance(0.5):
                self.file(f"{path}/Bonus.zip", What(work, season, True))
            else:
                other = self.random.randint(0, 3)
                self.file(f"{path}/{self._dotted(work)}.S{other:02}.iso", What(work, other, True))
        if "extras" in self.features and self.chance(0.4):
            self.file(f"{path}/Featurettes/Making Of{VIDEO}", What(work, season, True))

    def _library(self) -> None:
        for film in self.films:
            for folder in ("movies", "kids"):
                if self.chance(0.8 if folder == "movies" else 0.2):
                    title = f"{folder}/{film} ({self._year(film)})"
                    if "title symlinks" in self.features and self.chance(0.4):
                        mine = [e for e in self.entries if f"/{self._dotted(film)}.{self._year(film)}." in e]
                        if mine := [entry for entry in mine if os.path.isdir(entry)]:
                            self.symlink(self.random.choice(mine), title, What(film, None, True))
                            continue
                    loose = self.chance(0.1)
                    self._import((film, None, None), f"{title}{VIDEO}" if loose else f"{title}/{film}{VIDEO}")
                    if not loose:
                        self._leftovers(title, film)
        for show, seasons in self.shows.items():
            if self.chance(0.2):
                continue
            for season, episodes in seasons.items():
                target = f"shows/{show}/Season {season:02}"
                packs = [e for e in self.entries if e.endswith(f"{self._dotted(show)}.S{season:02}.1080p-GRP")]
                if "folder symlinks" in self.features and packs and self.chance(0.4):
                    self.symlink(packs[0], target, What(show, season, True))
                    continue
                for episode in range(1, episodes + 1):
                    if self.chance(0.85):
                        self._import((show, season, episode), f"{target}/{show} - S{season:02}E{episode:02}{VIDEO}")
            if os.path.isdir(f"{self.share}/shows/{show}"):
                self._leftovers(f"shows/{show}", show)
        if "duplicates" in self.features:
            self._extra_folders()

    def _extra_folders(self) -> None:
        """Other folders with the same film or series, mostly as the same files."""
        for library in ("movies", "kids", "shows"):
            for title in sorted(os.listdir(f"{self.share}/{library}")):
                full = f"{self.share}/{library}/{title}"
                mine = [path for path, what in sorted(self.what.items()) if _inside(path, full) and what.main]
                mine = [path for path in mine if os.path.isfile(path) and not os.path.islink(path)]
                if os.path.islink(full) or not mine or self.chance(0.4):
                    continue
                folder = f"{library}/{title.removesuffix(VIDEO)} {{id-{self.random.randint(1, 9)}}}"
                for path in mine:
                    inside = os.path.relpath(path, full) if path != full else title
                    if self.chance(0.9):
                        self.link(path, f"{folder}/{inside}")
                    elif self.chance(0.5):
                        self.file(f"{folder}/{inside}", self.what[path])
                if os.path.isdir(f"{self.share}/{folder}"):
                    self._leftovers(folder, self.what[mine[0]].work)

    def _leftovers(self, title: str, work: str) -> None:
        if self.chance(0.4):
            self.file(f"{title}/poster.jpg", What(work, None, False))
        if self.chance(0.2):
            self.file(f"{title}/.@__thumb/poster.jpg", What(work, None, False))

    def _import(self, key: tuple[str, int | None, int | None], path: str) -> None:
        what = What(key[0], key[1], True)
        sources = self.found[key]
        symlinks = 3 if "symlinks" in self.features else 0
        how = self.random.choices(["link", "copy", "own", "symlink"], [6, 1, 2, symlinks])
        if not sources or how == ["own"]:
            full = self.file(path, what)
            # Some torrents and other libraries get their name from this one
            if self.chance(0.1):
                sources.append(full)
        elif how == ["copy"]:
            self.file(path, what, os.stat(self.random.choice(sources)).st_size)
        elif how == ["symlink"]:
            self.symlink(self.random.choice(sources), path, what)
        else:
            self.link(self.random.choice(sources), path, what)

    def _extra_names(self) -> None:
        real = [path for path in self.what if not os.path.islink(path)]
        for number, path in enumerate(real):
            if self.chance(0.04):
                os.link(path, self.outside / str(number))
            elif self.chance(0.3) and os.stat(path).st_nlink == self._ours(path):
                # The server may say too little, as long as we can find all the names ourselves
                self.lies.add(path)
        if "folder symlinks" in self.features and self.chance(0.4):
            seasons = self.nas.share.glob("shows/*/Season *")
            shows = [path for path in seasons if path.is_dir() and not path.is_symlink()]
            if shows:
                source = self.random.choice(sorted(shows))
                what = What(source.parent.name, int(source.name.split()[-1]), True)
                # From another library, or a download that leads back to the library
                name = self.random.choice([f"courses/{source.parent.name}/{source.name}", "DL/sonarr/Back.To.It"])
                if name.startswith("DL"):
                    self.entries.append(f"{self.share}/{name}")
                self.symlink(str(source), name, what)
        elif "symlinks" in self.features and self.chance(0.3):
            source = self.random.choice([p for p in sorted(self.what) if self.what[p].main])
            self.symlink(source, f"courses/Course/{os.path.basename(source)}", self.what[source])

    def _ours(self, path: str) -> int:
        ino = os.stat(path).st_ino
        return sum(not os.path.islink(name) and os.stat(name).st_ino == ino for name in self.what)

    # ---- Torrents ----

    def _torrents(self) -> None:
        for entry in self.entries:
            while self.chance(0.55):
                self.seed_entry(entry)
        for library in self.libraries:
            for title in sorted(os.listdir(library)):
                if self.chance(0.12):
                    self._seed_library(library, title)

    def seed_entry(self, entry: str) -> None:
        folder = os.path.dirname(entry)
        files = self._below(entry, folder)
        if "rootless" in self.features and os.path.isdir(entry) and self.chance(0.3):
            folder, files = entry, self._below(entry, entry)
            files = self.random.sample(files, self.random.randint(1, len(files)))
        elif "odd folders" in self.features and self.chance(0.4):
            folder = folder.replace("/DL", self.random.choice(["//DL", "/./DL", "/kids/../DL"]))
        self._seed(folder, files)

    def _seed_library(self, library: str, title: str) -> None:
        """Straight from the library: a whole title, or some of its files."""
        files = self._below(f"{library}/{title}", library)
        if files and self.chance(0.4):
            files = self.random.sample(files, self.random.randint(1, len(files)))
        if files:
            self._seed(library, sorted(files))

    def _seed(self, folder: str, files: list[str]) -> None:
        ratio = self.random.choice([0.1, 2.0])
        progress = self.random.choice([1, 1, 1, 0.5])
        self.nas.transmission.add(folder, files, 1000 * MB, ratio=ratio, percentDone=progress)

    @staticmethod
    def _below(path: str, folder: str) -> list[str]:
        """Without what a torrent never has: the folders that the NAS makes by itself."""
        if not os.path.isdir(path):
            return [os.path.relpath(path, folder)]
        found = [os.path.join(p, f) for p, _, files in os.walk(path, followlinks=True) for f in files]
        return sorted(os.path.relpath(file, folder) for file in found if ".@__thumb" not in file)

    # ---- The other services, which are often wrong ----

    def _services(self) -> None:
        nas = self.nas
        films = [f"{self.share}/{f}/{name}" for f in ("movies", "kids") for name in os.listdir(f"{self.share}/{f}")]
        shows = [f"{self.share}/shows/{name}" for name in os.listdir(f"{self.share}/shows")]
        for fake, paths in ((nas.radarr, sorted(films)), (nas.sonarr, sorted(shows))):
            for path in paths:
                if self.chance(0.7):
                    wrong = self.random.choice([path, path, path, path + "/", unicodedata.normalize("NFD", path)])
                    wrong = self.random.choice([*paths, self.share]) if self.chance(0.15) else wrong
                    seasons = [{"seasonNumber": n, "monitored": self.chance(0.8)} for n in range(4)]
                    ids = {"tmdbId": self.random.choice([1, 2, 3, 0, None, "x"]), "tvdbId": self.random.randint(0, 3)}
                    fake.add(os.path.basename(path), wrong, self.random.choice([1990, 0]), seasons=seasons, **ids)
            for hash_ in nas.transmission.torrents:
                if fake.titles and self.chance(0.4):
                    fake.imported(self.random.choice([*fake.titles, 99]), hash_)
                if fake.titles and self.chance(0.4):
                    fake.grabbed(self.random.choice([*fake.titles]), hash_, self.random.choice(["A (Prowlarr)", "", 5]))
        for _ in range(self.random.randint(0, 4)):
            ids = {"tmdb": self.random.randint(0, 3), "tvdb": self.random.randint(0, 3)}
            wrong_rows: list[dict[str, Any]] = [{}, {}, {"media": None}, {"requestedBy": None}, {"seasons": "all"}]
            more = {"seasons": [1, 7]} | self.random.choice([*wrong_rows, {"status": "?"}, {"createdAt": "yesterday"}])
            nas.seerr.ask("{names}", self.random.choice(["movie", "tv"]), **ids, **more)
        for name, service in (("radarr", nas.radarr), ("sonarr", nas.sonarr), ("seerr", nas.seerr)):
            service.handle = self._moody(name, service.handle)  # type: ignore[method-assign]

    def _moody(self, name: str, real: Callable[[httpx.Request], httpx.Response]) -> Callable[..., httpx.Response]:
        def handle(request: httpx.Request) -> httpx.Response:
            mood = self.moods.get(name, "fine")
            if mood == "down":
                raise httpx.ConnectError("Connection refused")
            if mood == "fine":
                return real(request)
            answers: dict[str, dict[str, Any]] = {
                "html": {"text": "<html>Log in</html>"},
                "empty": {"json": []},
                "odd": {"json": {"records": [{}], "results": [1], "pageInfo": {}}},
                "error": {"status_code": 500},
            }
            return httpx.Response(**({"status_code": 200} | answers[mood]))

        return handle

    def change_moods(self) -> str:
        moods = ["fine", "fine", "fine", "down", "html", "empty", "odd", "error"]
        self.moods = {name: self.random.choice(moods) for name in ("radarr", "sonarr", "seerr")}
        return f"the services are now {self.moods}"

    def seeded(self) -> dict[str, set[str]]:
        """The files of each torrent that it can open at this moment."""
        found = {}
        for hash_, torrent in self.nas.transmission.torrents.items():
            paths = {os.path.join(torrent["downloadDir"], file["name"]) for file in torrent["files"]}
            found[hash_] = {path for path in paths if os.path.exists(path)}
        return found

    # ---- What a person does ----

    def choose(self) -> Choice:
        choice = Choice()
        titles = self.nas.titles()
        several = sorted(path for path, title in titles.items() if title["folders"])
        if several and self.chance(0.6):
            for path in self.random.sample(several, self.random.randint(1, len(several))):
                detail = self.nas.detail(path)
                choice.add(detail, None)
                stays = detail["path"]
                del choice.seasons[stays]
                choice.keep |= {folder["path"]: stays for folder in detail["folders"] if folder["path"] != stays}
            choice.places = ["library"]
            return choice
        for path in self.random.sample(sorted(titles), min(len(titles), self.random.choice([1, 1, 2, 3]))):
            detail = self.nas.detail(path)
            seasons = [season["number"] for season in detail["seasons"]]
            some = None
            if seasons and self.chance(0.6):
                some = frozenset(self.random.sample(seasons, self.random.randint(1, len(seasons))))
            choice.add(detail, some)
        choice.places = self.random.choice(
            [["library"], ["downloads"], ["torrents"], ["library", "downloads"], ["library", "downloads", "torrents"]]
        )
        choice.include_shared = self.chance(0.3)
        if "services" in self.features and self.chance(0.6):
            choice.places = [*choice.places, "arr"]
        return choice

    def look_again(self, choice: Choice) -> None:
        """After a refusal the page shows what the chosen titles have now."""
        for path, id_ in choice.ids.items():
            detail = self.nas.state.detail(id_)
            choice.downloads[path] = {download["path"] for download in detail["downloads"]}

    def plan(self, choice: Choice) -> dict[str, Any]:
        items = [(choice.ids[path], some) for path, some in choice.seasons.items()]
        return self.nas.state.plan(items, choice.places, choice.include_shared, bool(choice.keep))  # type: ignore[arg-type]

    def change(self, when: str, planned: list[str]) -> str:
        """Something else uses the NAS at the same time."""
        names = [path for path in sorted(self.what) if os.path.isfile(path) and not os.path.islink(path)]
        # Most of the time something that matters
        pool = [path for path in planned if path in names]
        path = self.random.choice(pool if pool and self.chance(0.8) else names)
        entries = [entry for entry in self.entries if os.path.exists(entry)]
        changes = ["remove", "replace", "same size", "grow", "new file", "torrent", "outside"]
        if when == "after":
            changes += ["swap folder", "torrent stays"]
        change = self.random.choice(changes)
        if change == "remove":
            os.unlink(path)
        elif change in ("replace", "same size"):
            size = os.stat(path).st_size + (change == "replace")
            # Made before the old one goes, or it could get the same number
            self.nas.file("new", size).rename(path)
            self.changed.add(path)
        elif change == "grow":
            os.truncate(path, os.stat(path).st_size + 1)
            self.changed.add(path)
        elif change == "new file":
            self.file(f"{path}.new.mkv", self.what[path])
        elif change == "torrent" and entries:
            self.seed_entry(self.random.choice(entries))
        elif change == "outside":
            os.link(path, self.outside / "new")
        elif change == "swap folder":
            folder = os.path.dirname(path)
            if folder not in self.libraries and os.path.relpath(folder, self.share).count("/"):
                moved = self.nas.folder / "elsewhere"
                shutil.move(folder, moved)
                os.symlink(moved, folder)
        elif change == "torrent stays":
            self.nas.transmission.keeps = set(self.nas.transmission.torrents)
        return f"{change}: {path}"

    def rename(self) -> str:
        """Somebody gives a file another name in Transmission, which then renames it on the disk."""
        torrents = self.nas.transmission.torrents
        files = [(t, file) for t in torrents.values() for file in t["files"]]
        files = [(t, file) for t, file in files if os.path.exists(os.path.join(t["downloadDir"], file["name"]))]
        if not files:
            return "no torrent has a file to rename"
        torrent, file = self.random.choice(files)
        around, name = os.path.split(os.path.join(torrent["downloadDir"], file["name"]))
        old, new = (f"{os.path.realpath(around)}/{n}" for n in (name, f"new {name}"))
        os.rename(old, new)
        file["name"] = os.path.join(os.path.dirname(file["name"]), f"new {name}")
        self.old_names[new] = old
        if old in self.what:
            self.what[new] = self.what.pop(old)
        if old in self.entries:
            self.entries[self.entries.index(old)] = new
            self.made_for[new] = self.made_for[old]
        return f"rename {old} to {os.path.basename(new)}"

    def remove_copy(self, planned: list[str]) -> str:
        """The library loses its own copy of something that the plan only deletes from the downloads."""
        found = []
        for path in planned:
            what = self.what.get(path)
            if what is None or not what.main or os.path.islink(path) or path.startswith(tuple(self.libraries)):
                continue
            size = os.stat(path).st_size
            same = [p for p, w in self.what.items() if w == what and p.startswith(tuple(self.libraries))]
            if len(same) != 1 or os.path.islink(same[0]) or os.path.samefile(same[0], path):
                continue
            if os.stat(same[0]).st_size == size:
                found.append((path, same[0]))
        if not found:
            return "there is no copy to remove"
        lost = self.random.choice(found)[1]
        self.copies = [pair for pair in found if pair[1] == lost and lost not in planned]
        os.unlink(lost)
        return f"remove the copy {lost}"


# ---- What may never happen ----


class Oracle:
    def __init__(self, world: World, choice: Choice, plan: dict[str, Any]) -> None:
        self.world = world
        self.choice = choice
        self.plan = plan
        self.before = Snapshot.take(world.nas.folder, world.nas.data)
        self.seeded = world.seeded()
        self.planned = {file["path"]: file for file in plan["files"]}
        self.monitored = self._monitored()
        arr = (world.nas.radarr, world.nas.sonarr)
        self.names = {(fake.kind, id_): row["title"] for fake in arr for id_, row in fake.titles.items()}

    def _monitored(self) -> dict[tuple[str, int], tuple[str, set[int]]]:
        """What Radarr and Sonarr have, and the seasons that they want."""
        return {
            (fake.kind, id_): (row["path"], {s["seasonNumber"] for s in row.get("seasons", []) if s["monitored"]})
            for fake in (self.world.nas.radarr, self.world.nas.sonarr)
            for id_, row in fake.titles.items()
        }

    def title_of(self, path: str) -> str | None:
        """The folder of a library title. None for what isn't in a library."""
        for library in self.world.libraries:
            if path.startswith(library + "/"):
                return f"{library}/{path[len(library) + 1 :].partition('/')[0]}"
        return None

    def is_chosen(self, path: str) -> bool:
        """Whether a name in the library is part of what was chosen."""
        title = self.title_of(self.world.old_names.get(path, path))
        if title not in self.choice.seasons:
            return False
        seasons = self.choice.seasons[title]
        what = self.world.what.get(path)
        # A poster belongs to no season, and nobody misses it
        return seasons is None or what is None or what.season in seasons or not what.main

    def entry_of(self, path: str) -> str:
        """Which download, by what the page showed or else by how it was made."""
        shown = {entry for entries in self.choice.downloads.values() for entry in entries}
        for entry in sorted(shown | set(self.world.entries), key=len, reverse=True):
            if path == entry or path.startswith(entry + "/"):
                return entry
        raise AssertionError(f"{path} isn't part of any download")

    def in_library(self, names: set[str]) -> set[str]:
        """The names in the library that are the same files as these, or lead to them, or that these lead to."""
        inodes = {self.before.names[name].ino for name in names if self.before.names[name].target is None}
        real = {os.path.realpath(name) for name in names}
        found = set()
        for path, status in self.before.names.items():
            if status.is_folder or not self.title_of(path):
                continue
            if status.target is not None:
                leads_to = os.path.realpath(path)
                used = any(_inside(name, leads_to) for name in names)
            else:
                used = status.ino in inodes or any(_inside(path, target) for target in real)
            if used:
                found.add(path)
        return found

    def check_plan(self) -> None:
        """What is in the plan must be what was chosen."""
        downloads: dict[str, set[str]] = defaultdict(set)
        for path, file in self.planned.items():
            if file["place"] == "library":
                assert self.is_chosen(path), f"not chosen: {path}"
                if "library" not in self.choice.places:
                    assert self.plan["places"]["library"]["forced"], f"place not chosen: {path}"
            else:
                downloads[self.entry_of(path)].add(path)
                if "downloads" not in self.choice.places:
                    assert self.plan["places"]["downloads"]["forced"], f"place not chosen: {path}"
        for entry in downloads:
            self._check_download(entry)
        if self.choice.keep:
            assert not downloads, f"only extra folders were chosen: {set(downloads)}"
            assert not self.plan["torrents"], "a torrent, when only extra folders were chosen"
            assert not self.plan["arr"], "Radarr or Sonarr, when only extra folders were chosen"
            self._check_still_there(self.before, self.planned)
        if self.world.is_as_planned:
            self._check_warnings()

    def _check_still_there(self, now: Snapshot, gone: Iterable[str]) -> None:
        """Whatever somebody would miss from an extra folder is in the one that stays, as the same file."""
        for path in gone:
            what, title = self.world.what.get(path), self.title_of(path)
            if title is None or what is None or not what.main or self.before.names[path].target is not None:
                continue
            stays = self.choice.keep[title]
            # Through a symlink too, if somebody has moved the folder and left one
            found = {ino for name, inodes in now.reach.items() if _inside(name, stays) for ino in inodes}
            assert self.before.names[path].ino in found, f"not in the folder that stays: {path}"

    def _check_warnings(self) -> None:
        """Whoever has a film in the library doesn't expect that the download has something large of its own."""
        in_library = [path for path in self.before.reach if self.title_of(path)]
        reached = {ino for path in in_library for ino in self.before.reach[path]}
        sizes = {os.stat(path).st_size for path in in_library if os.path.isfile(path)}
        for path, file in self.planned.items():
            what, status = self.world.what.get(path), self.before.names[path]
            if file["place"] == "library" or not what or not what.main or status.target is not None:
                continue
            entry = self.entry_of(path)
            if not any(title in self.choice.in_library and entry in e for title, e in self.choice.downloads.items()):
                continue
            if status.ino not in reached and status.size not in sizes:
                said = {message["code"] for message in self.plan["messages"]}
                assert "only_in_download" in said, f"nothing said about the only one: {path}"

    def _names_in(self, entry: str) -> set[str]:
        return {path for path in self.before.reach if path == entry or path.startswith(entry + "/")}

    def _check_download(self, entry: str) -> None:
        names = self._names_in(entry)
        users = self.in_library(names)
        labels = [self.world.what[path] for path in names if path in self.world.what and self.world.what[path].main]
        shown = self.world.old_names.get(entry, entry)
        owners = [title for title, entries in self.choice.downloads.items() if shown in entries]
        seasons = [self.choice.seasons[title] for title in owners]
        # The pack of a season is still that when only its .nfo is left
        has = {label.season for label in labels} | self.world.made_for.get(entry, set())
        belongs = any(some is None or has & some for some in seasons)
        # What has changed since the page was made can belong to a title for another reason
        belongs = belongs or any(self.is_chosen(path) for path in users)
        assert belongs, f"download of something else: {entry}"
        if self.choice.include_shared:
            return
        others = {path for path in users if not self.is_chosen(path)}
        assert not others, f"shared but not kept: {entry} is also {sorted(others)}"
        if seasons and None not in seasons:
            chosen = frozenset().union(*[some for some in seasons if some is not None])
            works = {self.world.what[path].work for path in users if path in self.world.what}
            extra = {label for label in labels if label.season not in chosen and (not works or label.work in works)}
            assert not extra, f"seasons that weren't chosen: {entry} has {extra}"

    def check_world(self, job: dict[str, Any] | None, is_quiet: bool, is_smooth: bool) -> None:
        """What is true afterwards, whatever was planned. `is_quiet`: nobody else has changed anything. `is_smooth`:
        nothing got in the way either, so all of it must have been done."""
        after = Snapshot.take(self.world.nas.folder, self.world.nas.data)
        planned_folders = {os.path.dirname(path) for path in self.planned}
        whole = [title for title, seasons in self.choice.seasons.items() if seasons is None]
        self._check_only_what_was_shown(after)
        for path, status in self.before.names.items():
            if path in after.names:
                assert after.names[path] == status, f"changed: {path}"
            elif status.is_folder:
                # Only a folder around something that was deleted, or an empty one in what goes as a whole
                near = any(f == path or f.startswith(path + "/") or path.startswith(f + "/") for f in planned_folders)
                assert near or any(path.startswith(title + "/") for title in whole), f"folder gone: {path}"
            else:
                assert path in self.planned, f"deleted but not in the plan: {path}"
        assert not after.names.keys() - self.before.names.keys(), "something new"

        # Something else has the same name now, and nobody has agreed to lose that
        wrong = {path for path in self.world.changed if path in self.before.names and path not in after.names}
        assert not wrong, f"deleted though it had changed: {sorted(wrong)}"
        broken = {p for p, inodes in after.reach.items() if not inodes and self.before.reach[p]}
        assert not broken, f"dangling: {sorted(broken)}"
        for path, inodes in self.before.reach.items():
            what = self.world.what.get(path)
            if self.title_of(path) and what and what.main and not self.is_chosen(path):
                assert inodes == after.reach[path], f"lost what it leads to: {path}"

        if self.choice.keep:
            self._check_still_there(after, self.before.names.keys() - after.names.keys())
        self._check_torrents(job)
        gone = self.before.sizes().items() - after.sizes().items()
        freed = sum(size for _, size in gone)
        claimed = job["freed_bytes"] if job else 0
        # If somebody else took one of the names, the job can't know that the last one frees something
        right = claimed == freed if is_quiet else claimed <= freed
        assert right, f"freed: the job says {claimed}, but it is {freed}"
        self._check_copies(after)
        self._check_arr(job)
        if job and is_smooth:
            assert (job["state"], job["errors"]) == ("done", []), f"not done: {job['errors']}"
            assert self.plan["freed_bytes"] == freed, f"freed: the plan says {self.plan['freed_bytes']}, not {freed}"
            left = {path for path in [*self.planned, *self.plan["folders"]] if path in after.names}
            assert not left, f"still there: {left}"
            if self.world.is_as_planned:
                self._check_promise()

    def _check_only_what_was_shown(self, after: Snapshot) -> None:
        """The person saw four lists and agreed to those. Nothing else may be gone, removed or changed in an app."""
        gone = {path: status for path, status in self.before.names.items() if path not in after.names}
        folders = {path for path, status in gone.items() if status.is_folder}
        assert folders <= set(self.plan["folders"]), f"folders that weren't shown: {folders}"
        for path in gone.keys() - folders:
            shown = self.planned.get(path)
            assert shown, f"not shown: {path}"
            assert shown["symlink"] == (gone[path].target is not None), f"shown as something else: {path}"
        torrents = self.seeded.keys() - self.world.nas.transmission.torrents.keys()
        assert torrents <= {torrent["hash"] for torrent in self.plan["torrents"]}, "a torrent that wasn't shown"
        now = self._monitored()
        for (kind, id_), (_, seasons) in self.monitored.items():
            left = now.get((kind, id_))
            if left and left[1] == seasons:
                continue
            app = "radarr" if kind == "movie" else "sonarr"
            actions = [a for a in self.plan["arr"] if (a["app"], a["title"]) == (app, self.names[kind, id_])]
            if left is None:
                assert any(a["action"] == "remove" for a in actions), f"not shown: {app} loses {id_}"
            else:
                unmonitored = {n for a in actions if a["action"] == "unmonitor" for n in a["seasons"]}
                assert seasons - left[1] <= unmonitored, f"not shown: {app} doesn't want {seasons - left[1]} of {id_}"

    def _check_copies(self, after: Snapshot) -> None:
        """Nobody agreed to lose the last copy, unless the plan had said already that the library doesn't have it."""
        if "only_in_download" in {message["code"] for message in self.plan["messages"]}:
            return
        shown = {entry for title in self.choice.in_library for entry in self.choice.downloads[title]}
        for download, copy in self.world.copies:
            if self.entry_of(download) in shown:
                assert download in after.names, f"the last one is gone without a word: {download}, after {copy}"

    def _check_arr(self, job: dict[str, Any] | None) -> None:
        now = self._monitored()
        for key, (path, seasons) in self.monitored.items():
            if now.get(key) == (path, seasons):
                continue
            assert "arr" in self.choice.places, f"changed in Radarr or Sonarr: {path}"
            plain = unicodedata.normalize("NFC", path.rstrip("/"))
            chosen = {unicodedata.normalize("NFC", title): some for title, some in self.choice.seasons.items()}
            assert plain in chosen, f"something else is changed in Radarr or Sonarr: {path}"
            if key in now:
                assert seasons - now[key][1] <= (chosen[plain] or set()), f"other seasons aren't wanted now: {path}"
            else:
                assert chosen[plain] is None, f"a whole title is removed for some seasons: {path}"
        if job and any(step["name"] == "arr" and step["state"] == "failed" for step in job["steps"]):
            assert not job["deleted_files"] and not job["removed_torrents"], "went on without Radarr or Sonarr"

    def _check_torrents(self, job: dict[str, Any] | None) -> None:
        left = self.world.seeded()
        for hash_ in left:
            lost = self.seeded[hash_] - left[hash_]
            assert not lost, f"torrent without its files: {sorted(lost)}"
        removed = self.seeded.keys() - left.keys()
        assert removed <= {torrent["hash"] for torrent in self.plan["torrents"]}, "removed another torrent"
        if self.choice.include_shared or not job:
            return
        for hash_ in removed:
            for path in self.seeded[hash_]:
                real = os.path.normpath(path)
                what = self.world.what.get(real)
                if self.title_of(real):
                    assert self.is_chosen(real) or not (what and what.main), f"torrent of something else: {real}"
                else:
                    users = self.in_library({real} & self.before.reach.keys())
                    others = {user for user in users if not self.is_chosen(user)}
                    assert not others, f"torrent is also used by {sorted(others)}"

    def _check_promise(self) -> None:
        """What was chosen and isn't shared goes, or the plan says why not."""
        kept = {shared["download_path"] for shared in self.plan["shared"]}
        for title, seasons in self.choice.seasons.items():
            if seasons is not None:
                continue
            if "library" in self.choice.places and title in self.choice.in_library and title not in kept:
                left = [path for path in self.world.what if self.title_of(path) == title and os.path.lexists(path)]
                assert not left, f"left behind without a word: {left}"
            if "downloads" in self.choice.places:
                left = [e for e in self.choice.downloads[title] if os.path.lexists(e) and e not in kept]
                assert not left, f"left behind without a word: {left}"


@contextmanager
def without_waiting() -> Iterator[None]:
    """Transmission gets fifteen seconds to let go of a torrent. Here each look at the clock takes ten."""
    clock = iter(range(0, 10**9, 10))
    executor.time = SimpleNamespace(  # type: ignore[assignment]
        time=time.time, sleep=lambda seconds: None, monotonic=lambda: next(clock)
    )
    try:
        yield
    finally:
        executor.time = time


class Trouble:
    """What can get in the way: the job is stopped, a file can't be deleted, or a folder is unmounted."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.stops = "stop" in world.features
        self.fails = "failures" in world.features
        self.takes_away = "away" in world.features
        self.moment = world.random.choice(["plan", "confirm", "job"]) if self.takes_away else "job"
        roots = [root.path for root in world.nas.config.roots]
        self.folder = world.random.choice([world.share, *roots])
        self.leaves_roots = world.random.random() < 0.5
        self.away = world.nas.folder / "away"
        self.left = -1  # How many calls it waits for. Nothing happens below zero
        self.has_come = False
        self.too_late: list[str] = []  # What was deleted after the job was told to stop
        self.lock = threading.Lock()

    def arm(self, moment: str) -> None:
        """Lets it come somewhere in this part."""
        if moment != self.moment or not (self.stops or self.takes_away) or self.has_come:
            return
        # A plan reads a few folders, a scan all of them, and a job deletes some files
        calls = {"plan": 6, "confirm": 40, "job": 8}
        self.left = self.world.random.randint(0, calls[moment])

    def tick(self) -> None:
        with self.lock:
            self.left -= 1
            if self.left != -1 or self.has_come:
                return
            self.has_come = True
            if self.stops:
                self.world.nas.state._stop.set()
            else:
                os.rename(self.folder, self.away)
                os.mkdir(self.folder)
                if self.folder == self.world.share and self.leaves_roots:
                    for root in self.world.nas.config.roots:
                        os.makedirs(root.path)

    def bring_back(self, listed: set[str]) -> None:
        """Nothing may have been written in the empty folder, and nobody may think that its files are gone."""
        if not self.takes_away or not self.has_come:
            return
        known = {record.path for record in self.world.nas.state.files or ()}
        assert not [files for _, _, files in os.walk(self.folder) if files], "something new in the empty folder"
        shutil.rmtree(self.folder)
        os.rename(self.away, self.folder)
        lost = {path for path in listed if os.path.lexists(path)} - known
        assert not lost, f"taken off the list, but still there: {sorted(lost)}"


@contextmanager
def in_the_way(trouble: Trouble) -> Iterator[None]:
    delete_file, read_folder = executor.delete_file, scanner._read_folder

    def delete(config: Any, planned: Any) -> None:
        if trouble.stops and trouble.has_come:
            trouble.too_late.append(planned.record.path)
        if trouble.moment == "job":
            trouble.tick()
        if trouble.fails and trouble.world.random.random() < 0.25:
            trouble.has_come = True
            raise OSError(trouble.world.random.choice([errno.EIO, errno.EACCES]), "It doesn't work")
        delete_file(config, planned)

    def read(*args: Any) -> Any:
        if trouble.moment != "job" and trouble.left >= 0:
            trouble.tick()
        return read_folder(*args)

    executor.delete_file = delete
    scanner._read_folder = read
    try:
        yield
    finally:
        executor.delete_file = delete_file
        scanner._read_folder = read_folder


@contextmanager
def server_that_says_too_little(world: World) -> Iterator[None]:
    """Gives some files one link, whatever the truth is."""
    real = scanner.make_record

    def make_record(path: str, root: str, status: os.stat_result) -> Any:
        record = real(path, root, status)
        return record._replace(nlink=1) if record and path in world.lies else record

    scanner.make_record = make_record
    try:
        yield
    finally:
        scanner.make_record = real


def run(folder: Path, seed: int, group: str) -> str:
    """One world from beginning to end. Returns how it went, and raises if something is wrong."""
    features = GROUPS[group]
    world = World(folder, seed, features)
    moment = next((when for when in ("before", "after", "during") if when in features), None)
    if "renames" in features:
        moment = world.random.choice(["before", "after", "during"])
    elif "copies" in features:
        moment = "after"
    world.is_as_planned = moment is None
    trouble = Trouble(world)
    story: list[str] = []
    plan: dict[str, Any] = {}
    job = None
    choice = Choice()

    def change(when: str) -> None:
        if when != moment:
            return
        planned = [file["path"] for file in plan.get("files", [])]
        if "renames" in features:
            what = world.rename()
        elif "copies" in features:
            what = world.remove_copy(planned)
        else:
            what = world.change("before" if when == "before" else "after", planned)
        story.append(f"{when} the plan, {what}" if when != "during" else f"during the job, {what}")

    def next_part(name: str) -> None:
        trouble.arm(name)
        if "services" in features:
            story.append(f"{name}: {world.change_moods()}")

    try:
        with server_that_says_too_little(world), without_waiting(), in_the_way(trouble):
            if "services" in features:
                story.append(f"scan: {world.change_moods()}")
            world.nas.scan()
            choice = world.choose()
            if moment == "before":
                world.lies.clear()
                change("before")
                world.changed.clear()  # The plan looks at the disk again, so it knows
            listed = {record.path for record in world.nas.state.files or ()}
            next_part("plan")
            plan = world.plan(choice)
            if not plan["blockers"] and not trouble.has_come:
                Oracle(world, choice, plan).check_plan()
            change("after")
            oracles = [Oracle(world, choice, plan)] if not trouble.has_come else []

            def change_late() -> None:
                """After the new look at everything that a job starts with, so only the executor can notice."""
                if moment == "during":
                    change("during")
                    oracles.append(Oracle(world, choice, plan))
                next_part("job")

            if not plan["blockers"]:
                next_part("confirm")
                job = world.nas.carry_out(plan, change_late)
                if job["state"] == "refused" and moment == "before":
                    # The page was out of date. Now it isn't, so this time it must work
                    story.append(f"refused: {job['errors']}")
                    job = None
                    try:
                        world.look_again(choice)
                        plan = world.plan(choice)
                    except Problem:
                        return "gone"
                    oracles = [Oracle(world, choice, plan)]
                    if not plan["blockers"]:
                        oracles[0].check_plan()
                        job = world.nas.carry_out(plan)
            trouble.bring_back(listed)
            assert not trouble.too_late, f"went on after it was stopped: {trouble.too_late}"
            is_smooth = moment in (None, "before") and not trouble.has_come
            if "arr" in choice.places and {world.moods.get("radarr"), world.moods.get("sonarr")} != {"fine"}:
                is_smooth = False
            for oracle in oracles[-1:]:
                oracle.check_world(job, moment in (None, "before"), is_smooth)
    except AssertionError as error:
        raise AssertionError(_explain(seed, group, error, choice, plan, job, story)) from error
    except Exception as error:
        raise AssertionError(_explain(seed, group, repr(error), choice, plan, job, story)) from error
    return "blocked" if plan["blockers"] else "deleted" if plan["files"] else "only torrents"


def _explain(
    seed: int, group: str, error: object, choice: Choice, plan: dict[str, Any], job: Any, story: list[str]
) -> str:
    lines = [str(error).partition("\nassert")[0], f"CLEANOUT_FUZZ_SEED={seed} pytest tests/test_fuzz.py -k {group}"]
    lines += [f"chosen: {path}, seasons {some and sorted(some)}" for path, some in choice.seasons.items()]
    lines += [f"only an extra folder: {path}, and {stays} stays" for path, stays in choice.keep.items()]
    lines += [f"places: {choice.places}, include_shared: {choice.include_shared}", *story]
    for key in ("files", "torrents", "shared", "messages", "blockers"):
        lines += [f"{key}: {item}" for item in plan.get(key, [])]
    lines += [f"job: {job}"] if job else []
    return "\n  ".join(lines)


@pytest.mark.parametrize("group", GROUPS)
def test_random_worlds(tmp_path: Path, group: str) -> None:
    only = os.environ.get("CLEANOUT_FUZZ_SEED")
    for seed in [int(only)] if only else range(WORLDS):
        folder = tmp_path / str(seed)
        folder.mkdir()
        run(folder, seed, group)
        shutil.rmtree(folder)
