"""Turns file names, torrents and what the services know into titles.

`build` only looks at its arguments. What is linked to what, and so what can be deleted together, comes from the
files alone: Radarr, Sonarr, Plex and Seerr only add names and facts to it.
"""

import hashlib
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from . import names, text
from .config import Config, Kind, Place, Root
from .models import (
    PLEX_OWNER,
    ArrData,
    ArrTitle,
    FileKey,
    FileRecord,
    PlexData,
    PlexItem,
    PlexSection,
    SeerrData,
    SeerrRequest,
    Torrent,
    TorrentData,
)

Location = Literal["library", "linked", "partial", "copied", "downloads"]
FileState = Literal["library_only", "linked", "downloads_only", "copy", "symlink", "broken_symlink"]
WatchState = Literal["never", "partial", "watched", "not_in_plex", "unknown"]

# Smaller files have the same size by chance
COPY_MIN_SIZE = 10_000_000
# A larger one may be a film with that word in its name
SAMPLE_MAX_SIZE = 300_000_000
# Words in labels and names of containers, for what is neither films nor series
OTHER_LABELS = frozenset("lidarr music readarr chaptarr books ebooks audiobooks comics games software".split())


@dataclass(slots=True, eq=False)
class TitleFile:
    """A name that belongs to a title. A download that several titles are linked to has one for each."""

    record: FileRecord
    title: Title
    place: Place
    state: FileState
    main: bool
    called_sample: bool
    season: int | None
    episodes: tuple[int, ...]
    links: int
    entry: Entry | None = None

    @property
    def size(self) -> int:
        return 0 if self.record.is_symlink else self.record.size

    @property
    def is_big(self) -> bool:
        """Not a main file, but may well be what somebody wanted: a disc image, a book, a film in a folder "Other"."""
        return self.size >= COPY_MIN_SIZE and not self.main and not self.is_sample

    @property
    def is_sample(self) -> bool:
        """Nearly every scene release has one. A warning about each would teach people to ignore the warnings."""
        return self.called_sample and self.size < SAMPLE_MAX_SIZE

    @property
    def matters(self) -> bool:
        """Whether its title would miss it. Nobody misses a poster, unless it is in the library and all there is.
        Songs are small too, but together they are an album."""
        if self.main or self.is_big or self.state == "linked":
            return True
        if self.title.library is not None and not self.title.has_videos:
            return True
        if self.is_sample:
            return False
        return self.season is not None or (self.title.sizes.total >= COPY_MIN_SIZE and not self.title.has_videos)


@dataclass(slots=True, eq=False)
class Entry:
    """A download: one folder or file directly in a downloads folder, or in a container."""

    id: str
    path: str
    root: Root
    name: str
    group: str  # The names of the containers it is in
    records: list[FileRecord] = field(default_factory=list)
    torrents: list[Torrent] = field(default_factory=list)
    titles: list[Title] = field(default_factory=list)  # In order of name
    files: list[TitleFile] = field(default_factory=list)


@dataclass(slots=True)
class Watch:
    state: WatchState
    last_viewed_at: int = 0
    last_viewed_by: str | None = None
    plays: int = 0
    watched: int = 0
    total: int = 0


@dataclass(slots=True)
class Sizes:
    library_only: int = 0
    linked: int = 0
    downloads_only: int = 0
    duplicate: int = 0

    @property
    def total(self) -> int:
        return self.library_only + self.linked + self.downloads_only


@dataclass(slots=True)
class TitleRequest:
    """Somebody asked for it in Seerr."""

    by: str
    at: int
    seasons: list[int] | None
    viewed: bool | None  # Whether that person has watched any of it. None if we can't tell


@dataclass(slots=True)
class Episode:
    """One main file of a series, with all the names it has."""

    files: list[TitleFile]  # Those in the library first
    season: int | None
    episodes: tuple[int, ...]
    title: str | None
    location: Location
    watch: Watch
    torrents: list[Torrent]


@dataclass(slots=True, eq=False)
class Title:
    id: str
    kind: Kind
    name: str
    year: int | None
    # What the name on the disk says. Everything that decides something uses this, and never what an app answers
    disk_name: str
    disk_year: int | None
    library: Root | None
    path: str
    files: list[TitleFile] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    library_torrents: list[Torrent] = field(default_factory=list)  # Those that seed straight from the library
    plex: list[PlexItem] = field(default_factory=list)
    arr: ArrTitle | None = None
    imported_to: ArrTitle | None = None  # Downloads only: what the history of Radarr or Sonarr says that it was for
    related: Title | None = None
    requests: list[TitleRequest] = field(default_factory=list)  # Newest first
    indexers: dict[str, str] = field(default_factory=dict)  # Of every torrent there is, by its hash
    # Several folders in the libraries can have the same film or series, as the same files. Each is a title, since a
    # plan takes them one by one, and people see one more that has all of it
    row: Title | None = None  # That one, for each of the folders
    folders: list[Title] = field(default_factory=list)  # And its folders. The first is the one to keep
    # Worked out from the files
    has_videos: bool = False
    sizes: Sizes = field(default_factory=Sizes)
    location: Location = "library"
    watch: Watch = field(default_factory=lambda: Watch("unknown"))

    @property
    def shown(self) -> Title:
        """What people see it as."""
        return self.row or self

    @property
    def library_files(self) -> list[TitleFile]:
        return [file for file in self.files if file.place == "library"]

    @property
    def seasons(self) -> list[int]:
        return sorted({f.season for f in self.files if f.season is not None}) if self.kind == "tv" else []

    @property
    def torrents(self) -> list[Torrent]:
        found = {t.hash: t for entry in self.entries for t in entry.torrents}
        return list((found | {t.hash: t for t in self.library_torrents}).values())

    @property
    def label(self) -> str:
        return f"{self.name} ({self.year})" if self.year and str(self.year) not in self.name else self.name


