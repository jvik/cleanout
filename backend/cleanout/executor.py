"""Carries out a plan, and nothing else.

Every path is reached from its configured folder, one step at a time and never through a symlink. So a folder that
is swapped for a symlink after the plan was made can't lead a delete astray.
"""

import errno
import logging
import os
import stat
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from .config import Config
from .models import AppName, FileKey, TorrentData
from .names import fold, nfc, spellings, top_of
from .planner import Place, Plan, PlannedFile
from .scanner import is_still_there
from .sources import SourceError
from .sources.arr import Arr
from .sources.plex import Plex
from .sources.transmission import Transmission
from .text import clean, iso, names, number, quote

log = logging.getLogger(__name__)

StepName = Literal["arr", "torrents", "downloads", "library", "plex"]
StepState = Literal["pending", "running", "done", "failed", "skipped"]
JobState = Literal["running", "done", "partial", "failed"]

# O_PATH only names the folder. Nothing is opened on the NAS, so it can't be in the way of deleting it
_FOLDER = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
TORRENTS_AT_ONCE = 50
MOST_ERRORS = 200
MOST_RESCANS_FAILED = 3


class Refused(Exception):
    """One file or folder that isn't touched. The message is for people."""


class RootAway(Exception):
    """A whole library or downloads folder can't be reached. Going on would give one error for each file."""


@dataclass(slots=True)
class Step:
    name: StepName
    total: int
    state: StepState = "pending"
    done: int = 0


@dataclass(slots=True)
class Job:
    id: str
    titles: list[str]
    places: list[Place]
    steps: list[Step]
    started_at: float
    finished_at: float | None = None
    state: JobState = "running"
    freed_bytes: int = 0
    deleted_files: int = 0
    removed_torrents: int = 0
    errors: list[str] = field(default_factory=list)

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "started_at": iso(self.started_at),
            "finished_at": iso(self.finished_at),
            "titles": list(self.titles),
            "places": list(self.places),
            "freed_bytes": self.freed_bytes,
            "deleted_files": self.deleted_files,
            "removed_torrents": self.removed_torrents,
            "steps": [{"name": s.name, "state": s.state, "done": s.done, "total": s.total} for s in self.steps],
            "errors": list(self.errors),
        }


@dataclass(slots=True)
class Outcome:
    """What is gone, so that the list can be right without scanning again."""

    paths: set[str] = field(default_factory=set)
    torrents: set[str] = field(default_factory=set)
    arr: set[tuple[AppName, int]] = field(default_factory=set)
    unmonitored: dict[tuple[AppName, int], set[int]] = field(default_factory=dict)
    state: JobState = "failed"


def make_job(plan: Plan, id_: str) -> Job:
    counted = Counter(file.place for file in plan.files)
    totals: list[tuple[StepName, int]] = [
        ("arr", len(plan.arr)),
        ("torrents", len(plan.torrents)),
        ("downloads", counted["downloads"]),
        ("library", counted["library"]),
        ("plex", len(plan.rescan)),
    ]
    steps = [Step(name, total) for name, total in totals if total]
    return Job(id_, plan.titles, plan.places, steps, time.time())


# ---- The only code that deletes anything on the disk ----


@contextmanager
def open_folder(config: Config, path: str) -> Iterator[int]:
    """A handle to a folder that is one of ours, or below one, without having followed any symlink."""
    root = next((r for r in config.roots if path == r.path or path.startswith(r.path + "/")), None)
    if root is None:
        raise Refused(f"{quote(path)} is outside the configured folders.")
    parts = root.parts(path) or []
    if any(part in ("", ".", "..") for part in parts):
        raise Refused(f"{quote(path)} isn't a plain path.")
    if top_of(nfc(path), root.exclude):
        raise Refused(f"{quote(path)} is in a folder that is excluded.")
    try:
        if os.path.realpath(root.path) != root.path:
            raise RootAway(f"{root.label} isn't a normal folder any more.")
        handle = os.open(root.path, _FOLDER)
    except OSError as error:
        raise RootAway(f"{root.label} can't be reached: {error.strerror}.") from error
    try:
        for part in parts:
            below = os.open(part, _FOLDER, dir_fd=handle)
            os.close(handle)
            handle = below
        yield handle
    finally:
        os.close(handle)


