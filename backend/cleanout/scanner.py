"""Reads the folders. Only names and `lstat`: never the contents, and never through a symlink.

Anything that can't be read is unknown, not empty or gone. So everything here either gives the whole truth or raises
`ScanError`. Only what has just been removed is left out.
"""

import errno
import os
import stat
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .config import Config, same_folder
from .models import FileKey, FileRecord
from .names import nfc, top_of
from .text import quote

# Each call is a round trip to the NAS, so the time goes to waiting
THREADS = 16
MOST_PARTS = 2000  # In a path, with all the symlinks that it passes
# A path that leads nowhere, and not only now. Any other error says nothing about what is there
NOTHING_THERE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)


class ScanError(Exception):
    """The files can't be trusted now. The message is for people."""


@dataclass(slots=True)
class Listing:
    files: list[FileRecord] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    folder_at: dict[FileKey, str] = field(default_factory=dict)  # The same folders, by which one each is
    ignored: list[str] = field(default_factory=list)  # Folders with a name that is ignored
    excluded: list[str] = field(default_factory=list)  # Folders and files that are never touched
    # What is in the ignored folders, only for what may be deleted as a whole
    ignored_files: list[FileRecord] = field(default_factory=list)
    ignored_folders: list[str] = field(default_factory=list)
    roots: dict[str, FileKey] = field(default_factory=dict)  # Which folder each configured folder was


def _by_root(records: Iterable[FileRecord]) -> dict[str, list[FileRecord]]:
    """The configured folders that have files, and those files."""
    found: dict[str, list[FileRecord]] = {}
    for record in records:
        found.setdefault(record.root, []).append(record)
    return found


def scan(config: Config, had: Listing, progress: Callable[[int], None]) -> Listing:
    """Everything in the configured folders. `had`: the files and roots that were there the last time."""
    before = check_roots(config, had)
    listing = _walk(config, [root.path for root in config.roots], progress)
    listing.roots = before
    _check_empty(config, had, before.keys() - _by_root(listing.files).keys(), before)
    for root in config.roots:
        # Each volume in Docker can lead anywhere, so the paths don't show it
        if inside := listing.folder_at.get(before[root.path]):
            raise ScanError(
                f"{root.label} ({root.path}) is the same folder as {quote(inside)}, which is inside another one. Then "
                "the last name of a file would look like one of two. Each folder must be on its own."
            )
    # When a share goes away in the middle, its mount point is an empty folder, and all that was left to read is missing
    after = check_roots(config, listing)
    for root in config.roots:
        if before[root.path] != after[root.path]:
            raise ScanError(
                f"{root.label} ({root.path}) became another folder while it was read. Is the share mounted?"
            )
    return listing


def check_roots(config: Config, had: Listing) -> dict[str, FileKey]:
    """Raises if the share seems to be away. Then it must not look as if everything has been deleted.

    Returns which folder each of them is, to notice if that changes."""
    found: dict[str, FileKey] = {}
    empty: set[str] = set()
    for root in config.roots:
        try:
            status = os.lstat(root.path)
            if not stat.S_ISDIR(status.st_mode) or os.path.realpath(root.path) != root.path:
                raise ScanError(
                    f"{root.label} ({root.path}) isn't a normal folder any more. Restart Cleanout to use it."
                )
            found[root.path] = (status.st_dev, status.st_ino)
            with os.scandir(root.path) as entries:
                if all(nfc(entry.name) in config.ignore for entry in entries):
                    empty.add(root.path)
        except FileNotFoundError as error:
            raise ScanError(f"{root.label} isn't there: {root.path}. Is the share mounted?") from error
        except OSError as error:
            raise ScanError(_unreadable(root.label, error)) from error
    _check_empty(config, had, empty, found)
    # Again, because something can be mounted after the start
    if problem := same_folder(config.roots):
        raise ScanError(problem)
    return found


def _check_empty(config: Config, had: Listing, empty: Collection[str], now: Mapping[str, FileKey]) -> None:
    """Raises if a folder that had files is empty, unless it is sure that it is still the same folder.

    It is if it has the inode that it had, and another folder was on the same device, still is, and has one of the
    files that it had. A new file is no proof: a download client can write to the local disk while the share is away.
    The devices are only compared with each other, because a share gets another number when it is mounted again."""
    had_files = _by_root(had.files) if empty else {}
    for root in config.roots:
        if root.path not in empty or root.path not in had_files:
            continue
        devices = {record.dev for record in had_files[root.path]}
        # A volume on the NAS that is locked leaves an empty folder on the same device. What an old cache doesn't say
        # isn't known
        is_same = root.path in had.roots and had.roots[root.path][1] == now[root.path][1]
        is_mounted = len(devices) == 1 and any(
            now[other][0] == now[root.path][0]
            and {record.dev for record in had_files[other]} == devices
            and any(is_still_there(record) for record in had_files[other])
            for other in had_files.keys() - set(empty)
        )
        if not (is_same and is_mounted):
            raise ScanError(
                f"{root.label} ({root.path}) is empty, but had files before. The share may be away. If you emptied it "
                "yourself, delete cache.json in Cleanout's data folder and restart it."
            )


def is_still_there(record: FileRecord) -> bool:
    """Without the device, since a share gets another number when it is mounted again."""
    try:
        status = os.lstat(record.path)
    except OSError:
        return False
    return (status.st_ino, status.st_size) == (record.ino, record.size)


def _unreadable(what: str, error: OSError) -> str:
    if isinstance(error, PermissionError):
        return f"{what} can't be read: Cleanout has no permission. Give it that, or add the folder's name to `ignore`."
    return f"{what} can't be read: {error.strerror}. Is the NAS up?"