@dataclass(slots=True)
class Catalog:
    titles: dict[str, Title]
    rows: list[Title]  # What people see: the titles, where folders with the same files are one
    entries: list[Entry]
    names: dict[FileKey, list[FileRecord]]  # All the names of each file, without symlinks
    symlinks: list[FileRecord]
    file_of: dict[str, list[TitleFile]]  # By path
    containers: frozenset[str]
    common: frozenset[str]  # Folders that are configured for many titles or downloads, in NFC
    torrents: TorrentData
    entries_of: dict[str, list[Entry]]  # By torrent hash
    stray: list[Torrent]  # Torrents in folders that aren't configured
    plex_sections: list[PlexSection]
    suggested: list[tuple[str, Kind, str]]  # Path, kind and app


def build(
    config: Config,
    records: Sequence[FileRecord],
    torrents: TorrentData | None = None,
    plex: PlexData | None = None,
    arr: Sequence[ArrData] = (),
    seerr: SeerrData | None = None,
) -> Catalog:
    return _Builder(config, records, torrents or TorrentData([]), plex, arr, seerr or SeerrData()).build()


class _Builder:
    def __init__(
        self,
        config: Config,
        records: Sequence[FileRecord],
        torrents: TorrentData,
        plex: PlexData | None,
        arr: Sequence[ArrData],
        seerr: SeerrData,
    ) -> None:
        self.config = config
        self.roots = {root.path: root for root in config.roots}
        # Sorted, so that the result doesn't depend on which folder the disk answered for first
        self.records = sorted(records)
        self.torrents = torrents
        self.plex = plex
        self.arr = arr
        self.seerr = seerr

        self.names: dict[FileKey, list[FileRecord]] = defaultdict(list)
        for record in self.records:
            if not record.is_symlink:
                self.names[record.key].append(record)
        self.symlinks = [record for record in self.records if record.is_symlink]
        self.containers = self._containers()
        self.common = self._common_folders()
        self.titles: list[Title] = []
        self.entries: dict[str, Entry] = {}
        self.entries_of: dict[str, list[Entry]] = defaultdict(list)
        self.stray: list[Torrent] = []

    def build(self) -> Catalog:
        library = self._library_titles()
        self._download_entries()
        self._torrents(library)
        self._attach(library)
        self._add_arr(library)
        self._downloads_only(library)
        self._add_plex(library)
        merged = self._same_files(library)
        rows = list({title.shown.id: title.shown for title in self.titles}.values())
        self._add_requests(rows)
        indexers = self._indexers()
        for title in [*self.titles, *merged]:
            title.indexers = indexers
            _summarize(title)
        for row in merged:
            row.folders[0].requests = row.requests
        file_of: dict[str, list[TitleFile]] = defaultdict(list)
        for title in self.titles:
            for file in title.files:
                file_of[file.record.path].append(file)
        return Catalog(
            titles={title.id: title for title in self.titles},
            rows=rows,
            entries=list(self.entries.values()),
            names=self.names,
            symlinks=self.symlinks,
            file_of=file_of,
            containers=self.containers,
            common=self.common,
            torrents=self.torrents,
            entries_of=self.entries_of,
            stray=self.stray,
            plex_sections=self.plex.sections if self.plex else [],
            suggested=self._suggestions(),
        )

    # ---- The library ----

    def _library_titles(self) -> dict[str, Title]:
        titles: dict[str, Title] = {}
        for record in self.records:
            root = self.roots.get(record.root)
            if root is None or root.place != "library":
                continue
            first, _, rest = record.path[len(root.path) + 1 :].partition("/")
            # Loose files are only titles if they are videos. A symlink can lead to a whole folder, or have done so
            may_be_folder = record.to_folder or (record.broken and "." not in first)
            if not rest and (self._is_shortcut(record) or not (names.is_video(first) or may_be_folder)):
                continue
            path = f"{root.path}/{first}"
            title = titles.get(path)
            if title is None:
                name, year = names.parse_folder(first)
                title = Title(_id("library", path), root.kind, name, year, name, year, root, path)
                titles[path] = title
            info = names.file_info(rest or first)
            title.files.append(
                TitleFile(
                    record,
                    title,
                    "library",
                    self._symlink_state(record) or "library_only",
                    info.main,
                    info.sample,
                    info.season if root.kind == "tv" else None,
                    info.episodes if root.kind == "tv" else (),
                    self._links(record),
                )
            )
        self.titles += titles.values()
        return titles

    @staticmethod
    def _symlink_state(record: FileRecord) -> FileState | None:
        if not record.is_symlink:
            return None
        return "broken_symlink" if record.broken else "symlink"

    def _links(self, record: FileRecord) -> int:
        if record.is_symlink:
            return 1
        # SMB servers can say 1 for all files
        return max(record.nlink, len(self.names[record.key]))

    # ---- The downloads ----

    def _containers(self) -> frozenset[str]:
        folders = {torrent.folder for torrent in self.torrents.torrents}
        if self.torrents.incomplete_folder:
            folders.add(self.torrents.incomplete_folder)
        return self._with_parents(folders) | self._configured_containers()

    def _configured_containers(self) -> frozenset[str]:
        return self._with_parents(folder for root in self.config.downloads for folder in root.containers)

    def _with_parents(self, folders: Iterable[str]) -> frozenset[str]:
        """Those in the downloads. Each folder on the way to a container is one too."""
        found: set[str] = set()
        # Transmission doesn't always write å the way the disk does
        plain = {names.nfc(folder) for folder in folders}
        for root in self.config.downloads:
            top = names.nfc(root.path)
            for folder in plain:
                while folder.startswith(top + "/"):
                    found.add(folder)
                    folder = folder.rpartition("/")[0]
        return frozenset(found)

    def _common_folders(self) -> frozenset[str]:
        """Those that somebody has said hold many titles or downloads, and the folders around them. None belongs to a
        title. Where a torrent downloads to says less: that can be the folder of one film, or of a few episodes."""
        found = {"/"} | self._configured_containers()
        for root in self.config.roots:
            path = names.nfc(root.path)
            while path:
                found.add(path)
                path = path.rpartition("/")[0]
        return frozenset(found)

    def _is_shortcut(self, record: FileRecord) -> bool:
        """A symlink such as DL/films -> DL/radarr. What is behind it is everything there, and not one title."""
        return record.to_folder and names.nfc(record.target or "") in self.common

    def _entry_path(self, path: str, root: Root) -> str:
        """Which download a path belongs to."""
        entry = root.path
        for part in root.parts(path) or ():
            entry += "/" + part
            if names.nfc(entry) not in self.containers:
                break
        return entry

    def _download_entries(self) -> None:
        for record in self.records:
            root = self.roots.get(record.root)
            if root is None or root.place != "downloads":
                continue
            path = self._entry_path(record.path, root)
            if path == record.path and self._is_shortcut(record):
                continue
            entry = self.entries.get(path)
            if entry is None:
                group, _, name = path[len(root.path) + 1 :].rpartition("/")
                entry = Entry(_id("download", path), path, root, name, group)
                self.entries[path] = entry
            entry.records.append(record)

    def _torrents(self, library: dict[str, Title]) -> None:
        """Finds the downloads that each torrent uses, from its paths. The files don't have to be there."""
        # More than one if the same name is written in two ways. Then the torrent could be using either
        places: dict[str, list[Entry | Title]] = defaultdict(list)
        ours: list[Entry | Title] = [*library.values(), *self.entries.values()]
        for one in ours:
            for path in names.spellings(one.path):
                places[path].append(one)
        for torrent in sorted(self.torrents.torrents, key=lambda t: (t.name, t.hash)):
            used: dict[int, Entry | Title] = {}
            for top in self._tops(torrent):
                root = self.config.root_of(top)
                if root is None:
                    continue
                is_download = root.place == "downloads"
                path = self._entry_path(top, root) if is_download else _first_below(top, root)
                for place in places.get(names.nfc(path), ()):
                    used[id(place)] = place
            for place in used.values():
                if isinstance(place, Entry):
                    place.torrents.append(torrent)
                    self.entries_of[torrent.hash].append(place)
                else:
                    place.library_torrents.append(torrent)
            # Also in a folder of ours, where it should have something
            if torrent.files and not used:
                self.stray.append(torrent)

    def _tops(self, torrent: Torrent) -> Iterable[str]:
        """The paths that the torrent may have, as few as needed to find its downloads."""
        folders = [torrent.folder]
        if torrent.progress < 1 and self.torrents.incomplete_folder:
            folders.append(self.torrents.incomplete_folder)
        for_many = self.common | self.containers
        for folder in folders:
            for first in dict.fromkeys(file.partition("/")[0] for file in torrent.files):
                top = f"{folder}/{first}"
                if names.nfc(top) in for_many:
                    yield from (f"{folder}/{file}" for file in torrent.files if file.partition("/")[0] == first)
                else:
                    yield top
        yield from torrent.elsewhere

    # ---- Which downloads belong to which titles ----

    def _attach(self, library: dict[str, Title]) -> None:
        by_key: dict[FileKey, list[TitleFile]] = defaultdict(list)
        by_target: dict[str, list[TitleFile]] = defaultdict(list)  # Symlinks in the library, by what they lead to
        by_size: dict[int, list[TitleFile]] = defaultdict(list)
        for title in library.values():
            for file in title.files:
                if file.record.is_symlink:
                    for target in self._behind(file.record):
                        by_target[target.path].append(file)
                else:
                    by_key[file.record.key].append(file)
                    if file.main and file.record.size >= COPY_MIN_SIZE:
                        by_size[file.record.size].append(file)

        for entry in self.entries.values():
            linked: list[tuple[FileRecord, list[TitleFile]]] = []
            copies: list[tuple[FileRecord, list[TitleFile]]] = []
            rest: list[FileRecord] = []
            for record in entry.records:
                same = by_key.get(record.key, []) + by_target.get(record.path, [])
                if record.is_symlink:
                    same += [file for real in self._behind(record) for file in by_key.get(real.key, [])]
                if same:
                    linked.append((record, same))
                elif copied := [f for f in by_size.get(record.size, ()) if self._is_copy(f, entry, record)]:
                    copies.append((record, copied))
                else:
                    rest.append(record)
            titles = {file.title.path: file.title for _, files in linked + copies for file in files}
            if not titles:
                continue
            # By the name on the disk: an app that is wrong or down mustn't move files between titles
            entry.titles = sorted(titles.values(), key=lambda t: (names.sort_name(t.disk_name), t.path))
            for title in entry.titles:
                title.entries.append(entry)
            for record, files in linked:
                self._give(entry, record, files, "linked")
            for record, files in copies:
                self._give(entry, record, files, "copy")
            for record in rest:
                self._give_by_name(entry, record, entry.titles[0])

        for title in library.values():
            in_downloads = {f.record.key for f in title.files if f.place == "downloads" and f.state == "linked"}
            behind_symlinks = {
                real.key
                for f in title.files
                if f.place == "downloads" and f.record.is_symlink
                for real in self._behind(f.record)
            }
            for file in title.files:
                if file.state == "library_only" and file.record.key in in_downloads | behind_symlinks:
                    file.state = "linked"

    def _behind(self, symlink: FileRecord) -> list[FileRecord]:
        """The files that a symlink leads to, as far as they are in our folders. In a folder that it leads to, other
        symlinks can lead on to more."""
        target = symlink.target or ""
        found: list[FileRecord] = []
        if self._is_shortcut(symlink):
            return found
        for index in range(bisect_left(self.records, (target,)), len(self.records)):
            record = self.records[index]
            if record.path != target and not record.path.startswith(target + "/"):
                # "Film.mkv" sorts between "Film" and "Film/..."
                if record.path.startswith(target):
                    continue
                break
            found.append(record)
            if record.is_symlink and record.path != symlink.path and not record.to_folder:
                real = self.names.get((record.target_dev, record.target_ino), ())
                found += [other for other in real if other.path == record.target]
        return found

    def _is_copy(self, file: TitleFile, entry: Entry, record: FileRecord) -> bool:
        info = names.file_info(self._below_container(entry, record))
        if not info.main or record.is_symlink:
            return False
        name = record.path.rpartition("/")[2]
        if names.nfc(name) == names.nfc(file.record.path.rpartition("/")[2]):
            return True
        title = file.title
        both_known = title.kind == "tv" and info.episodes and file.episodes
        if both_known and (info.season, info.episodes) != (file.season, file.episodes):
            return False
        releases = [names.parse_release(entry.name), names.parse_release(name)]
        # A folder with another year is another film, also if the file in it doesn't say a year
        years = {release.year for release in releases if release.year}
        if title.disk_year and years and title.disk_year not in years:
            return False
        return any(
            names.normalize(release.name) == names.normalize(title.disk_name)
            and not (release.is_tv and title.kind == "movie")
            for release in releases
        )

    def _give(self, entry: Entry, record: FileRecord, same: list[TitleFile], state: FileState) -> None:
        """Gives a download to the titles that have the same file, once for each title and season."""
        info = names.file_info(self._below_container(entry, record))
        seen = set()
        for other in same:
            # A symlink to a whole folder doesn't know the seasons of what is in it
            whole_folder = other.record.to_folder
            season = info.season if whole_folder and other.season is None else other.season
            if (other.title.path, season) in seen:
                continue
            seen.add((other.title.path, season))
            is_tv = other.title.kind == "tv"
            file = TitleFile(
                record,
                other.title,
                "downloads",
                self._symlink_state(record) or state,
                info.main,
                info.sample,
                season if is_tv else None,
                (info.episodes if whole_folder else other.episodes) if is_tv else (),
                self._links(record),
                entry,
            )
            other.title.files.append(file)
            entry.files.append(file)

    def _give_by_name(self, entry: Entry, record: FileRecord, title: Title) -> None:
        info = names.file_info(self._below_container(entry, record))
        is_tv = title.kind == "tv"
        file = TitleFile(
            record,
            title,
            "downloads",
            self._symlink_state(record) or "downloads_only",
            info.main,
            info.sample,
            info.season if is_tv else None,
            info.episodes if is_tv else (),
            self._links(record),
            entry,
        )
        title.files.append(file)
        entry.files.append(file)

    @staticmethod
    def _below_container(entry: Entry, record: FileRecord) -> str:
        return record.path[len(entry.path) - len(entry.name) :]

    # ---- What is only in the downloads ----

    def _downloads_only(self, library: dict[str, Title]) -> None:
        by_hash = self._arr_by_hash()
        find = _finder(library)
        by_name: dict[tuple[Kind, str], list[Title]] = defaultdict(list)
        for title in library.values():
            for name in {names.normalize(title.disk_name), names.normalize(title.name)}:
                by_name[title.kind, name].append(title)
        # How many downloads there are in each folder that holds some
        neighbours = Counter(path.rpartition("/")[0] for path in self.entries)

        groups: dict[tuple[str, ...], Title] = {}
        for path, entry in sorted(self.entries.items()):
            if entry.titles:
                continue
            known = [pair for torrent in entry.torrents for pair in by_hash.get(torrent.hash, ())]
            kind, release, app_title = self._identify(entry, known, neighbours[path.rpartition("/")[0]] == 1)
            name, year = release.name, release.year
            # By the name on the disk. An app that is wrong mustn't make two films go together
            key: tuple[str, ...] = (kind, path)
            if kind == "tv" and release.named:
                key = (kind, names.normalize(name))
            elif kind == "movie":
                key = (kind, names.normalize(name), str(year))
            if key not in groups:
                id_ = _id("downloads-only", *key)
                groups[key] = Title(id_, kind, name, year, name, year, None, path)
            title = groups[key]
            title.year = title.year or year
            if app_title and not title.imported_to:
                title.name = app_title.name
                title.year = app_title.year or title.year
                title.imported_to = app_title
                title.related = find(app_title.path)
            title.entries.append(entry)
            entry.titles = [title]
            for record in entry.records:
                self._give_by_name(entry, record, title)

        for title in groups.values():
            if title.related is None and title.kind != "other":
                same_name = by_name.get((title.kind, names.normalize(title.name)), [])
                same = [t for t in same_name if not t.year or not title.year or t.year == title.year]
                # Without a year on either side it is a weaker match, so the exact one goes first
                title.related = min(same, key=lambda t: (t.year != title.year, t.path), default=None)
        self.titles += groups.values()

    def _identify(
        self, entry: Entry, known: list[tuple[ArrTitle, bool]], is_alone: bool
    ) -> tuple[Kind, names.Release, ArrTitle | None]:
        """What a download is, from the surest source to the least sure, and what its name on the disk says."""
        # What it was imported to beats what it was grabbed for
        titles = {(t.app, t.id): t for t, imported in known if imported} or {(t.app, t.id): t for t, _ in known}
        app_title = next(iter(titles.values())) if len(titles) == 1 else None
        kind: Kind | None = None
        if app_title:
            kind = "movie" if app_title.app == "radarr" else "tv"
        # A concert in lidarr's folder has a year and a video too, but isn't a film
        elif _kind_from_labels([entry.group]) == "other":
            return "other", names.Release(entry.name, None, False), None

        infos = [(r, names.file_info(self._below_container(entry, r))) for r in entry.records]
        videos = sorted((r for r, info in infos if info.main), key=lambda r: -r.size)
        folder = self._release_of(entry, is_alone)
        releases = [folder, *(names.parse_release(r.path.rpartition("/")[2]) for r in videos)]
        series = next((release for release in releases if release.is_tv and release.named), None)
        if kind is None and any(release.is_tv for release in releases):
            kind = "tv"
        if kind is None and titles:
            kind = "movie" if {app for app, _ in titles} == {"radarr"} else "tv"
        kind = kind or _kind_from_labels([entry.group, *(label for t in entry.torrents for label in t.labels)])
        if kind == "tv":
            return "tv", folder if (folder.is_tv and folder.named) or not series else series, app_title
        dated = next((release for release in releases[:2] if release.year), None)
        if kind == "movie" or (kind is None and dated and videos):
            return "movie", dated or folder, app_title
        return "other", names.Release(entry.name, None, False), app_title

    def _release_of(self, entry: Entry, is_alone: bool) -> names.Release:
        """What the name of a download says, or else the folder that a torrent has for itself: Alpha/S01E01.mkv"""
        own = names.parse_release(entry.name)
        around = entry.path.rpartition("/")[0]
        says_enough = own.named and (own.is_tv or own.year or not is_alone)
        if says_enough or names.nfc(around) in self.common:
            return own
        folder = names.parse_release(around.rpartition("/")[2])
        return replace(folder, year=own.year or folder.year, is_tv=own.is_tv or folder.is_tv)

    # ---- What the services know ----

    def _arr_by_hash(self) -> dict[str, list[tuple[ArrTitle, bool]]]:
        found: dict[str, list[tuple[ArrTitle, bool]]] = defaultdict(list)
        for data in self.arr:
            titles = {title.id: title for title in data.titles}
            for hash_, ids in data.history.items():
                for id_, imported in ids.items():
                    if id_ in titles:
                        found[hash_].append((titles[id_], imported))
        return found

    def _add_arr(self, library: dict[str, Title]) -> None:
        find = _finder(library)
        # Those with exactly the right path last, so that they win
        for known in sorted((t for data in self.arr for t in data.titles), key=lambda t: t.path in library):
            title = find(known.path)
            # A series in Radarr is a mistake in somebody's settings
            if title and (known.app == "radarr") != (title.kind == "tv"):
                title.arr = known
                title.name = known.name
                title.year = known.year or title.year

    def _indexers(self) -> dict[str, str]:
        """Where each torrent came from, as well as it can be told."""
        newest: dict[str, tuple[str, str]] = {}
        for data in self.arr:
            for hash_, grabbed in data.indexers.items():
                newest[hash_] = max(newest.get(hash_, grabbed), grabbed)
        found = {torrent.hash: newest[torrent.hash][1] for torrent in self.torrents.torrents if torrent.hash in newest}
        names_of: dict[str, set[str]] = defaultdict(set)  # By tracker
        # A torrent can announce to several trackers, but only the first says where it is from
        by_host = [(torrent.hash, torrent.trackers[0]) for torrent in self.torrents.torrents if torrent.trackers]
        for hash_, host in by_host:
            if hash_ in found:
                names_of[host].add(found[hash_])
        for hash_, host in by_host:
            if hash_ not in found:
                # Cross-seeds aren't in the history, but others from the same place may be
                found[hash_] = next(iter(names_of[host])) if len(names_of[host]) == 1 else host
        return found

    def _suggestions(self) -> list[tuple[str, Kind, str]]:
        found: list[tuple[str, Kind, str]] = []
        for data in self.arr:
            for folder in data.folders:
                path = names.nfc(folder)
                if any(_inside(path, names.nfc(r.path)) or _inside(names.nfc(r.path), path) for r in self.config.roots):
                    continue
                found.append((folder, "movie" if data.app == "radarr" else "tv", data.app))
        return found

    def _add_plex(self, library: dict[str, Title]) -> None:
        if self.plex is None:
            return
        find = _finder(library)
        for title in self.titles:
            title.watch = Watch("not_in_plex")
        for item in self.plex.items:
            # An item can have several versions, also in different folders
            roots = {file: root for file in item.files if (root := self.config.root_of(file))}
            found = [find(_first_below(file, root)) for file, root in roots.items()]
            for title in {title.path: title for title in found if title}.values():
                title.plex.append(item)

    # ---- The same files in several folders ----

    def _same_files(self, library: dict[str, Title]) -> list[Title]:
        """Makes one row of the folders that have the same film or series. A film that gets a new folder in Radarr can
        leave the old one behind, and Plex can go on with that one.

        Only the files tell. A film that is there twice as two files takes up space twice, and is two titles."""
        mains = {
            title.path: {f.record.key for f in title.library_files if f.main and not f.record.is_symlink}
            for title in library.values()
        }
        having: dict[FileKey, list[Title]] = defaultdict(list)
        for title in library.values():
            for key in sorted(mains[title.path]):
                having[key].append(title)

        group_of: dict[str, list[Title]] = {}
        for titles in having.values():
            for index, one in enumerate(titles):
                for other in titles[index + 1 :]:
                    if not _is_same_title(one, other, mains):
                        continue
                    first, second = group_of.get(one.path, [one]), group_of.get(other.path, [other])
                    if first is not second:
                        group_of |= dict.fromkeys((title.path for title in first + second), first + second)

        return [_row(_keep_first(group, mains)) for group in {id(group): group for group in group_of.values()}.values()]

    def _add_requests(self, titles: list[Title]) -> None:
        """By the IDs, since Seerr knows neither paths nor our names."""
        by_id: dict[tuple[str, str, int], list[int]] = defaultdict(list)
        for number, request in enumerate(self.seerr.requests):
            for site, id_ in (("tmdb", request.tmdb_id), ("tvdb", request.tvdb_id)):
                if id_:
                    by_id[request.kind, site, id_].append(number)
        if not by_id:
            return
        # Everybody in Seerr who says to have a name at plex.tv
        people: dict[str, set[int | None]] = defaultdict(set)
        for request in self.seerr.requests:
            if request.plex_name:
                people[request.plex_name.casefold()].add(request.plex_id)
        accounts = [self._plex_account(request, people) for request in self.seerr.requests]

        for title in titles:
            if title.related:  # An old version. What they asked for is the one in the library
                continue
            numbers = {n for site, id_ in _ids(title) for n in by_id.get((title.kind, site, id_), ())}
            for number in numbers:
                request = self.seerr.requests[number]
                seen = _has_viewed(title, accounts[number], request.seasons)
                title.requests.append(TitleRequest(request.by, request.at, request.seasons, seen))
            title.requests.sort(key=lambda r: (-r.at, r.by, r.seasons or []))

    def _plex_account(self, request: SeerrRequest, people: dict[str, set[int | None]]) -> int | None:
        """The account on the Plex server of somebody in Seerr, or None if it isn't certain.

        It has the same number in both, apart from the owner's, which is 1 on the server. The owner is who has the
        owner's username at plex.tv, which nobody else there can have, and a number that the server doesn't know.
        """
        if self.plex is None or request.plex_id is None:
            return None
        if request.plex_id in self.plex.accounts and request.plex_id != PLEX_OWNER:
            return request.plex_id
        name, owner = request.plex_name, self.plex.owner_name
        if name and owner and name.casefold() == owner.casefold() and len(people[name.casefold()]) == 1:
            return PLEX_OWNER
        return None


