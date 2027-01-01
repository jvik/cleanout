"""Works out exactly what a delete would do, and what the person should know before doing it.

`make_plan` only looks at its arguments, which come from the disk and Transmission right before, see `state`. The one
exception is a torrent outside our folders with a name of ours: it asks the disk if the files are there.
"""

import os
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from . import text
from .config import Config
from .library import COPY_MIN_SIZE, Catalog, Entry, Title, TitleFile, TitleRequest, seeded, why_not_clean
from .models import ArrTitle, FileKey, FileRecord, Torrent
from .names import fold, nfc, spellings, top_of
from .scanner import Listing
from .views import goal_met

type Place = Literal["library", "downloads", "torrents", "arr"]
type Seasons = frozenset[int] | None  # None: the whole title

PLACES: tuple[Place, ...] = ("library", "downloads", "torrents", "arr")
# More messages of the same kind than this become one
MOST_ALIKE = 4


@dataclass(frozen=True, slots=True)
class Item:
    title: Title
    seasons: Seasons
    keep: Title | None = None  # Then this is an extra folder that goes, and that one has the same files and stays

    def covers(self, season: int | None) -> bool:
        return self.seasons is None or season in self.seasons

    @property
    def label(self) -> str:
        if self.keep:
            return f"extra folder of {self.title.label}"
        if self.seasons is None:
            return self.title.label
        word = "season" if len(self.seasons) == 1 else "seasons"
        return f"{self.title.label}, {word} {text.numbers(sorted(self.seasons))}"


@dataclass(frozen=True, slots=True)
class Services:
    """Which services can't do their part now, and why. Not in `down` and not in `off` means that it works."""

    off: frozenset[str] = frozenset()
    down: dict[str, str] = field(default_factory=dict)
    torrents_known: bool = True  # False if Transmission has never answered, so that we don't even have an old answer
    lost_torrents: int = 0  # How many Transmission had, when it has none at all now


@dataclass(frozen=True, slots=True)
class PlannedFile:
    record: FileRecord
    place: Literal["library", "downloads"]
    frees: bool
    # Torrents that must be gone first. If one isn't, the file stays
    needs: frozenset[str]
    entry_path: str | None
    symlinks: tuple[str, ...] = ()  # Those in the plan that lead here. They go first, and if one stays, so does this
    stays: tuple[str, ...] = ()  # The other names that the file keeps. Without them, this would be the last one
    copies: tuple[FileRecord, ...] = ()  # The same film or episode as a file of its own, which stays


@dataclass(frozen=True, slots=True)
class ArrAction:
    title: ArrTitle
    seasons: list[int] | None  # None: remove it


@dataclass(slots=True)
class Plan:
    """What can be carried out. `view` is what the person sees and agrees to."""

    titles: list[str] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    files: list[PlannedFile] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)  # The deepest first
    torrents: list[Torrent] = field(default_factory=list)
    arr: list[ArrAction] = field(default_factory=list)
    rescan: list[tuple[str, str]] = field(default_factory=list)  # Plex's section, and our folder
    blockers: list[str] = field(default_factory=list)
    roots: dict[str, FileKey] = field(default_factory=dict)  # Which folder each configured folder was
    warnings: dict[tuple[str, str | None], str] = field(default_factory=dict)  # By code and title. Also dangers
    view: dict[str, Any] = field(default_factory=dict)

    def difference(self, other: Plan) -> str | None:
        """What `other` would do that this one wouldn't, or the other way around, for people. Also what would be lost
        that was to stay, and what nobody has been warned about.

        What a torrent has uploaded in the meantime isn't a difference."""
        mine, theirs = ({file.record.path: file for file in plan.files} for plan in (self, other))
        for path in sorted(mine.keys() | theirs.keys()):
            if path not in mine:
                return f"{text.quote(path)} would be deleted too."
            if path not in theirs:
                return f"{text.quote(path)} wouldn't be deleted any more."
            old, new = mine[path], theirs[path]
            if (old.record.key, old.record.target, old.place) != (new.record.key, new.record.target, new.place):
                return f"{text.quote(path)} is another file now."
            if (old.record.size, old.record.mtime) != (new.record.size, new.record.mtime):
                is_growing = any(torrent.progress < 1 for torrent in other.torrents if torrent.hash in new.needs)
                advice = " It is still downloading. Pause its torrent in Transmission first." if is_growing else ""
                return f"{text.quote(path)} has changed.{advice}"
            left = {*new.stays, *(copy.path for copy in new.copies)}
            if gone := {*old.stays, *(copy.path for copy in old.copies)} - left:
                return f"{text.quote(min(gone))} was to stay, but it is gone or something else now."
            if old.frees != new.frees:
                return f"Deleting {text.quote(path)} would free {'more' if new.frees else 'less'} than it said."
        if {t.hash for t in self.torrents} != {t.hash for t in other.torrents}:
            return "Other torrents would be removed."
        arr = [[(a.title.app, a.title.id, a.seasons) for a in plan.arr] for plan in (self, other)]
        if arr[0] != arr[1]:
            return "Something else would be done in Radarr or Sonarr."
        if self.folders != other.folders:
            return "Other folders would be deleted."
        shared = [[(s["download_path"], s["titles"]) for s in plan.view["shared"]] for plan in (self, other)]
        if shared[0] != shared[1]:
            return "Something is shared with other titles."
        # Not by what they say, where a number of days can have gone up
        return next((said for about, said in other.warnings.items() if about not in self.warnings), None)


@dataclass(slots=True)
class _Draft:
    """What choosing some places leads to."""

    library: dict[str, tuple[Title, Seasons]] = field(default_factory=dict)
    symlinks: dict[str, TitleFile] = field(default_factory=dict)  # In the library, and would lead nowhere. By path
    entries: dict[str, Entry] = field(default_factory=dict)
    torrents: dict[str, Torrent] = field(default_factory=dict)
    files: dict[str, tuple[FileRecord, Literal["library", "downloads"]]] = field(default_factory=dict)
    forced: dict[Place, str] = field(default_factory=dict)
    dangling: list[FileRecord] = field(default_factory=list)
    freed: dict[FileKey, int] = field(default_factory=dict)

    def library_titles(self) -> list[Title]:
        """Those that lose something in the library."""
        found = {title.id: title for title, _ in self.library.values()}
        return list((found | {file.title.id: file.title for file in self.symlinks.values()}).values())


