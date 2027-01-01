"""Holds what the app knows, keeps it fresh, and runs plans and jobs.

Each kind of data has its own thread: the files, the torrents, and the other services. They replace whole objects,
never change them, so a request can go on using the ones it has.
"""

import json
import logging
import os
import secrets
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Literal, cast

from . import __version__, scanner, text
from .config import Config, Root
from .executor import Executor, Job, Outcome, make_job
from .library import Catalog, build
from .models import AppName, ArrData, FileKey, FileRecord, PlexData, SeerrData, TorrentData
from .names import top_of
from .planner import Item, Place, Plan, Seasons, Services, make_plan
from .scanner import Listing, ScanError
from .sources import SourceError
from .sources.arr import Arr
from .sources.plex import Plex
from .sources.seerr import Seerr
from .sources.transmission import Transmission
from .views import detail_view, files_signature, noticeable, titles_view

log = logging.getLogger(__name__)

SourceName = Literal["plex", "transmission", "radarr", "sonarr", "seerr"]
SOURCES: tuple[SourceName, ...] = ("plex", "transmission", "radarr", "sonarr", "seerr")
APPS: tuple[AppName, ...] = ("radarr", "sonarr")

PLAN_SECONDS = 600
# Right after a folder is listed, an SMB client often says that a file has one link when it has more. It asks the
# server again when its cache is too old, which is after one second (`actimeo`)
SETTLE_SECONDS = 1.2
RETRY_SCAN_SECONDS = 300
MOST_PLANS = 20
# Another number means that everything is read from the start, also the whole history of Radarr and Sonarr
CACHE_VERSION = 3