def _finder(library: dict[str, Title]) -> Callable[[str], Title | None]:
    """Finds a title by a path from a service, which doesn't always write å the way the disk does.

    Two folders can have names that differ only in that, so the same spelling goes first, and else it must be the only
    one."""
    alike: dict[str, list[Title]] = defaultdict(list)
    for path, title in library.items():
        alike[names.nfc(path)].append(title)

    def find(path: str) -> Title | None:
        candidates = alike.get(names.nfc(path), [])
        return library.get(path) or (candidates[0] if len(candidates) == 1 else None)

    return find


def _is_same_title(one: Title, other: Title, mains: dict[str, set[FileKey]]) -> bool:
    """For two that have a main file in common, which a folder with a whole trilogy has with each of its films."""
    if one.kind != other.kind:
        return False
    if mains[one.path] == mains[other.path]:
        return True
    same_year = not one.disk_year or not other.disk_year or one.disk_year == other.disk_year
    return same_year and names.normalize(one.disk_name) == names.normalize(other.disk_name)


def _keep_first(group: list[Title], mains: dict[str, set[FileKey]]) -> list[Title]:
    """The same folders, with the one to keep first."""
    every = {key for title in group for key in mains[title.path]}

    def order(title: Title) -> tuple[bool | str, ...]:
        return (
            title.arr is None,  # Without the folder that Radarr uses, it would download the film again
            mains[title.path] != every,
            not title.library_torrents,
            not title.plex,
            title.path,
        )

    return sorted(group, key=order)