def delete_file(config: Config, planned: PlannedFile) -> None:
    """Deletes one name, if it is still the file that the plan saw."""
    record = planned.record
    folder, _, name = record.path.rpartition("/")
    with open_folder(config, folder) as handle:
        now = os.stat(name, dir_fd=handle, follow_symlinks=False)
        is_same = stat.S_ISLNK(now.st_mode) if record.is_symlink else stat.S_ISREG(now.st_mode)
        seen = (record.dev, record.ino, record.size, record.mtime)
        if not is_same or (now.st_dev, now.st_ino, now.st_size, now.st_mtime) != seen:
            raise Refused(f"{quote(record.path)} has changed since the plan was made, so it was left alone.")
        # The person agreed to lose one name of a file, and not the file. A link somewhere outside our folders doesn't
        # help if the library was to keep it
        stays = any(_is_file(path, record.key) for path in planned.stays) if planned.stays else now.st_nlink > 1
        if not stays and not planned.frees and not record.is_symlink:
            raise Refused(f"{quote(record.path)} was left alone, because the other names of the file are gone.")
        if planned.copies and not any(is_still_there(copy) for copy in planned.copies):
            raise Refused(
                f"{quote(record.path)} was left alone, because the copy of it that was to stay is gone: "
                f"{quote(planned.copies[0].path)}."
            )
        os.unlink(name, dir_fd=handle)


def _is_file(path: str, key: FileKey) -> bool:
    """Whether a name still leads to the same file."""
    try:
        status = os.lstat(path)
    except OSError:
        return False
    return (status.st_dev, status.st_ino) == key


def delete_folder(config: Config, path: str) -> None:
    """Deletes one folder. The system refuses if there is anything in it."""
    if config.root_of(path) is None:
        raise Refused(f"{quote(path)} is not below the configured folders.")
    parent, _, name = path.rpartition("/")
    with open_folder(config, parent) as handle:
        os.rmdir(name, dir_fd=handle)


# ---- The steps ----


class Executor:
    def __init__(
        self,
        config: Config,
        transmission: Transmission | None,
        arr: Mapping[AppName, Arr],
        plex: Plex | None,
        stop: threading.Event,
    ) -> None:
        self.config = config
        self.transmission = transmission
        self.arr = arr
        self.plex = plex
        self.stop = stop

    def run(self, plan: Plan, job: Job) -> Outcome:
        """Always gives an outcome, whatever happens on the way. The caller marks the job as finished."""
        run = _Run(self, plan, job)
        try:
            run.all_steps()
        except Exception:
            log.exception("Job %s stopped", job.id)
            run.fail("Something unexpected went wrong, and the rest was left alone. The log says more.")
        run.finish()
        return run.outcome