class Problem(Exception):
    """A request that can't be done. Becomes an HTTP error with this message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class Clients:
    transmission: Transmission | None = None
    plex: Plex | None = None
    arr: dict[AppName, Arr] = field(default_factory=dict)
    seerr: Seerr | None = None

    @classmethod
    def from_config(cls, config: Config) -> Clients:
        return cls(
            Transmission(config.transmission) if config.transmission else None,
            Plex(config.plex) if config.plex else None,
            {app: Arr(app, service) for app in APPS if (service := getattr(config, app))},
            Seerr(config.seerr) if config.seerr else None,
        )


@dataclass(slots=True)
class SourceStatus:
    state: Literal["ok", "error", "off", "pending"]
    message: str | None = None
    updated_at: float | None = None


@dataclass(slots=True)
class ScanStatus:
    waiting_for: frozenset[str] = frozenset()  # The threads that haven't read their part yet
    started_at: float | None = None
    finished_at: float | None = None
    files_seen: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Choice:
    """What somebody wants to delete, and from where."""

    titles: dict[str, Seasons]  # By id
    places: frozenset[Place]
    include_shared: bool
    only_duplicates: bool = False  # Only the extra folders of titles that are in the library twice


@dataclass(slots=True)
class StoredPlan:
    plan: Plan
    choice: Choice
    expires_at: float


class State:
    def __init__(
        self, config: Config, data_folder: str, clients: Clients, settle_seconds: float = SETTLE_SECONDS
    ) -> None:
        self.config = config
        self.clients = clients
        self.settle_seconds = settle_seconds
        self._cache_path = os.path.join(data_folder, "cache.json")
        self._history_path = os.path.join(data_folder, "history.jsonl")

        self._lock = threading.RLock()  # For the fields below. Never held while waiting for the disk or a service
        self._building = threading.Lock()
        self.files: list[FileRecord] | None = None
        self.roots: dict[str, FileKey] = {}  # Which folder each configured folder was at that scan
        self._scans = 0  # How many have started
        self._files_from = 0  # The one that `files` is from
        self.torrents: TorrentData | None = None
        self.had_torrents = 0  # How many there were, the last time there were any
        self.plex: PlexData | None = None
        self.arr: dict[AppName, ArrData] = {}
        self.seerr: SeerrData | None = None
        self.catalog: Catalog | None = None
        # From the clock, so that it also goes up over a restart, for a page that stayed open
        self.revision = int(time.time())
        self._noticeable: dict[str, Any] = {}
        self._titles_json: bytes = text.to_json(titles_view(config, None, self.revision))
        self.scan = ScanStatus()
        self.sources: dict[SourceName, SourceStatus] = {
            name: SourceStatus("pending" if self._is_on(name) else "off") for name in SOURCES
        }
        self.disks: list[dict[str, Any]] = []
        self.plans: dict[str, StoredPlan] = {}
        self.job: Job | None = None
        self._starting_job = False
        # What jobs deleted while the files were read, since they may have been seen before they were gone
        self._reading_files = False
        self._deleted_meanwhile: set[str] = set()
        self._saving = threading.Lock()

        self._stop = threading.Event()
        self._wake = {name: threading.Event() for name in ("files", "torrents", "services")}
        self._threads: list[threading.Thread] = []
        self._job_thread: threading.Thread | None = None

    def _is_on(self, name: SourceName) -> bool:
        return getattr(self.config, name) is not None

    # ---- Starting and stopping ----

    def start(self) -> None:
        # Nothing is deleted without a record of it, so find out now if it can't be written
        with open(self._history_path, "a", encoding="utf-8"):
            pass
        self.load_cache()
        self.request_scan()
        for name, work, seconds in (
            ("files", self.refresh_files, self.config.files_hours * 3600),
            ("torrents", self.refresh_torrents, self.config.torrents_seconds),
            ("services", self.refresh_services, self.config.plex_minutes * 60),
        ):
            thread = threading.Thread(target=self._repeat, args=(name, work, seconds), name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def _repeat(self, name: str, work: Callable[[], None], seconds: float) -> None:
        wake = self._wake[name]
        while not self._stop.is_set():
            wake.clear()
            # A scan that is asked for after this has to wait for the next round
            is_in_scan = name in self.scan.waiting_for
            try:
                work()
            except Exception:
                log.exception("Refreshing the %s failed", name)
            if is_in_scan:
                with self._lock:
                    self.scan = replace(self.scan, waiting_for=self.scan.waiting_for - {name})
            # One call that fails spoils a whole scan, so don't wait for hours with the next one
            failed = name == "files" and self.scan.error is not None
            wake.wait(min(seconds, RETRY_SCAN_SECONDS) if failed else seconds)

    def stop(self) -> None:
        """Lets a job finish the file it is at. Docker gives us ten seconds."""
        self._stop.set()
        for wake in self._wake.values():
            wake.set()
        if self._job_thread:
            self._job_thread.join(8)

    def request_scan(self) -> None:
        """Reads everything again, in the background."""
        with self._lock:
            started_at = self.scan.started_at if self.scan.waiting_for else time.time()
            self.scan = replace(self.scan, waiting_for=frozenset(self._wake), started_at=started_at)
        for wake in self._wake.values():
            wake.set()

    # ---- Reading ----

    def refresh_files(self) -> None:
        with self._lock:
            self._reading_files = True
            self._deleted_meanwhile = set()
            number, had = self._next_scan(), self._had()

        def progress(count: int) -> None:
            with self._lock:
                self.scan = replace(self.scan, files_seen=count)

        listing = Listing()
        error = None
        try:
            progress(0)
            listing = scanner.scan(self.config, had, progress)
        except ScanError as problem:
            error = str(problem)
            log.warning("The scan failed: %s", text.clean(error))
        except Exception:
            error = "Something unexpected went wrong. The log says more."
            log.exception("The scan failed")
        with self._lock:
            self._reading_files = False
            if error is not None:
                self.scan = replace(self.scan, error=error)
                return
            listing.files = [record for record in listing.files if record.path not in self._deleted_meanwhile]
            self._keep_files(listing, number)
        self._read_disks()
        self.rebuild()
        with self._lock:
            # Only now, so that whoever waits for the scan gets the new titles
            self.scan = replace(self.scan, finished_at=time.time(), error=None)
        log.info("Found %d files", len(listing.files))
        self.save_cache()

    def _next_scan(self) -> int:
        with self._lock:
            self._scans += 1
            return self._scans

    def _keep_files(self, listing: Listing, number: int) -> None:
        """A delete scans too. The scan that started last knows best, whichever is done last."""
        with self._lock:
            if number > self._files_from:
                self.files, self.roots, self._files_from = listing.files, listing.roots, number

    def _had(self) -> Listing:
        """What the last good scan found."""
        with self._lock:
            return Listing(files=self.files or [], roots=self.roots)

    def refresh_torrents(self) -> None:
        client = self.clients.transmission
        if client is None:
            return
        # A scan is when everything is read again, also what hardly ever changes
        data = self._ask("transmission", lambda: client.fetch(all_files="torrents" in self.scan.waiting_for))
        if data is not None:
            self._keep_torrents(data)
            self.rebuild()
            self._hint_about_paths()

    def _keep_torrents(self, data: TorrentData) -> None:
        with self._lock:
            self.torrents = data
            self.had_torrents = len(data.torrents) or self.had_torrents

    def _hint_about_paths(self) -> None:
        """Torrents in unknown folders usually mean that path_map is wrong, and then nothing would match."""
        stray = self.catalog.stray if self.catalog else []
        if stray:
            folders = sorted({torrent.folder for torrent in stray})
            message = (
                f"{text.number(len(stray), 'torrent')} {'is' if len(stray) == 1 else 'are'} in folders that aren't "
                f"configured: {text.names(folders)}. If they should be, check `path_map`."
            )
            with self._lock:
                self.sources["transmission"] = replace(self.sources["transmission"], message=message)

    def refresh_services(self) -> None:
        plex = self.clients.plex
        if plex is not None:
            libraries = [root.path for root in self.config.libraries]
            data = self._ask("plex", lambda: plex.fetch(libraries))
            if data is not None:
                with self._lock:
                    self.plex = data
                self.rebuild()
        for app, client in self.clients.arr.items():
            known = self._ask(app, partial(client.fetch, self.arr.get(app)))
            if known is not None:
                with self._lock:
                    self.arr = {**self.arr, app: known}
                self.rebuild()
        if self.clients.seerr is not None:
            requests = self._ask("seerr", self.clients.seerr.fetch)
            if requests is not None:
                with self._lock:
                    self.seerr = requests
                self.rebuild()
        self.save_cache()

    def _ask[T](self, name: SourceName, fetch: Callable[[], T]) -> T | None:
        """What a service answers. If it fails, the old answer stays in use and the status says why."""
        try:
            data = fetch()
        except SourceError as error:
            message = str(error)
        except Exception:
            log.exception("%s gave an answer that couldn't be used", name)
            message = f"{name.capitalize()} gave an answer that Cleanout doesn't understand. The log says more."
        else:
            with self._lock:
                self.sources[name] = SourceStatus("ok", None, time.time())
            return data
        log.warning("%s: %s", name, text.clean(message))
        with self._lock:
            self.sources[name] = replace(self.sources[name], state="error", message=message)
        return None

    def rebuild(self) -> None:
        """Works the titles out again, and raises the revision if somebody would see a difference."""
        with self._building:
            with self._lock:
                files, torrents, facts = self.files, self.torrents, self._facts()
            if files is None:
                return
            catalog = build(self.config, files, torrents, *facts)
            view = titles_view(self.config, catalog, self.revision)
            new = {
                title["id"]: noticeable(title, files_signature(row))
                for title, row in zip(view["titles"], catalog.rows, strict=True)
            }
            if new != self._noticeable or self.catalog is None:
                view["revision"] = self.revision + 1
            body = text.to_json(view)
            with self._lock:
                self.catalog = catalog
                self._noticeable = new
                self.revision = view["revision"]
                self._titles_json = body

    def _facts(self) -> tuple[PlexData | None, list[ArrData], SeerrData | None]:
        """What only adds to the titles, and decides nothing about what is deleted."""
        return self.plex, list(self.arr.values()), self.seerr

    def _read_disks(self) -> None:
        on_disk: dict[int, list[Root]] = {}
        share_device = None
        try:
            if self.config.share:
                share_device = os.stat(self.config.share).st_dev
            for root in self.config.roots:
                on_disk.setdefault(os.stat(root.path).st_dev, []).append(root)
            disks = []
            for device, roots in on_disk.items():
                usage = shutil.disk_usage(roots[0].path)
                names = [root.name for root in roots if root.place == "library"]
                name = ", ".join(names) or os.path.basename(roots[0].path)
                if device == share_device and self.config.share:
                    name = os.path.basename(self.config.share)
                disks.append({"name": name, "total": usage.total, "used": usage.used, "free": usage.free})
        except OSError as error:
            log.warning("Can't see how full the disks are: %s", error)
            return
        with self._lock:
            self.disks = disks

    # ---- Keeping it over a restart ----

    def _layout(self) -> list[Any]:
        """The cache is only good for the folders that it was made with."""
        ignored = sorted(self.config.ignore)
        return [[[r.path, r.place, sorted(r.exclude)] for r in self.config.roots], ignored]

    def save_cache(self) -> None:
        with self._lock:
            if self.files is None:
                return
            data = {
                "version": CACHE_VERSION,
                "layout": self._layout(),
                "finished_at": self.scan.finished_at,
                "updated_at": {name: source.updated_at for name, source in self.sources.items()},
                "files": self.files,
                "roots": self.roots,
                "torrents": self.torrents.to_json() if self.torrents else None,
                "had_torrents": self.had_torrents,
                "plex": self.plex.to_json() if self.plex else None,
                "arr": {app: known.to_json() for app, known in self.arr.items()},
                "seerr": self.seerr.to_json() if self.seerr else None,
                "disks": self.disks,
            }
        # ASCII, where names that aren't valid UTF-8 survive
        body = json.dumps(data)
        try:
            with self._saving:
                with open(self._cache_path + ".new", "w", encoding="ascii") as file:
                    file.write(body)
                os.replace(self._cache_path + ".new", self._cache_path)
        except OSError as error:
            log.warning("Can't save what was found, so the next start will be slower: %s", error)

    def load_cache(self) -> None:
        try:
            with open(self._cache_path, encoding="ascii") as file:
                data = json.load(file)
            # Through JSON, so that tuples and lists are the same
            if data["version"] != CACHE_VERSION or data["layout"] != json.loads(json.dumps(self._layout())):
                log.info("The configuration has changed, so the old result isn't used")
                return
            files = [FileRecord(*row)._replace(via=tuple(row[-1])) for row in data["files"]]
            # Not in older ones
            roots: dict[str, FileKey] = {path: (dev, ino) for path, (dev, ino) in data.get("roots", {}).items()}
            torrents = TorrentData.from_json(data["torrents"]) if data["torrents"] else None
            plex = PlexData.from_json(data["plex"]) if data["plex"] else None
            arr = {cast(AppName, app): ArrData.from_json(known) for app, known in data["arr"].items()}
            seerr = SeerrData.from_json(data["seerr"]) if data["seerr"] else None
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.warning("The old result can't be read, so everything is read again: %r", error)
            return
        with self._lock:
            self.files = files
            self.roots = roots
            self.torrents = torrents if self._is_on("transmission") else None
            self.had_torrents = data["had_torrents"] if self._is_on("transmission") else 0
            self.plex = plex if self._is_on("plex") else None
            self.arr = {app: known for app, known in arr.items() if self._is_on(app)}
            self.seerr = seerr if self._is_on("seerr") else None
            self.disks = data["disks"]
            self.scan.finished_at = data["finished_at"]
            for name, updated_at in data["updated_at"].items():
                self.sources[name].updated_at = updated_at if self._is_on(name) else None
        self.rebuild()

    # ---- What the page asks for ----

    def status_view(self) -> dict[str, Any]:
        with self._lock:
            scan = self.scan
            suggested = self.catalog.suggested if self.catalog else []
            return {
                "version": __version__,
                "scan": {
                    "state": "scanning" if scan.waiting_for or self._reading_files else "idle",
                    "started_at": text.iso(scan.started_at),
                    "finished_at": text.iso(scan.finished_at),
                    "files_seen": scan.files_seen,
                    "error": scan.error,
                },
                "sources": {
                    name: {
                        "state": source.state,
                        "message": source.message,
                        "updated_at": text.iso(source.updated_at),
                    }
                    for name, source in self.sources.items()
                },
                "allow_delete": self.config.allow_delete,
                "disks": self.disks,
                "seeding_goal": {"min_ratio": self.config.min_ratio, "min_days": self.config.min_days},
                "suggested_libraries": [{"path": path, "kind": kind, "app": app} for path, kind, app in suggested],
                "revision": self.revision,
            }

    def titles_json(self) -> bytes:
        return self._titles_json

    def detail(self, id_: str) -> dict[str, Any]:
        title = self.catalog.titles.get(id_) if self.catalog else None
        if title is None:
            raise Problem(404, "That title isn't there any more.")
        return detail_view(self.config, title.shown)

    # ---- Planning ----

    def plan(
        self,
        wanted: list[tuple[str, Seasons]],
        places: Iterable[Place],
        include_shared: bool,
        only_duplicates: bool = False,
    ) -> dict[str, Any]:
        catalog = self.catalog
        if catalog is None:
            raise Problem(409, "Wait until the first scan is done.")
        chosen: dict[str, Seasons] = {}
        for id_, seasons in wanted:
            title = catalog.titles.get(id_)
            if title is None:
                raise Problem(404, "One of the titles isn't there any more.")
            if seasons is not None and (not seasons or title.kind != "tv"):
                raise Problem(400, f"Choose at least one season of {text.quote(title.name)}, or all of it.")
            if only_duplicates and seasons is not None:
                raise Problem(400, "An extra folder can only be removed as a whole.")
            # Any of its folders stands for all of them
            id_ = title.shown.id
            before = chosen.get(id_, frozenset())
            chosen[id_] = None if seasons is None or before is None else before | seasons
        if not chosen:
            raise Problem(400, "Choose at least one title.")

        choice = Choice(chosen, frozenset(places), include_shared, only_duplicates)
        if only_duplicates and (choice.places != {"library"} or include_shared):
            raise Problem(400, "Extra folders can only be removed from the library.")
        plan = self._make_plan(catalog, choice)
        id_ = secrets.token_urlsafe(12)
        expires_at = time.time() + PLAN_SECONDS
        plan.view = {"id": id_, "expires_at": text.iso(expires_at), **plan.view}
        with self._lock:
            self.plans = {key: stored for key, stored in self.plans.items() if stored.expires_at > time.time()}
            while len(self.plans) >= MOST_PLANS:
                del self.plans[next(iter(self.plans))]
            self.plans[id_] = StoredPlan(plan, choice, expires_at)
        return plan.view

    def _make_plan(self, catalog: Catalog, choice: Choice) -> Plan:
        """`catalog` must have the titles."""
        chosen = choice.titles
        fresh, listing, services, blockers = self._look_again(catalog, chosen)
        for id_ in chosen:
            if id_ not in fresh.titles:
                blockers.append(f"{text.quote(catalog.titles[id_].label)} has changed on the disk. Scan again.")
        items: list[Item] = []
        for title, seasons in ((fresh.titles[id_], seasons) for id_, seasons in chosen.items() if id_ in fresh.titles):
            folders = title.shown.folders or [title]
            if not choice.only_duplicates:
                items += [Item(folder, seasons) for folder in folders]
                continue
            items += [Item(folder, None, keep=folders[0]) for folder in folders[1:]]
            if len(folders) == 1:
                blockers.append(f"{text.quote(title.label)} isn't in the library twice any more.")
            app: AppName = "sonarr" if title.kind == "tv" else "radarr"
            if title.kind != "other" and self.sources[app].state not in ("ok", "off"):
                why = self.sources[app].message or f"{app.capitalize()} hasn't answered yet."
                blockers.append(f"{why} Without it, nobody knows which of the folders it uses.")
        plan = make_plan(self.config, fresh, listing, items, choice.places, choice.include_shared, services)
        plan.blockers = plan.view["blockers"] = blockers + plan.blockers
        plan.view["title_count"] = len(chosen)
        return plan

    def _look_again(self, old: Catalog, chosen: dict[str, Seasons]) -> tuple[Catalog, Listing, Services, list[str]]:
        """The same titles as they are on the disk and in Transmission at this moment."""
        with self._lock:
            files, facts = self.files or [], self._facts()
        off = frozenset(name for name in SOURCES if not self._is_on(name))
        down: dict[str, str] = {
            name: self.sources[name].message or f"{name.capitalize()} doesn't answer."
            for name in APPS
            if self.sources[name].state == "error"
        }
        if self.clients.transmission:
            try:
                # All the lists of files too: nothing else tells when a file in a torrent gets another name
                self._keep_torrents(self.clients.transmission.fetch(all_files=True))
            except SourceError as error:
                down["transmission"] = str(error)
            except Exception:
                log.exception("Transmission gave an answer that couldn't be used")
                down["transmission"] = "Transmission gave an answer that Cleanout doesn't understand."
        torrents = self.torrents
        has_none = torrents is not None and not torrents.torrents
        services = Services(
            off,
            down,
            torrents_known="transmission" in off or torrents is not None,
            lost_torrents=self.had_torrents if has_none else 0,
        )

        try:
            roots = scanner.check_roots(self.config, self._had())
            fresh, listing = old, Listing()
            tops: set[str] = set()
            # The folder of a title goes as a whole only if all its seasons do. A download always does, also when it
            # is the folder of a title that isn't in the library
            shown = [old.titles[id_].shown for id_, seasons in chosen.items() if seasons is not None]
            titles = [folder for title in shown for folder in title.folders or [title]]
            some_seasons = {title.path for title in titles if title.library}
            # The new look can show that another download belongs to a title too. Then that one is read again as well
            while more := _folders_of(fresh, chosen) - tops:
                tops |= more
                listing = scanner.list_again(self.config, sorted(tops), tops - some_seasons)
                fresh = build(self.config, self._replace(files, tops, listing), torrents, *facts)

            # Once for everything, and not for each file
            self._stop.wait(self.settle_seconds)
            listing.files = scanner.read_again(listing.files)
            listing.ignored_files = scanner.read_again(listing.ignored_files)
            fresh = build(self.config, self._replace(files, tops, listing), torrents, *facts)
            listing.roots = scanner.check_roots(self.config, self._had())
            if _folders_of(fresh, chosen) - tops or listing.roots != roots:
                raise ScanError("The files are changing at this moment. Try again.")
        except ScanError as error:
            return old, Listing(), services, [str(error)]
        return fresh, listing, services, []

    @staticmethod
    def _replace(files: list[FileRecord], tops: set[str], listing: Listing) -> list[FileRecord]:
        """The last scan, with what was just read in place of what it says about the same folders."""
        kept: list[FileRecord] = []
        related: list[FileRecord] = []
        keys = {record.key for record in listing.files + listing.ignored_files}
        others = []
        for record in files:
            if top_of(record.path, tops):
                keys.add(record.key)
            else:
                others.append(record)
        for record in others:
            # Another name of one of these files decides what is freed, and a symlink can be left dangling
            (related if record.key in keys or record.is_symlink else kept).append(record)
        return kept + scanner.read_again(related) + listing.files

    # ---- Deleting ----

    def start_delete(self, plan_id: str) -> dict[str, Any]:
        if not self.config.allow_delete:
            raise Problem(403, "Deleting is turned off. Set `allow_delete: true` in the configuration to turn it on.")
        with self._lock:
            stored = self.plans.get(plan_id)
            if stored is None or stored.expires_at <= time.time():
                raise Problem(409, "This plan has been used or is too old.")
            if stored.plan.blockers:
                raise Problem(409, stored.plan.blockers[0])
            if self._starting_job or (self.job and self.job.state == "running"):
                raise Problem(409, "Another delete is still running. Wait until it is done.")
            self._starting_job = True
            # What this one deletes can change what the others would do
            self.plans = {}
        try:
            plan = self._plan_again(stored)
            job = make_job(plan, secrets.token_urlsafe(12))
            try:
                self._write_history(job)
            except OSError as error:
                raise Problem(500, f"Can't write to the history, so nothing is deleted: {error.strerror}.") from error
            with self._lock:
                self.job = job
                self._job_thread = threading.Thread(target=self._run_job, args=(plan, job), name="job")
                self._job_thread.start()
        finally:
            self._starting_job = False
        return job.view()

    def _plan_again(self, stored: StoredPlan) -> Plan:
        """The plan as it is now, from a new look at everything. It must do exactly what the person agreed to."""
        number = self._next_scan()
        try:
            listing = scanner.scan(self.config, self._had(), lambda count: None)
        except ScanError as error:
            raise Problem(409, f"{error} Nothing was deleted.") from error
        self._keep_files(listing, number)
        self.rebuild()
        catalog = self.catalog
        if catalog is None or not stored.choice.titles.keys() <= catalog.titles.keys():
            change: str | None = "One of the titles isn't there any more."
        else:
            plan = self._make_plan(catalog, stored.choice)
            change = plan.blockers[0] if plan.blockers else stored.plan.difference(plan)
        if change:
            raise Problem(409, f"Something has changed since this plan was made. {change} Nothing was deleted.")
        return plan

    def _run_job(self, plan: Plan, job: Job) -> None:
        executor = Executor(self.config, self.clients.transmission, self.clients.arr, self.clients.plex, self._stop)
        outcome = executor.run(plan, job)
        try:
            self._forget(outcome)
        except Exception:
            log.exception("The list couldn't be updated after the delete")
        # Only now, since the page reads the list again when the job is done
        job.finished_at = time.time()
        job.state = outcome.state
        try:
            self._write_history(job, sorted(outcome.paths))
        except OSError as error:
            log.error("Can't write job %s to the history: %s", job.id, error)
        self.save_cache()
        for name in ("torrents", "services"):
            self._wake[name].set()

    def _forget(self, outcome: Outcome) -> None:
        """Takes what was deleted out of what we know."""
        with self._lock:
            if self._reading_files:
                self._deleted_meanwhile |= outcome.paths
            gone: dict[tuple[int, int], int] = {}
            for record in self.files or ():
                if record.path in outcome.paths:
                    gone[record.key] = gone.get(record.key, 0) + 1
            self.files = [
                # The names that are left are fewer now, or they would look like names outside our folders
                record._replace(nlink=max(1, record.nlink - gone[record.key])) if record.key in gone else record
                for record in self.files or ()
                if record.path not in outcome.paths
            ]
            if self.torrents:
                left = [t for t in self.torrents.torrents if t.hash not in outcome.torrents]
                self.torrents = replace(self.torrents, torrents=left)
                if outcome.torrents and not left:
                    self.had_torrents = 0  # We know where they went
            for app, known in self.arr.items():
                titles = [
                    replace(
                        title,
                        monitored_seasons=[
                            season
                            for season in title.monitored_seasons
                            if season not in outcome.unmonitored.get((app, title.id), ())
                        ],
                    )
                    for title in known.titles
                    if (app, title.id) not in outcome.arr
                ]
                self.arr = {**self.arr, app: replace(known, titles=titles)}
        self._read_disks()
        self.rebuild()

    def job_view(self, id_: str) -> dict[str, Any]:
        if self.job and self.job.id == id_:
            return self.job.view()
        jobs: list[dict[str, Any]] = self.history_view()["jobs"]
        found = next((job for job in jobs if job["id"] == id_), None)
        if found is None:
            raise Problem(404, "There is no such job.")
        return found

    def _write_history(self, job: Job, paths: list[str] | None = None) -> None:
        """Once when it starts and once when it ends, so that it is known if it never got to the end."""
        line = text.to_json(job.view() | {"deleted_paths": paths or []})
        with self._lock, open(self._history_path, "ab") as file:
            file.write(line + b"\n")
            file.flush()
            os.fsync(file.fileno())

    def history_view(self) -> dict[str, Any]:
        jobs: dict[str, dict[str, Any]] = {}
        try:
            with self._lock, open(self._history_path, encoding="utf-8") as file:
                lines = file.readlines()
        except FileNotFoundError:
            lines = []
        for line in lines:
            try:
                job = json.loads(line)
                job.pop("deleted_paths", None)
                jobs[job["id"]] = job
            except ValueError, KeyError, TypeError, AttributeError:
                log.warning("A line in the history can't be read")
        if self.job:
            jobs[self.job.id] = self.job.view()
        for job in jobs.values():
            if job["state"] == "running" and not (self.job and self.job.id == job["id"]):
                job["state"] = "partial"
                job["errors"] = [*job["errors"], "Cleanout stopped in the middle, so it isn't known how far it came."]
        return {"jobs": sorted(jobs.values(), key=lambda job: job["started_at"], reverse=True)}


def _folders_of(catalog: Catalog, ids: Iterable[str]) -> set[str]:
    """The folders and loose files of some titles, in the library and the downloads."""
    shown = [catalog.titles[id_].shown for id_ in ids if id_ in catalog.titles]
    titles = [folder for title in shown for folder in title.folders or [title]]
    return {title.path for title in titles} | {entry.path for title in titles for entry in title.entries}