def _row(folders: list[Title]) -> Title:
    """What people see instead of the folders, with all that is in them."""
    keep = folders[0]
    # A download that is linked to several has a file for each
    files = {(f.record.path, f.season): f for title in folders for f in title.files}
    row = Title(
        keep.id,
        keep.kind,
        keep.name,
        keep.year,
        keep.disk_name,
        keep.disk_year,
        keep.library,
        keep.path,
        files=sorted(files.values(), key=lambda file: file.place != "library"),
        entries=list({entry.path: entry for title in folders for entry in title.entries}.values()),
        library_torrents=list({t.hash: t for title in folders for t in title.library_torrents}.values()),
        arr=keep.arr,
        folders=folders,
        watch=keep.watch,
    )
    row.plex = _one_of_each([item for title in folders for item in title.plex], row)
    for title in folders:
        title.row, title.name, title.year = row, keep.name, keep.year
    return row


def _one_of_each(items: list[PlexItem], row: Title) -> list[PlexItem]:
    """Plex has an item in each library that a file is in. To people it is one film or episode, watched or not."""
    key_of = {names.nfc(f.record.path): f.record.key for f in row.library_files if not f.record.is_symlink}
    found: list[PlexItem] = []
    by_key: dict[FileKey, int] = {}
    for item in {id(item): item for item in items}.values():
        keys = sorted({key_of[path] for path in map(names.nfc, item.files) if path in key_of})
        index = next((by_key[key] for key in keys if key in by_key), len(found))
        for key in keys:
            by_key.setdefault(key, index)
        if index == len(found):
            found.append(item)
            continue
        old = found[index]
        newest = max(old, item, key=lambda one: one.last_viewed_at)
        found[index] = replace(
            old,
            files=[*old.files, *item.files],
            added_at=max(old.added_at, item.added_at),
            last_viewed_at=newest.last_viewed_at,
            last_viewed_by=newest.last_viewed_by,
            plays=old.plays + item.plays,
            started=old.started or item.started,
            tmdb_id=old.tmdb_id or item.tmdb_id,
            tvdb_id=old.tvdb_id or item.tvdb_id,
            viewers=sorted({*old.viewers, *item.viewers}),
        )
    return found