class _Run:
    def __init__(self, executor: Executor, plan: Plan, job: Job) -> None:
        self.config = executor.config
        self.executor = executor
        self.plan = plan
        self.job = job
        self.outcome = Outcome()
        self.incomplete = False
        self.kept: set[str] = set()  # Files and folders that are still there, and that we have said so about
        self.kept_targets: set[str] = set()  # Folders that symlinks which are still there lead to
        self.blamed: set[str] = set()
        self.away: set[str] = set()  # Libraries and downloads folders that can't be reached
        self.waiting = Counter(file.place for file in plan.files)
        self.failed: set[str] = set()  # Places where something went wrong
        self.users: dict[str, str] = {}  # What torrents used the last time Transmission answered
        self.others: set[str] | None = None  # Torrents that aren't in the plan. None until Transmission has answered
        self.is_silent = False  # Transmission has stopped answering
        self.names_of: dict[FileKey, set[str]] = defaultdict(set)
        for file in plan.files:
            self.names_of[file.record.key] |= {file.record.path, *file.stays}

    def all_steps(self) -> None:
        # If Radarr still wants a film, it is downloaded again as soon as it is gone. So nothing else happens then
        if not self._arr():
            return
        self._torrents()
        self._files()
        for folder in self.plan.folders:
            self._folder(folder)
        self._rescan()

    def fail(self, message: str) -> None:
        self.incomplete = True
        self._say(message)

    def _say(self, message: str) -> None:
        log.warning("Job %s: %s", self.job.id, clean(message))
        if len(self.job.errors) < MOST_ERRORS:
            self.job.errors.append(message)
        elif len(self.job.errors) == MOST_ERRORS:
            self.job.errors.append("There were more errors than these. The log has them all.")

    def finish(self) -> None:
        job = self.job
        for step in job.steps:
            if step.state == "pending":
                step.state = "skipped"
            elif step.state == "running":
                step.state = "failed"
        did_something = job.deleted_files or job.removed_torrents or self.outcome.arr or self.outcome.unmonitored
        self.outcome.state = "done" if not self.incomplete else "partial" if did_something else "failed"

    def _step(self, name: StepName) -> Step | None:
        step = next((step for step in self.job.steps if step.name == name), None)
        if step:
            step.state = "running"
        return step

    def _stopped(self) -> bool:
        if self.executor.stop.is_set():
            if not self.incomplete:
                self.fail("Cleanout was stopped in the middle, so the rest was left alone.")
            self.incomplete = True
            return True
        return False

    def _arr(self) -> bool:
        step = self._step("arr")
        if step is None:
            return True
        for action in self.plan.arr:
            if self._stopped():
                step.state = "failed"
                return False
            title = action.title
            key = (title.app, title.id)
            try:
                client = self.executor.arr[title.app]
                if action.seasons is None:
                    client.remove(title)
                    self.outcome.arr.add(key)
                else:
                    client.unmonitor(title, action.seasons)
                    self.outcome.unmonitored[key] = set(action.seasons)
            except (SourceError, KeyError) as error:
                step.state = "failed"
                reason = str(error) if isinstance(error, SourceError) else f"{title.app} isn't set up."
                self.fail(f"{quote(title.name)}: {reason} So nothing was deleted, since it could be downloaded again.")
                if step.done:
                    self._say(f"Before that, {number(step.done, 'title')} had been taken care of in Radarr/Sonarr.")
                return False
            step.done += 1
        step.state = "done"
        return True

    def _torrents(self) -> None:
        step = self._step("torrents")
        client = self.executor.transmission
        if step is None:
            return
        if client is None:
            raise RuntimeError("A plan has torrents, but Transmission isn't set up")
        hashes = [torrent.hash for torrent in self.plan.torrents]
        try:
            self._check_loaded(client.hashes())
            for start in range(0, len(hashes), TORRENTS_AT_ONCE):
                if self._stopped():
                    step.state = "failed"
                    return
                some = set(hashes[start : start + TORRENTS_AT_ONCE])
                client.remove(some)
                gone = some - self._wait_until_gone(client, some)
                self.outcome.torrents |= gone
                step.done += len(gone)
                self.job.removed_torrents += len(gone)
        except SourceError as error:
            self.fail(str(error))
        left = [torrent.name for torrent in self.plan.torrents if torrent.hash not in self.outcome.torrents]
        if left:
            self.fail(f"Not removed from Transmission: {names(left)}.")
        step.state = "failed" if left else "done"

    def _wait_until_gone(self, client: Transmission, hashes: set[str]) -> set[str]:
        """Transmission answers before it has removed them."""
        deadline = time.monotonic() + 15
        while (left := self._check_loaded(client.hashes()) & hashes) and time.monotonic() < deadline:
            time.sleep(0.2)
        return left

    def _check_loaded(self, now: set[str]) -> set[str]:
        """Raises if Transmission seems to have been restarted. It answers before it has loaded its torrents, and then
        those that it still has look as if they were removed."""
        planned = {torrent.hash for torrent in self.plan.torrents}
        # Before any is removed, those in the plan tell, and after that the others. When the plan removes every torrent
        # there is, nothing is left to compare with, and that has to be accepted
        expected = planned if self.others is None else self.others
        if expected and not expected & now:
            raise SourceError("Transmission has none of the torrents that it had. It may have just been restarted.")
        if self.others is None:
            self.others = now - planned
        return now

    def _files(self) -> None:
        """One download or title at a time, each after a new look at what Transmission has. A long job gives others
        time to add a torrent."""
        for group in self._groups():
            if self._stopped():
                return
            stays = self._must_stay()
            for file in group:
                if self._stopped():
                    return
                step = next(step for step in self.job.steps if step.name == file.place)
                step.state = "running"
                path = file.record.path
                # Something can have gone wrong with the symlink since we looked
                left = next((symlink for symlink in file.symlinks if symlink not in self.outcome.paths), None)
                if path in stays:
                    self._keep(file, stays[path])
                elif left:
                    self._keep(file, f"{quote(left)} leads to it")
                elif file.record.root in self.away or not self._file(file, step):
                    self.failed.add(file.place)
                self.waiting[file.place] -= 1
                if not self.waiting[file.place]:
                    is_done = step.done == step.total
                    nothing = not step.done and file.place not in self.failed
                    step.state = "done" if is_done else "skipped" if nothing else "failed"

    def _groups(self) -> list[list[PlannedFile]]:
        """The downloads, and then the titles in the library. Symlinks go before what they lead to, wherever they are,
        so that none is left dangling if we have to stop."""
        by_path = {file.record.path: file for file in self.plan.files}
        owners: dict[str, list[PlannedFile]] = defaultdict(list)
        for file in sorted(self.plan.files, key=lambda file: file.place != "downloads"):
            root = self.config.root_of(file.record.path)
            below = root.parts(file.record.path) if root else None
            owners[file.entry_path or (f"{root.path}/{below[0]}" if root and below else "")].append(file)
        seen: set[str] = set()

        def in_order(files: Iterable[PlannedFile]) -> Iterator[PlannedFile]:
            for file in files:
                if file.record.path not in seen:
                    seen.add(file.record.path)
                    yield from in_order(by_path[path] for path in file.symlinks)
                    yield file

        return [list(in_order(files)) for files in owners.values()]

    def _must_stay(self) -> dict[str, str]:
        """The files that can't go now, and why. What a symlink leads to and the symlink stay together."""
        self._ask_transmission()
        stays: dict[str, str] = {}
        for file in self.plan.files:
            path = file.record.path
            if user := self.users.get(file.entry_path or path):
                stays[path] = f"the torrent {quote(user)} uses it"
            elif self.is_silent and file.entry_path:
                stays[path] = ""  # It has been said
            elif not file.needs <= self.outcome.torrents:
                stays[path] = "its torrent is still in Transmission"
        tied = [(file.record.path, symlink) for file in self.plan.files for symlink in file.symlinks]
        tied = [pair for pair in tied if not self.outcome.paths & set(pair)]
        before = -1
        while before != len(stays):
            before = len(stays)
            for path, symlink in tied:
                if path in stays:
                    stays.setdefault(symlink, f"it leads to {quote(path)}, which stays")
                if symlink in stays:
                    stays.setdefault(path, f"{quote(symlink)} leads to it, and stays")
        return stays

    def _ask_transmission(self) -> None:
        """What torrents use at this moment, also those that were added after the plan was made.

        Without an answer no download can go. The library still can, since the plan already knows of the torrents that
        seed from it."""
        client = self.executor.transmission
        if client is None or self.is_silent:
            return
        try:
            data = client.fetch()
            self._check_loaded({torrent.hash for torrent in data.torrents})
        except SourceError as error:
            self.is_silent = True
            if any(file.entry_path and file.record.path not in self.outcome.paths for file in self.plan.files):
                self.fail(f"{error} No more downloads were deleted, since they may still be seeded.")
            return
        self.users = _in_use({file.entry_path or file.record.path for file in self.plan.files}, data)

    def _keep(self, file: PlannedFile, why: str) -> None:
        self.incomplete = True
        self.kept.add(file.record.path)
        if file.record.to_folder and file.record.target:
            self.kept_targets.add(file.record.target)
        owner = file.entry_path or file.record.path.rpartition("/")[0]
        if why and owner not in self.blamed:
            self.blamed.add(owner)
            self.fail(f"{quote(owner)} was left alone, because {why}.")

    def _file(self, file: PlannedFile, step: Step) -> bool:
        """Deletes one file, and keeps count. Returns whether it worked."""
        path = file.record.path
        try:
            status = os.lstat(path)
            delete_file(self.config, file)
        except FileNotFoundError:
            if self._is_root_there(file.record.root):
                self.outcome.paths.add(path)
                self.fail(f"{quote(path)} was gone already.")
            return False
        except RootAway as error:
            self._root_is_away(file.record.root, str(error))
            return False
        except (Refused, OSError) as error:
            self.kept.add(path)
            if isinstance(error, Refused):
                self.fail(str(error))
            elif isinstance(error, NotADirectoryError):
                self.fail(f"{quote(path)} was left alone, because a folder on the way to it is something else now.")
            else:
                self.fail(f"{quote(path)} couldn't be deleted: {error.strerror}.")
            return False
        log.info("Deleted %s", clean(path))
        step.done += 1
        self.job.deleted_files += 1
        self.outcome.paths.add(path)
        others = self.names_of[file.record.key] - self.outcome.paths
        # Somebody else may have removed some of the names, or added one
        is_last = status.st_nlink <= 1 and not any(_is_file(other, file.record.key) for other in others)
        if is_last and not file.record.is_symlink:
            self.job.freed_bytes += status.st_size
        return True

    def _is_root_there(self, root: str) -> bool:
        """When a share goes away, its mount point stays as an empty folder. Then nothing in it has been deleted."""
        key = self.plan.roots.get(root)
        if key is None or _is_file(root, key):
            return True
        self._root_is_away(root, f"{quote(root)} isn't the same folder any more. Is the share mounted?")
        return False

    def _root_is_away(self, root: str, message: str) -> None:
        if root not in self.away:
            self.away.add(root)
            self.fail(f"{message} The rest of what is there was left alone.")

    def _folder(self, folder: str) -> None:
        if self.executor.stop.is_set() or top_of(folder, self.away):
            return
        if any(top_of(target, {folder}) for target in self.kept_targets):
            self.kept.add(folder)
            return
        try:
            delete_folder(self.config, folder)
        except FileNotFoundError:
            return
        except OSError as error:
            self.kept.add(folder)
            if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                self.fail(f"The folder {quote(folder)} couldn't be deleted: {error.strerror}.")
            elif left := self._unexpected(folder):
                self.fail(f"The folder {quote(folder)} was kept, because it has something new in it: {names(left)}.")
        except Refused as error:
            self.kept.add(folder)
            self.fail(str(error))
        except RootAway as error:
            root = self.config.root_of(folder)
            self._root_is_away(root.path if root else folder, str(error))

    def _unexpected(self, folder: str) -> list[str]:
        """What is left in a folder, apart from what there already is an error about."""
        try:
            left = os.listdir(folder)
        except OSError:
            return []
        planned = {file.record.path for file in self.plan.files}
        return [
            name for name in sorted(left) if f"{folder}/{name}" not in self.kept and f"{folder}/{name}" not in planned
        ]

    def _rescan(self) -> None:
        """If this fails, everything is still deleted. Plex finds out by itself the next time it scans."""
        library = {file.record.path for file in self.plan.files if file.place == "library"}
        if not library & self.outcome.paths:
            return
        step = self._step("plex")
        if step is None or self.executor.plex is None:
            return
        in_a_row = 0
        problems: dict[str, None] = {}
        for section, folder in self.plan.rescan:
            try:
                self.executor.plex.rescan(section, folder)
            except Exception as error:
                if not isinstance(error, SourceError):
                    log.exception("Plex couldn't be asked about %s", clean(folder))
                problems[str(error) if isinstance(error, SourceError) else f"Plex can't scan {quote(folder)}."] = None
                in_a_row += 1
                # It is down, and waiting for it once for each title would take forever
                if in_a_row == MOST_RESCANS_FAILED:
                    break
            else:
                in_a_row = 0
                step.done += 1
        for problem in problems:
            self._say(f"{problem} The files are deleted, but Plex will show them until it scans its libraries.")
        step.state = "failed" if problems else "done"


def _in_use(ours: Iterable[str], data: TorrentData) -> dict[str, str]:
    """Which of our downloads and files the torrents use, and the name of one that does."""
    by_name: dict[str, list[str]] = defaultdict(list)
    by_fold: dict[str, list[str]] = defaultdict(list)
    for path in ours:
        for name in spellings(path):
            by_name[name].append(path)
            by_fold[fold(name)].append(path)
    found: dict[str, str] = {}
    for torrent in data.torrents:
        for path in torrent.paths(data.incomplete_folder):
            for mine in by_name.get(nfc(path), ()):
                found[mine] = torrent.name
            # On an SMB share, DL/Radarr is DL/radarr. Elsewhere they are two folders
            for mine in by_fold.get(fold(path), ()):
                if mine not in found and _is_same(path, mine):
                    found[mine] = torrent.name
    return found


def _is_same(one: str, other: str) -> bool:
    try:
        return os.path.samestat(os.lstat(one), os.lstat(other))
    except FileNotFoundError:
        return False
    except OSError:  # Then we can't know
        return True