def list_again(config: Config, paths: Iterable[str], whole: Collection[str]) -> Listing:
    """A new look at some titles and downloads, each a folder or a single file. What is gone is left out.

    `whole`: those that may be deleted as a whole, with the ignored folders in them."""
    listing = Listing()
    tops: dict[str, None] = {}
    # Those around the others first, since a download can have another one in it. Each file must be listed once
    for path in sorted(paths):
        if top_of(path, tops):
            continue
        root = config.root_of(path)
        if root is None:
            raise ScanError(f"{quote(path)} is outside the configured folders.")
        try:
            status = os.lstat(path)
            if stat.S_ISDIR(status.st_mode):
                tops[path] = None
            elif record := make_record(path, root.path, status):
                listing.files.append(record)
        except FileNotFoundError, NotADirectoryError:
            continue
        except OSError as error:
            raise ScanError(_unreadable(quote(path), error)) from error
    below = _walk(config, list(tops))
    listing.files += below.files
    listing.folders = [*tops, *below.folders]
    listing.ignored = below.ignored
    listing.excluded = below.excluded

    going = [path for path in below.ignored if top_of(path, whole)]
    inside = _walk(config, going, also_ignored=True)
    listing.ignored_files = inside.files
    listing.ignored_folders = going + inside.folders
    listing.excluded += inside.excluded
    return listing


def read_again(records: Iterable[FileRecord]) -> list[FileRecord]:
    """The same names as they are now, without those that are gone."""

    def read(record: FileRecord) -> FileRecord | None:
        try:
            return make_record(record.path, record.root, os.lstat(record.path))
        except FileNotFoundError, NotADirectoryError:
            return None
        except OSError as error:
            raise ScanError(_unreadable(quote(record.path), error)) from error

    with ThreadPoolExecutor(THREADS, thread_name_prefix="scan") as pool:
        return [record for record in pool.map(read, records) if record]


def make_record(path: str, root: str, status: os.stat_result) -> FileRecord | None:
    mode = status.st_mode
    if not stat.S_ISREG(mode) and not stat.S_ISLNK(mode):
        return None
    record = FileRecord(path, root, status.st_dev, status.st_ino, status.st_size, status.st_nlink, status.st_mtime)
    return _follow(record) if stat.S_ISLNK(mode) else record


def _follow(symlink: FileRecord) -> FileRecord:
    """Where a symlink leads. It is only broken if there really is nothing there, not if the NAS doesn't answer."""
    try:
        target = os.path.realpath(symlink.path, strict=True)
        status = os.stat(target)
        return symlink._replace(
            target=target,
            to_folder=stat.S_ISDIR(status.st_mode),
            target_dev=status.st_dev,
            target_ino=status.st_ino,
            via=tuple(path for path in symlinks_on_the_way(symlink.path) if path != symlink.path),
        )
    except OSError as error:
        target = os.path.realpath(symlink.path)
        if error.errno in NOTHING_THERE:
            return symlink._replace(target=target, broken=True)
        if error.errno == errno.EACCES:
            return symlink._replace(target=target)
        raise


def symlinks_on_the_way(path: str) -> Iterator[str]:
    """Every symlink that is followed when a path that exists is opened, also those to the folders around it."""
    at = ""
    left = path.split("/")[::-1]
    for _ in range(MOST_PARTS):  # It can become a circle while we look
        if not left:
            return
        part = left.pop()
        if part in ("", "."):
            continue
        if part == "..":
            at = at.rpartition("/")[0]
            continue
        step = f"{at}/{part}"
        try:
            target = os.readlink(step)
        except OSError as error:
            if error.errno != errno.EINVAL:  # Which is what a path that isn't a symlink gives
                raise
            at = step
            continue
        yield step
        left += target.split("/")[::-1]
        if target.startswith("/"):
            at = ""


def _walk(
    config: Config, tops: list[str], progress: Callable[[int], None] = lambda count: None, also_ignored: bool = False
) -> Listing:
    """One level at a time, so that all the folders in a level can be read at once."""
    result = Listing()
    level = tops
    with ThreadPoolExecutor(THREADS, thread_name_prefix="scan") as pool:
        while level:
            below: list[str] = []
            for listing in pool.map(lambda path: _read_folder(config, path, also_ignored), level):
                result.files += listing.files
                result.ignored += listing.ignored
                result.excluded += listing.excluded
                result.folder_at |= listing.folder_at
                below += listing.folders
                progress(len(result.files))
            result.folders += below
            level = below
    return result


def _read_folder(config: Config, path: str, also_ignored: bool) -> Listing:
    listing = Listing()
    root = next(r for r in config.roots if path == r.path or path.startswith(r.path + "/"))
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if nfc(entry.path) in root.exclude:
                    listing.excluded.append(entry.path)
                    continue
                is_folder = entry.is_dir(follow_symlinks=False)
                if is_folder and nfc(entry.name) in config.ignore and not also_ignored:
                    listing.ignored.append(entry.path)
                    continue
                try:
                    status = entry.stat(follow_symlinks=False)
                except FileNotFoundError:  # Deleted while we look
                    continue
                if is_folder:
                    listing.folders.append(entry.path)
                    listing.folder_at[status.st_dev, status.st_ino] = entry.path
                elif record := make_record(entry.path, root.path, status):
                    listing.files.append(record)
    except FileNotFoundError as error:
        if path == root.path:
            raise ScanError(f"{root.label} disappeared while it was read. Is the share mounted?") from error
    except OSError as error:
        # Half a result is worse than none
        raise ScanError(_unreadable(quote(path), error)) from error
    return listing