def why_not_clean(row: Title) -> str | None:
    """Why the extra folders of a title can't be removed just like that, or None if they can."""
    keep, *extra = row.folders
    kept = {file.record.key for file in keep.library_files if not file.record.is_symlink}
    for title in extra:
        folder = text.quote(title.path)
        if title.arr:
            return f"{title.arr.app.capitalize()} uses {folder} too, so Cleanout can't tell which folder should stay."
        if title.library_torrents:
            torrent = text.quote(title.library_torrents[0].name)
            return f"The torrent {torrent} seeds straight from {folder}, so that folder is in use."
        for file in title.library_files:
            record = file.record
            if record.broken or not (file.main or file.is_big or record.to_folder):
                continue
            if record.is_symlink or record.key not in kept:
                name = text.quote(record.path.rpartition("/")[2])
                return f"{name} is only in {folder}, and not in the folder that would stay."
    return None


def _ids(title: Title) -> set[tuple[str, int]]:
    """What the title is called at TMDB and TVDB. Plex can be wrong about a film, so the apps go first."""
    known = title.arr or title.imported_to
    found: set[tuple[str, int]] = set()
    for site in ("tmdb", "tvdb"):
        id_ = getattr(known, f"{site}_id", None)
        ids = {id_} if id_ else {getattr(item, f"{site}_id") for item in title.plex}
        found |= {(site, one) for one in ids if one}
    return found