@dataclass(slots=True)
class _Shared:
    """A download, or what a torrent seeds straight from the library, that others than the selected use too."""

    path: str
    name: str
    in_library: bool
    item: Item
    records: dict[str, FileRecord] = field(default_factory=dict)  # By path
    torrents: list[Torrent] = field(default_factory=list)
    others: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Note:
    """One thing to say about one title. `single` and `several` get the names and the bytes."""

    code: str
    level: Literal["info", "warning", "danger"]
    title: Title | None
    name: str
    size: int
    single: str
    several: str


def make_plan(
    config: Config,
    catalog: Catalog,
    listing: Listing,
    items: Sequence[Item],
    places: Iterable[Place],
    include_shared: bool,
    services: Services,
) -> Plan:
    return _Planner(config, catalog, listing, items, set(places), include_shared, services).plan()


class _Planner:
    def __init__(
        self,
        config: Config,
        catalog: Catalog,
        listing: Listing,
        items: Sequence[Item],
        places: set[Place],
        include_shared: bool,
        services: Services,
    ) -> None:
        self.config = config
        self.catalog = catalog
        self.listing = listing
        self.items = {item.title.id: item for item in items}
        by_row: dict[str, list[Item]] = defaultdict(list)
        for item in self.items.values():
            by_row[item.title.shown.id].append(item)
        self.groups = list(by_row.values())  # The folders of each title together
        # Extra folders, and nothing else
        self.kept = {item.keep.id: item.keep for item in items if item.keep}
        self.places = places
        self.include_shared = include_shared
        self.services = services
        self.notes: list[_Note] = []
        self.blockers: list[str] = []

        # What is in the ignored folders, by the title or download that it goes with if that goes as a whole
        self.ignored: dict[str, list[FileRecord]] = defaultdict(list)
        self.ignored_names: dict[FileKey, list[FileRecord]] = defaultdict(list)
        tops = {item.title.path for item in items} | {e.path for item in items for e in item.title.entries}
        for record in listing.ignored_files:
            if top := top_of(record.path, tops):
                self.ignored[top].append(record)
                if not record.is_symlink:
                    self.ignored_names[record.key].append(record)

        self.seeding: dict[str, list[Title]] = defaultdict(list)  # Who each torrent seeds straight from the library
        for title in catalog.titles.values():
            for torrent in title.library_torrents:
                self.seeding[torrent.hash].append(title)

        self.shared: dict[str, _Shared] = {}
        # What may be deleted or removed
        self.entries: dict[str, Entry] = {}
        self.library_torrents: dict[str, Torrent] = {}
        self.held: set[str] = set()  # Files in the library that stay, because a torrent that stays seeds them
        for item in items:
            # The folder that stays has the same files, so the downloads go on as before
            if not item.keep:
                self._sort_downloads(item)
            self._sort_library_torrents(item)

    # ---- What belongs to what ----

    def _sort_downloads(self, item: Item) -> None:
        for entry in item.title.entries:
            if item.seasons is not None and not any(
                f.title is item.title and f.season in item.seasons for f in entry.files
            ):
                continue
            # A torrent that is in several places ties them together, since it is removed as a whole
            tied = [file for torrent in entry.torrents for file in self._used_by(torrent)]
            if others := self._others([*entry.files, *tied]):
                records = {record.path: record for record in entry.records}
                self.shared[entry.path] = _Shared(
                    entry.path, entry.name, False, item, records, list(entry.torrents), others
                )
                if not self.include_shared:
                    continue
            self.entries[entry.path] = entry

    def _sort_library_torrents(self, item: Item) -> None:
        title = item.title
        for torrent in title.library_torrents:
            files = [file for file in seeded(torrent, title) if self._selected(file)]
            if not files:
                continue
            if others := self._others(self._used_by(torrent)):
                shared = self.shared.setdefault(title.path, _Shared(title.path, item.label, True, item))
                shared.records |= {file.record.path: file.record for file in files}
                shared.torrents.append(torrent)
                shared.others = list(dict.fromkeys([*shared.others, *others]))
                if not self.include_shared:
                    self.held |= shared.records.keys()
                    continue
            self.library_torrents[torrent.hash] = torrent

    def _used_by(self, torrent: Torrent) -> list[TitleFile]:
        files = [file for entry in self.catalog.entries_of.get(torrent.hash, ()) for file in entry.files]
        return files + [f for title in self.seeding.get(torrent.hash, ()) for f in seeded(torrent, title)]

    def _selected(self, file: TitleFile) -> bool:
        item = self.items.get(file.title.id)
        return item is not None and item.covers(file.season)

    def _others(self, files: Iterable[TitleFile]) -> list[str]:
        """Who else has some files: titles and seasons that aren't selected."""
        found: dict[str, tuple[Title, set[int]]] = {}
        for file in files:
            if self._selected(file) or not file.matters:
                continue
            # A poster in the top folder belongs to no season, and so to nobody in particular
            if file.title.id in self.items and file.season is None and not (file.main or file.is_big):
                continue
            _, seasons = found.setdefault(file.title.shown.id, (file.title, set()))
            if file.season is not None:
                seasons.add(file.season)
        names = []
        for title, seasons in found.values():
            whole = title.id not in self.items or not seasons
            names.append(Item(title, None if whole else frozenset(seasons)).label)
        return names

    def _library_files(self, title: Title, seasons: Seasons) -> list[TitleFile]:
        item = Item(title, seasons)
        return [f for f in title.library_files if item.covers(f.season) and f.record.path not in self.held]

    def _is_whole(self, title: Title, seasons: Seasons) -> bool:
        """Whether the folder in the library goes too, with the ignored folders in it."""
        # The path of a title that is only in the downloads is that of a download, which isn't the library's to delete
        if title.library is None or seasons is not None:
            return False
        return not any(file.record.path in self.held for file in title.library_files)

    def _names(self, key: FileKey) -> list[FileRecord]:
        return [*self.catalog.names.get(key, ()), *self.ignored_names.get(key, ())]

    # ---- What a choice leads to ----

    def _draft(self, places: set[Place]) -> _Draft:
        draft = _Draft()
        if "library" in places:
            draft.library = {item.title.id: (item.title, item.seasons) for item in self.items.values()}
        if "downloads" in places:
            draft.entries = dict(self.entries)
        self._collect(draft)
        # Forcing one place can leave a symlink in the other one dangling
        while self._force_symlinks(draft):
            self._collect(draft)

        self._force_torrents(draft)
        if "torrents" in places:
            for entry in self.entries.values():
                draft.torrents |= {t.hash: t for t in entry.torrents}
            draft.torrents |= self.library_torrents
        draft.freed = self._freed(draft)
        return draft

    def _collect(self, draft: _Draft) -> None:
        for title, seasons in draft.library.values():
            for record in self._library_records(title, seasons):
                draft.files[record.path] = (record, "library")
        for path, file in draft.symlinks.items():
            draft.files[path] = (file.record, "library")
        for entry in draft.entries.values():
            for record in self._download_records(entry):
                draft.files[record.path] = (record, "downloads")

    def _library_records(self, title: Title, seasons: Seasons) -> list[FileRecord]:
        records = [file.record for file in self._library_files(title, seasons)]
        return records + (self.ignored.get(title.path, []) if self._is_whole(title, seasons) else [])

    def _download_records(self, entry: Entry) -> list[FileRecord]:
        return entry.records + self.ignored.get(entry.path, [])

    def _force_symlinks(self, draft: _Draft) -> bool:
        """Takes the symlinks that would lose something with them. Returns whether anything was added."""
        gone = self._gone(draft)
        added = False
        draft.dangling = []
        for symlink in self.catalog.symlinks:
            if symlink.broken or symlink.path in draft.files:
                continue
            if symlink.target not in gone and not any(path in draft.files for path in symlink.via):
                continue
            files = self.catalog.file_of.get(symlink.path, [])
            # Every title that it belongs to must be selected, or else it isn't ours to take
            if not files or symlink.path in self.held or not all(self._selected(file) for file in files):
                draft.dangling.append(symlink)
                continue
            for file in files:
                if file.entry is None:
                    # Only the symlink. Nobody has chosen to delete the rest of the library folder
                    draft.symlinks[symlink.path] = file
                    draft.forced.setdefault(
                        "library", f"In the library, {text.quote(file.title.label)} has a symlink to the download."
                    )
                    added = True
                elif file.entry.path in self.entries:
                    draft.entries[file.entry.path] = file.entry
                    draft.forced.setdefault(
                        "downloads",
                        f"The download {text.quote(file.entry.name)} has a symlink to the file in the library.",
                    )
                    added = True
                else:
                    draft.dangling.append(symlink)
                    break
        return added

    def _gone(self, draft: _Draft) -> set[str]:
        """What a symlink can't lead to without losing something: the files that go, and the folders around them."""
        tops = self._whole_folders(draft)
        folders = [*self.listing.folders, *self.listing.ignored_folders]
        gone = set(draft.files) | {folder for folder in folders if top_of(folder, tops)}
        level = gone
        while level:
            # A symlink to all the films doesn't belong to one of them
            level = {path.rpartition("/")[0] for path in level} - gone
            level = {path for path in level if nfc(path) not in self.catalog.common}
            gone |= level
        return gone

    def _whole_folders(self, draft: _Draft) -> set[str]:
        whole = {title.path for title, seasons in draft.library.values() if self._is_whole(title, seasons)}
        return whole | set(draft.entries)

    def _force_torrents(self, draft: _Draft) -> None:
        for entry in draft.entries.values():
            for torrent in entry.torrents:
                draft.torrents[torrent.hash] = torrent
                draft.forced.setdefault(
                    "torrents", "A torrent whose files are gone is an error forever, so it is removed too."
                )
        for title in draft.library_titles():
            for torrent in title.library_torrents:
                if torrent.hash not in self.library_torrents:
                    continue
                if any(file.record.path in draft.files for file in seeded(torrent, title)):
                    draft.torrents[torrent.hash] = torrent
                    draft.forced.setdefault(
                        "torrents", f"{text.quote(torrent.name)} seeds straight from the library, so it is removed too."
                    )

    def _freed(self, draft: _Draft) -> dict[FileKey, int]:
        planned: dict[FileKey, list[FileRecord]] = defaultdict(list)
        for record, _ in draft.files.values():
            if not record.is_symlink:
                planned[record.key].append(record)
        return {key: records[0].size for key, records in planned.items() if len(records) >= self._links(key)}

    def _links(self, key: FileKey) -> int:
        # Over SMB, each name can say something else about the same file, and often too little
        names = self._names(key)
        return max(len(names), *(record.nlink for record in names))

    # ---- The plan ----

    def plan(self) -> Plan:
        draft = self._draft(self.places)
        alone: dict[Place, int] = dict.fromkeys(PLACES, 0)  # The other two don't delete files
        alone["library"] = sum(self._draft({"library"}).freed.values())
        alone["downloads"] = sum(self._draft({"downloads"}).freed.values())
        arr = self._arr()
        if self.kept:
            self._explain_cleanup(draft)
        else:
            self._explain_links(draft)
            self._explain_torrents(draft)
            self._explain_shared(draft)
            self._explain_arr(draft)
        self._explain_rest(draft)
        if not self.kept:
            self._explain_requests(draft)
        places = self._places(draft, alone, arr)
        self._block(draft, places)

        plan = Plan(
            titles=[group[0].label for group in self.groups],
            places=[place for place in PLACES if places[place]["selected"]],
            files=self._planned_files(draft),
            folders=self._folders(draft),
            torrents=sorted(draft.torrents.values(), key=lambda t: (t.name, t.hash)),
            arr=arr if "arr" in self.places else [],
            rescan=self._rescan(draft),
            blockers=self.blockers,
            roots=self.listing.roots,
            warnings={(n.code, n.title.id if n.title else None): n.single for n in self.notes if n.level != "info"},
        )
        plan.view = {
            "title_count": len(self.items),
            "places": places,
            "freed_bytes": sum(draft.freed.values()),
            "files": [
                {
                    "path": file.record.path,
                    "size": 0 if file.record.is_symlink else file.record.size,
                    "place": file.place,
                    "frees": file.frees,
                    "symlink": file.record.is_symlink,
                }
                for file in plan.files
            ],
            "folders": plan.folders,
            "torrents": [self._torrent_view(torrent) for torrent in plan.torrents],
            "shared": [
                {
                    "download_path": shared.path,
                    "size": _size(shared.records.values()),
                    "torrents": [self._torrent_view(torrent) for torrent in shared.torrents],
                    "titles": shared.others,
                    "included": self.include_shared,
                }
                for shared in self.shared.values()
            ],
            "arr": [
                {
                    "app": action.title.app,
                    "title": action.title.name,
                    "year": action.title.year,
                    "action": "remove" if action.seasons is None else "unmonitor",
                    "seasons": action.seasons,
                }
                for action in plan.arr
            ],
            "messages": self._messages(),
            "blockers": self.blockers,
        }
        return plan

    def _torrent_view(self, torrent: Torrent) -> dict[str, Any]:
        return {
            "hash": torrent.hash,
            "name": torrent.name,
            "ratio": torrent.ratio,
            "seeding_seconds": torrent.seeding_seconds,
            "goal_met": goal_met(self.config, torrent),
            "state": torrent.state,
        }

    def _planned_files(self, draft: _Draft) -> list[PlannedFile]:
        """With what must be true right before each of them goes."""
        torrents: dict[str, list[Torrent]] = defaultdict(list)
        entry_of: dict[str, str] = {}
        for entry in draft.entries.values():
            for record in self._download_records(entry):
                entry_of[record.path] = entry.path
                torrents[record.path] += entry.torrents
        for title in draft.library_titles():
            for torrent in title.library_torrents:
                for file in seeded(torrent, title):
                    torrents[file.record.path].append(torrent)
        symlinks = self._leading_to(draft)
        copies = self._copies(draft)
        planned = []
        for path, (record, place) in sorted(draft.files.items()):
            frees = record.key in draft.freed
            stays = []
            if not frees and not record.is_symlink:
                stays = [name.path for name in self._names(record.key) if name.path not in draft.files]
                # A name in the downloads is no help if the folder that was to stay is gone
                stays = [path for path in stays if self._is_kept(path)] or stays
            planned.append(
                PlannedFile(
                    record,
                    place,
                    frees,
                    frozenset(torrent.hash for torrent in torrents[path]),
                    entry_of.get(path),
                    tuple(symlinks[path]),
                    tuple(stays),
                    tuple(copies[path]),
                )
            )
        return planned

    def _is_kept(self, path: str) -> bool:
        """Whether it is in the folder that stays when the extra ones go."""
        return any(f.place == "library" and f.title.id in self.kept for f in self.catalog.file_of.get(path, ()))

    def _copies(self, draft: _Draft) -> dict[str, list[FileRecord]]:
        """What stays of the films and episodes that are both in the library and the downloads, as two files."""

        def about(file: TitleFile) -> tuple[object, ...]:
            return file.title.id, file.record.size, file.season, file.episodes

        downloads: dict[tuple[object, ...], list[FileRecord]] = defaultdict(list)
        library: dict[tuple[object, ...], list[FileRecord]] = defaultdict(list)
        mine = [file for path in draft.files for file in self.catalog.file_of.get(path, ())]
        for title in {file.title.id: file.title for file in mine}.values():
            for file in title.files:
                if file.record.path in draft.files or file.record.is_symlink:
                    continue
                if file.state == "copy":
                    downloads[about(file)].append(file.record)
                elif file.place == "library" and file.main:
                    library[about(file)].append(file.record)
        found: dict[str, list[FileRecord]] = defaultdict(list)
        for file in mine:
            if file.state == "copy":
                found[file.record.path] += library.get(about(file), [])
            elif file.place == "library" and file.main:
                found[file.record.path] += downloads.get(about(file), [])
        return found

    def _leading_to(self, draft: _Draft) -> dict[str, list[str]]:
        """The symlinks in the plan that lead to each file in the plan, and so go before it."""
        found: dict[str, list[str]] = defaultdict(list)
        by_target: dict[str, list[str]] = defaultdict(list)
        for record, _ in draft.files.values():
            if record.target and not record.broken:
                by_target[record.target].append(record.path)
                for path in record.via:
                    found[path].append(record.path)
        for path in draft.files:
            at = path
            while at and nfc(at) not in self.catalog.common:
                found[path] += by_target.get(at, ())
                at = at.rpartition("/")[0]
        # Symlinks inside the folders that they lead to would wait for themselves, or for each other
        done: set[str] = set()

        def break_circles(path: str, waiting: frozenset[str]) -> None:
            waiting |= {path}
            found[path] = [symlink for symlink in found[path] if symlink not in waiting]
            for symlink in found[path]:
                if symlink not in done:
                    break_circles(symlink, waiting)
            done.add(path)

        for path in draft.files:
            if path not in done:
                break_circles(path, frozenset())
        return found

    def _folders(self, draft: _Draft) -> list[str]:
        """The folders that are empty once the files are gone, the deepest first. Nothing that stays is in any of them,
        so the person sees only folders that really go."""
        tops = self._whole_folders(draft)
        every = [*self.listing.folders, *self.listing.ignored_folders]
        going = {folder for folder in every if top_of(folder, tops)} | self._losing(draft)
        files = [record.path for record in [*self.listing.files, *self.listing.ignored_files]]
        staying = {path for path in files if path not in draft.files} | set(self.listing.excluded)
        staying |= {path for path in [*every, *self.listing.ignored] if path not in going}
        protected = self._protected()
        staying |= {path for path in going if nfc(path) in protected}
        while staying:
            going -= staying
            staying = {path.rpartition("/")[0] for path in staying} & going
        return sorted(going, key=lambda path: (-path.count("/"), path))

    def _losing(self, draft: _Draft) -> set[str]:
        """The folders in the library around the files that go, up to the title's own."""
        found = set()
        for title in draft.library_titles():
            for file in title.library_files:
                folder = file.record.path.rpartition("/")[0]
                while file.record.path in draft.files and folder.startswith(title.path):
                    found.add(folder)
                    folder = folder.rpartition("/")[0]
        return found

    def _protected(self) -> set[str]:
        protected = {nfc(root.path) for root in self.config.roots} | set(self.catalog.containers)
        return protected | {nfc(path) for root in self.config.roots for path in root.containers | root.exclude}

    def _rescan(self, draft: _Draft) -> list[tuple[str, str]]:
        found = []
        # The folder that stays goes first, so that Plex has found it before it misses the other one
        for title in [*self.kept.values(), *draft.library_titles()]:
            if not title.library:
                continue
            # A loose file has no folder of its own
            is_loose = any(f.record.path == title.path and not f.record.to_folder for f in title.library_files)
            folder = title.library.path if is_loose else title.path
            for section in self.catalog.plex_sections:
                if any(nfc(folder + "/").startswith(nfc(own + "/")) for own in section.folders):
                    found.append((section.key, folder))
                    break
        return list(dict.fromkeys(found))

    def _arr(self) -> list[ArrAction]:
        actions = []
        for item in self.items.values():
            if item.title.arr is None:
                continue
            if item.seasons is None:
                actions.append(ArrAction(item.title.arr, None))
            elif item.title.arr.app == "sonarr":
                actions.append(ArrAction(item.title.arr, sorted(item.seasons)))
        return actions

    def _places(self, draft: _Draft, alone: dict[Place, int], arr: list[ArrAction]) -> dict[Place, dict[str, Any]]:
        library = [r for item in self.items.values() for r in self._library_records(item.title, item.seasons)]
        downloads = [record for entry in self.entries.values() for record in self._download_records(entry)]
        torrents = {t.hash: t for entry in self.entries.values() for t in entry.torrents} | self.library_torrents
        transmission = self.services.down.get("transmission")

        reasons: dict[Place, str | None] = dict.fromkeys(PLACES)
        if not library:
            reasons["library"] = (
                "A torrent seeds it straight from the library, and is shared with something that isn't selected."
                if self.held
                else "Nothing in the library."
            )
        if transmission:
            reasons["downloads"] = f"{transmission} Without it, nobody knows what is being seeded."
            reasons["torrents"] = transmission
        else:
            kept = bool(self.shared) and not self.include_shared
            if not downloads:
                reasons["downloads"] = (
                    "The download is shared with something that isn't selected."
                    if kept and any(not shared.in_library for shared in self.shared.values())
                    else "Nothing in the downloads."
                )
            if "transmission" in self.services.off:
                reasons["torrents"] = "Transmission isn't set up."
            elif not torrents:
                reasons["torrents"] = (
                    "The torrent is shared with something that isn't selected." if kept else "No torrents."
                )
        apps = {action.title.app for action in arr}
        down = [message for app, message in self.services.down.items() if app in apps]
        if down:
            reasons["arr"] = " ".join(down)
        elif not arr:
            both_off = {"radarr", "sonarr"} <= self.services.off
            reasons["arr"] = "Radarr and Sonarr aren't set up." if both_off else "Not in Radarr or Sonarr."

        if "library" not in self.places and draft.symlinks:
            library = [file.record for file in draft.symlinks.values()]
        counts: dict[Place, tuple[int, int]] = {
            "library": (len(library), _size(library)),
            "downloads": (len(downloads), _size(downloads)),
            "torrents": (len(torrents), sum(torrent.size for torrent in torrents.values())),
            "arr": (len(arr), 0),
        }
        # What is chosen but can't be done now stays chosen, and blocks the plan instead of being left out quietly
        can_block = {
            "downloads": bool(transmission),
            "torrents": bool(transmission),
            "arr": bool(down),
            "library": False,
        }
        result: dict[Place, dict[str, Any]] = {}
        for place in PLACES:
            forced = place in draft.forced and place not in self.places
            chosen = place in self.places or forced
            count, size = counts[place]
            result[place] = {
                "available": reasons[place] is None,
                "selected": chosen and (count > 0 or can_block[place]),
                "forced": forced,
                "reason": draft.forced[place] if forced and not can_block[place] else reasons[place],
                "count": count,
                "bytes": size,
                "frees_alone": alone[place],
            }
        return result

    def _block(self, draft: _Draft, places: dict[Place, dict[str, Any]]) -> None:
        transmission = self.services.down.get("transmission")
        if transmission and (self.places & {"downloads", "torrents"} or draft.entries):
            self.blockers.append(f"{transmission} Downloads and torrents can't be deleted until it answers.")
        elif transmission and draft.torrents:
            names = text.names([torrent.name for torrent in draft.torrents.values()])
            self.blockers.append(
                f"{transmission} The last time it did, {names} was seeded straight from the library, so that can't be "
                "deleted until it answers."
            )
        elif transmission and not self.services.torrents_known and draft.files:
            self.blockers.append(
                f"{transmission} Cleanout has never had an answer from it, so nobody knows if it seeds these files."
            )
        if "arr" in self.places and not places["arr"]["available"] and places["arr"]["count"]:
            self.blockers.append(str(places["arr"]["reason"]))
        for symlink in draft.dangling[:MOST_ALIKE]:
            files = self.catalog.file_of.get(symlink.path, [])
            others = [file.title.label for file in files if not self._selected(file)]
            if self.kept:
                advice = "It would lead nowhere."
            elif others or not files:
                advice = f"It belongs to {text.quote(others[0]) if others else 'something else'}, so select that too."
            else:
                advice = "It has to stay, because something that is shared with others uses it."
            self.blockers.append(
                f"{text.quote(symlink.path)} is a symlink to something that would be deleted. {advice}"
            )
        if self.kept:
            problems = [why_not_clean(group[0].title.shown) for group in self.groups]
            self.blockers += [problem for problem in problems if problem]
        self._block_used(draft)
        self._block_strays(draft)
        if not self.places:
            self.blockers.append("Choose at least one place to delete from.")
        elif (
            not self.blockers and not draft.files and not draft.torrents and not ("arr" in self.places and self._arr())
        ):
            self.blockers.append("There is nothing to delete in the places you chose.")

    def _block_used(self, draft: _Draft) -> None:
        """Whatever the plan has missed on the way here, no torrent that stays may lose a file."""
        by_name: dict[str, str] = {}
        by_fold: dict[str, str] = {}
        for path in draft.files:
            by_name |= dict.fromkeys(spellings(path), path)
            by_fold |= {fold(name): path for name in spellings(path)}
        for torrent in self.catalog.torrents.torrents:
            if torrent.hash in draft.torrents or not by_name:
                continue
            for path in sorted(torrent.paths(self.catalog.torrents.incomplete_folder)):
                if mine := by_name.get(nfc(path)):
                    self.blockers.append(
                        f"{text.quote(mine)} is used by the torrent {text.quote(torrent.name)}, which would stay."
                    )
                    return
                if (mine := by_fold.get(fold(path))) and not self._is_known(path):
                    self.blockers.append(
                        f"The torrent {text.quote(torrent.name)} uses {text.quote(path)}. That may be "
                        f"{text.quote(mine)}, since only upper and lower case differ. Correct it in Transmission or in "
                        "`path_map`."
                    )
                    return

    def _is_known(self, path: str) -> bool:
        """Whether there is a file with this name, with upper and lower case as they are written here."""
        return any(nfc(r.path) == nfc(path) for records in self.catalog.names.values() for r in records)

    def _block_strays(self, draft: _Draft) -> None:
        """A wrong path_map makes it look as if no torrent uses the files."""
        ours = {nfc(entry.name): entry.name for entry in draft.entries.values()}
        names = [title.path.rpartition("/")[2] for title in draft.library_titles()]
        # Every film can have a poster.jpg, so only what says something
        names += [
            path.rpartition("/")[2]
            for path in draft.files
            if any(file.main or file.size >= COPY_MIN_SIZE for file in self.catalog.file_of.get(path, ()))
        ]
        ours |= {spelling: name for name in names for spelling in spellings(name)}
        for torrent in self.catalog.stray:
            theirs = {nfc(part) for file in torrent.files for part in file.split("/")}
            # There are many films called movie.mkv, and music has the names of films
            if theirs & ours.keys() and self._is_elsewhere(torrent):
                continue
            for name in sorted(theirs & ours.keys()):
                self.blockers.append(
                    f"{text.quote(ours[name])} seems to belong to the torrent {text.quote(torrent.name)}, but "
                    f"Transmission says that its files are in {torrent.folder}, and that doesn't fit with the disk. "
                    "Check `path_map` for Transmission in the configuration."
                )
                return

    def _is_elsewhere(self, torrent: Torrent) -> bool:
        """Whether its files are on our disk where Transmission says. Then the path is right, and they aren't ours."""
        found = False
        for file in torrent.files:
            try:
                status = os.stat(f"{torrent.folder}/{file}")
            except FileNotFoundError, NotADirectoryError:
                # A finished torrent has all of its files. One that is there can be a leftover with the same name
                if torrent.progress == 1:
                    return False
                continue
            except OSError:
                return False
            # Unless the same folder is mounted in two places. A hard link is another name, which stays when ours goes
            ours = self.catalog.names.get((status.st_dev, status.st_ino), ())
            if ours and status.st_nlink <= len(ours):
                return False
            found = True
        return found

    # ---- What the person should know ----

    def _note(
        self,
        code: str,
        level: Literal["info", "warning", "danger"],
        item: Item | None,
        size: int,
        single: str,
        several: str,
    ) -> None:
        # What is said about an extra folder is about the title that stays
        name = (item.keep or item).label if item else ""
        self.notes.append(_Note(code, level, item.title if item else None, name, size, single, several))

    def _explain_links(self, draft: _Draft) -> None:
        """Why something that is deleted frees less than its size. Nothing else here is as easy to misunderstand."""
        for group in self.groups:
            item = group[0]
            own: dict[FileKey, FileRecord] = {}
            for file in [file for one in group for file in one.title.files]:
                if file.record.path in draft.files and item.covers(file.season) and not file.record.is_symlink:
                    own[file.record.key] = file.record
            total = sum(record.size for record in own.values())
            remains: dict[str, int] = defaultdict(int)
            others: dict[str, None] = {}
            for key, record in own.items():
                if key in draft.freed or not record.size:
                    continue
                for reason, other in self._why_not(item, key, draft):
                    remains[reason] += record.size
                    if other:
                        others[other] = None
            for reason, size in remains.items():
                self._explain_remaining(item, reason, size, total, list(others))

    def _why_not(self, item: Item, key: FileKey, draft: _Draft) -> set[tuple[str, str | None]]:
        names = self._names(key)
        found: set[tuple[str, str | None]] = set()
        if self._links(key) > len(names):
            found.add(("outside", None))
        for name in names:
            if name.path in draft.files:
                continue
            if name.path in self.held:
                found.add(("shared", None))
                continue
            files = self.catalog.file_of.get(name.path, [])
            mine = next((f for f in files if f.title.shown is item.title.shown), None)
            if mine is None:
                found.add(("other", self._whereabouts(files[0].title) if files else None))
            elif mine.place == "library":
                found.add(("library", None))
            else:
                is_shared = mine.entry is not None and mine.entry.path in self.shared and not self.include_shared
                found.add(("shared" if is_shared else "downloads", None))
        # "Choose the downloads too" is only good advice if that is all there is to it
        fixable = {reason for reason in found if reason[0] in ("library", "downloads")}
        return found - fixable or fixable

    @staticmethod
    def _whereabouts(title: Title) -> str:
        """The same film in two libraries has the same name, so say where it is too."""
        return f"{text.quote(title.label)} in {title.library.name if title.library else 'the downloads'}"

    def _explain_remaining(self, item: Item, reason: str, size: int, total: int, others: list[str]) -> None:
        name = text.quote(item.label)
        other = " and ".join(others[:3]) or "something else"
        amount = text.size(size)
        frees = "frees nothing" if size == total else f"frees only {text.size(total - size)} of {text.size(total)}"
        if reason == "downloads":
            self._note(
                "linked_download_stays", "warning", item, size,
                f"{name}: the library and the download are the same file, so deleting it from the library alone "
                f"{frees}. Choose the downloads too to free {amount} more.",
                "{names}: the library and the downloads are the same files, so deleting from the library alone leaves "
                "{size} on the disk. Choose the downloads too to free it.",
            )  # fmt: skip
        elif reason == "library":
            self._note(
                "linked_library_stays", "warning", item, size,
                f"{name}: the download and the library are the same file, so deleting the download alone {frees}. "
                f"Choose the library too to free {amount} more.",
                "{names}: the downloads and the library are the same files, so deleting the downloads alone leaves "
                "{size} on the disk. Choose the library too to free it.",
            )  # fmt: skip
        elif reason == "shared":
            self._note(
                "linked_shared_stays", "warning", item, size,
                f"{name}: {amount} stays on the disk, because something shared that is kept has the same file.",
                "{names}: {size} stays on the disk, because shared things that are kept have the same files.",
            )  # fmt: skip
        elif reason == "other":
            self._note(
                "linked_other_title", "warning", item, size,
                f"{name}: {amount} stays on the disk, because {other} has the same file.",
                "{names}: {size} stays on the disk, because other titles have the same files.",
            )  # fmt: skip
        else:
            self._note(
                "linked_outside", "warning", item, size,
                f"{name}: {amount} stays on the disk, because the file has another name outside the folders that "
                "Cleanout looks in.",
                "{names}: {size} stays on the disk, because the files have other names outside the folders that "
                "Cleanout looks in.",
            )  # fmt: skip

    def _explain_torrents(self, draft: _Draft) -> None:
        goal = f"The goal is a ratio of {self.config.min_ratio:g} or {self.config.min_days:g} days."
        for torrent in sorted(draft.torrents.values(), key=lambda t: (t.name, t.hash)):
            item = self._item_of(torrent)
            name = text.quote(torrent.name)
            if torrent.progress < 1:
                self._note(
                    "still_downloading", "warning", item, torrent.size,
                    f"{name} is still downloading ({int(torrent.progress * 100)}{text.NBSP}% done).",
                    "{count} torrents are still downloading.",
                )  # fmt: skip
            elif not goal_met(self.config, torrent):
                self._note(
                    "goal_not_met", "warning", item, torrent.size,
                    f"{name} hasn't met its seeding goal: ratio {text.ratio(torrent.ratio)} after "
                    f"{text.days(torrent.seeding_seconds)}. {goal}",
                    f"{{count}} torrents haven't met their seeding goal. {goal}",
                )  # fmt: skip

    def _item_of(self, torrent: Torrent) -> Item | None:
        titles = [title for entry in self.catalog.entries_of.get(torrent.hash, []) for title in entry.titles]
        titles += self.seeding.get(torrent.hash, [])
        return next((self.items[title.id] for title in titles if title.id in self.items), None)

    def _explain_shared(self, draft: _Draft) -> None:
        """A shared download is the same story as a torrent that seeds several titles straight from the library."""
        in_downloads = bool(draft.entries or self.places & {"downloads", "torrents"})
        in_library = bool(draft.library or self.places & {"torrents"})
        for shared in self.shared.values():
            if not (in_library if shared.in_library else in_downloads):
                continue
            size = _size(shared.records.values())
            one = len(shared.torrents) == 1
            if shared.in_library:
                what = f"{text.quote(shared.name)} ({text.size(size)}) is seeded straight from the library by "
                what += f"{text.names([torrent.name for torrent in shared.torrents])}, which"
                kept = f"{what} also {'has' if one else 'have'}"
            else:
                torrents = f" and its {'torrent' if one else 'torrents'}" if shared.torrents else ""
                what = f"The download {text.quote(shared.name)}{torrents} ({text.size(size)})"
                kept = f"{what} is kept, because it also has"
            others = text.names(shared.others)
            if not self.include_shared:
                self._note(
                    "shared_kept", "warning", shared.item, size,
                    f"{kept} {others}{'. So these files are kept' if shared.in_library else ''}.",
                    "{count} downloads and torrents ({size}) are kept, because they also have things that aren't "
                    "selected.",
                )  # fmt: skip
            else:
                also = kept if shared.in_library else f"{what} also has"
                what = "the torrent" if shared.in_library else "the download"
                self._note(
                    "shared_included", "danger", shared.item, size,
                    f"{also} {others}, which isn't selected. What is in the library stays there, but {what} is gone "
                    "for all of them.",
                    "{count} downloads and torrents ({size}) also have things that aren't selected. What is in the "
                    "library stays there, but the downloads and torrents are gone for all of them.",
                )  # fmt: skip

    def _explain_cleanup(self, draft: _Draft) -> None:
        """What only the extra folders have, and what may look different afterwards."""
        for group in self.groups:
            item, keep = group[0], group[0].keep
            if keep is None:
                continue
            name = text.quote(keep.label)
            self._note(
                "duplicate_kept", "info", item, 0,
                f"{name} stays in {text.quote(keep.path)} with the same files, and so do its downloads and torrents.",
                "{names} stay in their other folders with the same files, and so do their downloads and torrents.",
            )  # fmt: skip
            kept = {file.record.key for file in keep.library_files}
            # Two posters with the same name and size are the same to anybody
            alike = {(file.record.path.rpartition("/")[2], file.record.size) for file in keep.library_files}
            tops = {one.title.path for one in group}
            going = [r for r, _ in draft.files.values() if top_of(r.path, tops) and not r.is_symlink]
            lost = [r for r in going if r.key not in kept and (r.path.rpartition("/")[2], r.size) not in alike]
            if lost:
                self._note(
                    "only_in_duplicate", "warning", item, _size(lost),
                    f"{text.number(len(lost), 'file')} ({text.size(_size(lost))}) in the extra folder "
                    f"{'is' if len(lost) == 1 else 'are'} not in the one that stays: "
                    f"{text.names([r.path.rpartition('/')[2] for r in lost])}.",
                    "{count} extra folders have files ({size}) that aren't in the ones that stay.",
                )  # fmt: skip
            if not keep.plex and any(one.title.plex for one in group):
                self._note(
                    "plex_uses_duplicate", "warning", item, 0,
                    f"Plex shows {name} from the extra folder. It is asked to look in the folder that stays, and until "
                    "it has done that, the title can be missing there.",
                    "Plex shows {names} from the extra folders. It is asked to look in the folders that stay, and "
                    "until it has done that, they can be missing there.",
                )  # fmt: skip

    def _explain_arr(self, draft: _Draft) -> None:
        if "arr" in self.places:
            return
        losing = {
            id_: seasons for id_, (title, seasons) in draft.library.items() if self._library_files(title, seasons)
        }
        for file in draft.symlinks.values():
            id_ = file.title.id
            if file.main and id_ not in losing:
                losing[id_] = (
                    None
                    if file.season is None
                    else frozenset(
                        f.season for f in draft.symlinks.values() if f.title is file.title and f.season is not None
                    )
                )
        for id_, seasons in losing.items():
            item = self.items[id_]
            title = item.title
            if title.arr is None or not title.arr.monitored:
                continue
            if seasons is not None and not seasons & set(title.arr.monitored_seasons):
                continue
            app = title.arr.app.capitalize()
            self._note(
                "still_monitored", "warning", item, 0,
                f"{text.quote(item.label)} is monitored in {app}, which will probably download it again. Choose "
                f"{app} too to prevent it.",
                "{names} are monitored in Radarr or Sonarr, which will probably download them again. Choose "
                "Radarr/Sonarr too to prevent it.",
            )  # fmt: skip

    def _explain_rest(self, draft: _Draft) -> None:
        if self.services.lost_torrents and draft.files:
            self._note(
                "torrents_disappeared", "warning", None, 0,
                f"Transmission has no torrents at all now, but it had {self.services.lost_torrents} before. If that "
                "isn't right, these files may still belong to one.",
                "",
            )  # fmt: skip
        forced = Counter(file.title.id for file in draft.symlinks.values())
        for id_, count in sorted(forced.items()):
            item = self.items[id_]
            self._note(
                "symlink_forced", "warning", item, 0,
                f"{text.quote(item.label)} loses {text.number(count, 'file')} in the library too, which "
                f"{'is a symlink' if count == 1 else 'are symlinks'} to what is deleted.",
                "{names} lose files in the library too, which are symlinks to what is deleted.",
            )  # fmt: skip
        for entry in draft.entries.values():
            if not any(title.library for title in entry.titles):
                continue
            extra = [f for f in entry.files if f.state == "downloads_only" and not f.is_sample]
            # Small ones are only worth a word when they add up to something, as an album does
            small = {f.record.key: f.record for f in extra if not (f.main or f.is_big)}
            records = list({f.record.key: f.record for f in extra if f.main or f.is_big}.values())
            if _size(small.values()) >= COPY_MIN_SIZE:
                records += small.values()
            if records:
                owner = next((self.items[t.id] for t in entry.titles if t.id in self.items), None)
                self._note(
                    "only_in_download", "warning", owner, _size(records),
                    f"The download {text.quote(entry.name)} also has {text.number(len(records), 'file')} "
                    f"({text.size(_size(records))}) that {'is' if len(records) == 1 else 'are'} not in the library: "
                    f"{text.names([r.path.rpartition('/')[2] for r in records])}.",
                    "{count} downloads also have files ({size}) that aren't in the library.",
                )  # fmt: skip
        tops = self._whole_folders(draft)
        stays = [path for path in self.listing.excluded if top_of(path, tops)]
        # Ignored folders go with a whole title, but not with some of its seasons
        losing = self._losing(draft) - {title.path for title in draft.library_titles()}
        stays += [p for p in self.listing.ignored if not top_of(p, tops) and p.rpartition("/")[0] in losing]
        if stays:
            self._note(
                "ignored_folders", "info", None, 0,
                f"{text.number(len(stays), 'folder')} that Cleanout is told to ignore will stay, and so will the "
                f"folders around {'it' if len(stays) == 1 else 'them'}: {text.names(stays)}.",
                "",
            )  # fmt: skip

    def _explain_requests(self, draft: _Draft) -> None:
        """Who asked in Seerr for what can't be watched any more. They may want to know."""
        asked: list[tuple[Item, TitleRequest]] = []
        for item in self.items.values():
            # What is left in the library when only the downloads go can still be watched
            place = "library" if item.title.library else "downloads"
            if any(f.record.path in draft.files for f in item.title.files if f.place == place):
                asked += [
                    (item, request)
                    for request in item.title.requests
                    if item.seasons is None or request.seasons is None or item.seasons & set(request.seasons)
                ]
        people = text.names(list(dict.fromkeys(request.by for _, request in asked)), most=10)
        for item, request in asked:
            when = f" on {text.date(request.at)}" if request.at else ""
            seen = {True: ", and has watched it", False: ", and hasn't watched it", None: ""}[request.viewed]
            what = Item(item.title, frozenset(request.seasons) if request.seasons else None).label
            self._note(
                "requested", "info", item, 0,
                f"{text.quote(request.by)} asked for {text.quote(what)}{when}{seen}.",
                # Their names can have braces in them
                f"{people.replace('{', '{{').replace('}', '}}')} asked for {{names}}.",
            )  # fmt: skip

    def _messages(self) -> list[dict[str, Any]]:
        by_code: dict[str, list[_Note]] = defaultdict(list)
        # Two folders of one title can have the same to say
        said = {(note.code, note.title.shown.id if note.title else None, note.single): note for note in self.notes}
        for note in said.values():
            by_code[note.code].append(note)
        messages = []
        for code, notes in by_code.items():
            first = notes[0]
            if len(notes) > MOST_ALIKE:
                message = first.several.format(
                    names=text.names(list(dict.fromkeys(note.name for note in notes))),
                    size=text.size(sum(note.size for note in notes)),
                    count=len(notes),
                )
                messages.append({"code": code, "level": first.level, "message": message, "title_id": None})
                continue
            for note in notes:
                title_id = note.title.shown.id if note.title else None
                messages.append({"code": code, "level": note.level, "message": note.single, "title_id": title_id})
        order = ("danger", "warning", "info")
        return sorted(messages, key=lambda message: order.index(message["level"]))


def _size(records: Iterable[FileRecord]) -> int:
    """Each file once, and nothing for symlinks."""
    return sum({record.key: record.size for record in records if not record.is_symlink}.values())