def _has_viewed(title: Title, account: int | None, seasons: list[int] | None) -> bool | None:
    items = [item for item in title.plex if seasons is None or item.season in seasons]
    if account is None or not items:
        return None
    return any(account in item.viewers for item in items)


def watch(title: Title, season: int | None = None) -> Watch:
    """All seasons if none is given."""
    if title.watch.state == "unknown":
        return Watch("unknown")
    return _watch_of(title.plex if season is None else [item for item in title.plex if item.season == season])


def _watch_of(items: Sequence[PlexItem]) -> Watch:
    if not items:
        return Watch("not_in_plex")
    result = Watch("never", total=len(items))
    for item in items:
        result.plays += item.plays
        result.watched += item.plays > 0
        if item.last_viewed_at > result.last_viewed_at:
            result.last_viewed_at = item.last_viewed_at
            result.last_viewed_by = item.last_viewed_by
    if result.watched == result.total:
        result.state = "watched"
    elif result.watched or any(item.started for item in items):
        result.state = "partial"
    return result


def location(title: Title, season: int | None = None) -> Location:
    """All seasons if none is given."""
    files = title.files if season is None else [f for f in title.files if f.season == season]
    library = [f for f in files if f.place == "library"]
    if not library:
        return "downloads"
    main = [f for f in library if f.main] or library
    copied = {(f.record.size, f.season, f.episodes) for f in files if f.state == "copy"}
    if any((f.record.size, f.season, f.episodes) in copied for f in main):
        return "copied"
    linked = {f.record.path: f.state == "linked" or _leads_to_download(f) for f in main}
    if all(linked.values()):
        return "linked"
    return "partial" if any(linked.values()) else "library"


def seeded(torrent: Torrent, title: Title) -> list[TitleFile]:
    """The files that a torrent seeds straight from a library title. All of them if that can't be seen."""
    paths = {names.nfc(path) for path in torrent.paths()}
    files = title.library_files
    return [file for file in files if names.spellings(file.record.path) & paths] or files


def episodes(title: Title) -> list[Episode]:
    """The main files of a series, by season and episode."""
    if title.kind != "tv":
        return []
    names_of: dict[str, list[TitleFile]] = defaultdict(list)
    for file in sorted(title.files, key=lambda f: (f.place != "library", f.record.path)):
        if file.main and not file.record.to_folder:
            names_of[file.record.file_id].append(file)
    # A whole season can be a symlink. Then its episodes have no names of their own in the library
    symlinks = [(r.path, r.target) for r in (f.record for f in title.library_files) if r.to_folder and r.target]
    copied = {(f.record.size, f.season, f.episodes) for f in title.files if f.state == "copy"}
    torrents = _torrents_by_path(title)
    plex: dict[str, list[PlexItem]] = defaultdict(list)
    for item in title.plex:
        for path in item.files:
            plex[names.nfc(path)].append(item)
            for symlink, target in symlinks:
                if _inside(path, symlink):
                    plex[names.nfc(target + path[len(symlink) :])].append(item)

    found = []
    for files in names_of.values():
        first = files[0]
        in_library = first.place == "library" or any(_inside(first.record.path, target) for _, target in symlinks)
        where: Location = "library" if in_library else "downloads"
        if first.state == "copy" or (in_library and (first.record.size, first.season, first.episodes) in copied):
            where = "copied"  # Both halves, which are files of their own
        elif in_library and files[-1].place == "downloads":
            where = "linked"
        paths = sorted({path for file in files for path in names.spellings(file.record.path)})
        items = list({id(item): item for path in paths for item in plex.get(path, ())}.values())
        items.sort(key=lambda item: item.episode or 0)
        hashes = {hash_ for path in paths for hash_ in torrents.get(path, ())}
        found.append(
            Episode(
                files,
                first.season,
                first.episodes,
                " / ".join(dict.fromkeys(item.title for item in items if item.title)) or None,
                where,
                Watch("unknown") if title.watch.state == "unknown" else _watch_of(items),
                [torrent for torrent in title.torrents if torrent.hash in hashes],
            )
        )
    # What isn't known goes last
    found.sort(key=lambda e: (e.season is None, e.season or 0, not e.episodes, e.episodes, e.files[0].record.path))
    return found


def _torrents_by_path(title: Title) -> dict[str, set[str]]:
    """The hashes of the torrents that have each file."""
    found: dict[str, set[str]] = defaultdict(set)
    for torrent in title.torrents:
        for path in [*(f"{torrent.folder}/{file}" for file in torrent.files), *torrent.elsewhere]:
            found[names.nfc(path)].add(torrent.hash)
    for entry in title.entries:
        for torrent in entry.torrents:
            if torrent.progress == 1:
                continue
            # It can be in the folder for unfinished torrents, so only what is below that is compared
            files = {names.nfc(file) for file in torrent.files}
            for path in (path for file in entry.files for path in names.spellings(file.record.path)):
                if any(path[n + 1 :] in files for n, letter in enumerate(path) if letter == "/"):
                    found[path].add(torrent.hash)
    return found


def _leads_to_download(file: TitleFile) -> bool:
    target = file.record.target
    return target is not None and any(
        other.place == "downloads" and _inside(other.record.path, target) for other in file.title.files
    )


def sizes(files: Iterable[TitleFile]) -> Sizes:
    """Counts each file once, however many names it has."""
    library: dict[FileKey, int] = {}
    downloads: dict[FileKey, int] = {}
    linked: set[FileKey] = set()
    copies: set[FileKey] = set()
    for file in files:
        if file.record.is_symlink:
            continue
        (library if file.place == "library" else downloads)[file.record.key] = file.record.size
        if file.state == "linked":
            linked.add(file.record.key)
        elif file.state == "copy":
            copies.add(file.record.key)
    return Sizes(
        library_only=sum(size for key, size in library.items() if key not in linked),
        linked=sum(size for key, size in (library | downloads).items() if key in linked),
        downloads_only=sum(size for key, size in downloads.items() if key not in linked),
        duplicate=sum(size for key, size in downloads.items() if key in copies and key not in linked),
    )


def _summarize(title: Title) -> None:
    title.has_videos = any(file.main for file in title.files)
    title.sizes = sizes(title.files)
    title.location = location(title)
    title.watch = watch(title)


def _kind_from_labels(labels: Iterable[str]) -> Kind | None:
    """A label or the name of a container, such as "tv-sonarr"."""
    words = {word for label in labels for word in re.split(r"[^a-z0-9]+", label.lower())}
    if words & {"sonarr", "tv", "series", "shows"}:
        return "tv"
    if words & {"radarr", "movies", "movie", "films", "film"}:
        return "movie"
    if words & OTHER_LABELS:
        return "other"
    return None


def _first_below(path: str, root: Root) -> str:
    return f"{root.path}/{(root.parts(path) or [''])[0]}"


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "/")


def _id(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8", "surrogatepass")).hexdigest()[:16]
