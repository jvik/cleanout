"""Transmission's RPC, as in version 4.0.5.

https://github.com/transmission/transmission/blob/4.0.5/docs/rpc-spec.md
"""

import os
import threading
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import Service
from ..models import Torrent, TorrentData, TorrentState
from ..scanner import NOTHING_THERE, THREADS, symlinks_on_the_way
from . import HttpSource, SourceError

SESSION_HEADER = "X-Transmission-Session-Id"

FIELDS = [
    "activityDate",
    "addedDate",
    "downloadDir",
    "error",
    "errorString",
    "hashString",
    "labels",
    "name",
    "percentDone",
    "rateUpload",
    "secondsSeeding",
    "sizeWhenDone",
    "status",
    "trackers",
    "uploadedEver",
]

STATES: dict[int, TorrentState] = {
    0: "stopped",
    1: "checking",
    2: "checking",
    3: "queued",
    4: "downloading",
    5: "queued",
    6: "seeding",
}
TRACKER_WARNING = 1  # The torrent works. The other errors are from a tracker that refuses, or from the disk


class Transmission(HttpSource):
    label = "Transmission"
    credentials = "the user name, the password and its list of allowed addresses"

    def __init__(self, service: Service, transport: httpx.BaseTransport | None = None) -> None:
        auth = httpx.BasicAuth(service.username, service.secret) if service.username else None
        super().__init__(service, auth=auth, transport=transport)
        self._session_id = ""
        # The lists of files are most of the data and hardly ever change, so they are only asked for once
        self._files: dict[str, _Files] = {}
        self._lock = threading.Lock()

    def call(self, method: str, arguments: dict[str, Any]) -> dict[str, Any]:
        body = {"method": method, "arguments": arguments}
        response = self.request("POST", json=body, headers={SESSION_HEADER: self._session_id})
        if response.status_code == 409 and SESSION_HEADER in response.headers:
            self._session_id = response.headers[SESSION_HEADER]
            response = self.request("POST", json=body, headers={SESSION_HEADER: self._session_id})
        answer = self.decode(self.check(response))
        if not isinstance(answer, dict) or answer.get("result") != "success":
            result = answer.get("result") if isinstance(answer, dict) else answer
            raise SourceError(f"Transmission couldn't do {method}: {result}")
        arguments = answer.get("arguments", {})
        return arguments if isinstance(arguments, dict) else {}

    def fetch(self, all_files: bool = False) -> TorrentData:
        """All the torrents. `all_files` asks for the lists of files again too, and where each file really is."""
        session = self.call("session-get", {"fields": ["incomplete-dir", "incomplete-dir-enabled"]})
        rows = self._torrents({"fields": FIELDS})
        # Many torrents have the same one, and each takes a few round trips to the NAS
        ours = {folder: self._ours(folder) for folder in {row["downloadDir"] for row in rows}}
        with self._lock:
            known = {} if all_files else self._files
            files: dict[str, _Files] = {}
            missing: dict[str, str] = {}  # With their downloadDir
            for row in rows:
                # Renaming or moving a torrent changes these. Magnets have no files until the metadata is there
                version = (row["name"], row["downloadDir"], row["sizeWhenDone"], row["percentDone"] >= 1)
                cached = known.get(row["hashString"])
                if cached and cached.version == version and cached.names:
                    files[row["hashString"]] = cached
                else:
                    missing[row["hashString"]] = row["downloadDir"]
                    files[row["hashString"]] = _Files(version)
            for start in range(0, len(missing), 500):
                hashes = list(missing)[start : start + 500]
                for row in self._torrents({"ids": hashes, "fields": ["hashString", "files"]}):
                    if row["hashString"] in files:
                        files[row["hashString"]].names = [file["name"] for file in row["files"]]
            for row in rows:
                # Only a magnet that has just been added has none. Otherwise it would seem to use nothing of ours
                if not files[row["hashString"]].names and (row["percentDone"] >= 1 or row["sizeWhenDone"]):
                    raise SourceError(f"Transmission didn't say which files “{row['name']}” has. Try again.")
            self._find_elsewhere([(files[hash_], folder) for hash_, folder in missing.items()], ours)
            self._files = files

        incomplete = session.get("incomplete-dir") if session.get("incomplete-dir-enabled") else None
        return TorrentData(
            [self._torrent(row, ours[row["downloadDir"]], files[row["hashString"]]) for row in rows],
            self._ours(incomplete) if incomplete else None,
        )

    def _ours(self, folder: str) -> str:
        """Our path, without symlinks, `..` and `//`, so that it can be compared with what is found on the disk."""
        path = self.path_map.ours(folder)
        return _real(path) if os.path.isabs(path) else path

    def _find_elsewhere(self, torrents: list[tuple[_Files, str]], ours: dict[str, str]) -> None:
        """The folders in a torrent can be symlinks too, or `..`. Then its files have another path on the disk."""
        paths = {self.path_map.ours(folder) for _, folder in torrents}
        paths |= {_around(ours[folder], name) for torrent, folder in torrents for name in torrent.names}
        folders = [path for path in paths if os.path.isabs(path)]
        with ThreadPoolExecutor(THREADS, thread_name_prefix="torrents") as pool:
            passed = dict(zip(folders, pool.map(_passed, folders), strict=True))
        for torrent, folder in torrents:
            # The symlinks to its folder. Where that leads is known already
            found = dict.fromkeys(passed.get(self.path_map.ours(folder), ("", []))[1])
            for name in torrent.names:
                around = _around(ours[folder], name)
                real, symlinks = passed.get(around, (around, []))
                found |= dict.fromkeys(symlinks)
                if real != around:
                    found[f"{real}/{name.rpartition('/')[2]}"] = None
            torrent.elsewhere = list(found)

    def _torrents(self, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        rows = self.call("torrent-get", arguments).get("torrents")
        if not isinstance(rows, list):
            raise SourceError("Transmission answered without a list of torrents.")
        return rows

    def _torrent(self, row: dict[str, Any], folder: str, files: _Files) -> Torrent:
        state = STATES.get(row["status"], "error")
        if row["error"] not in (0, TRACKER_WARNING):
            state = "error"
        # Only the host names, because the rest of the address has a personal key in it
        hosts = [urlsplit(tracker["announce"]).hostname for tracker in row["trackers"]]
        return Torrent(
            hash=row["hashString"].lower(),
            name=row["name"],
            state=state,
            error=(row["errorString"] or "Unknown error") if row["error"] else None,
            progress=row["percentDone"],
            uploaded=row["uploadedEver"],
            size=row["sizeWhenDone"],
            seeding_seconds=row["secondsSeeding"],
            upload_rate=row["rateUpload"],
            added_at=row["addedDate"],
            last_active_at=row["activityDate"],
            trackers=list(dict.fromkeys(host for host in hosts if host)),
            labels=row["labels"],
            folder=folder,
            files=files.names,
            elsewhere=files.elsewhere,
        )

    def remove(self, hashes: Collection[str]) -> None:
        """Takes the torrents out of Transmission. The files stay where they are."""
        # Without ids, Transmission takes it to mean all of them
        if not hashes or not all(hashes):
            raise ValueError("Refusing to remove torrents without saying which")
        self.call("torrent-remove", {"ids": sorted(hashes), "delete-local-data": False})

    def hashes(self) -> set[str]:
        """Of all its torrents. Asked only for some, it couldn't show whether it has loaded them yet after a start."""
        return {row["hashString"].lower() for row in self._torrents({"fields": ["hashString"]})}


@dataclass(slots=True)
class _Files:
    """What a torrent has."""

    version: tuple[Any, ...]
    names: list[str] = field(default_factory=list)
    elsewhere: list[str] = field(default_factory=list)  # See Torrent


def _around(folder: str, name: str) -> str:
    return f"{folder}/{name}".rpartition("/")[0]


def _real(path: str) -> str:
    """Where a folder really is. One that isn't there has the path that it would have."""
    try:
        return os.path.realpath(path, strict=True)
    except OSError as error:
        if error.errno in NOTHING_THERE:
            return os.path.realpath(path)
        raise _unknown(path, error) from error


def _passed(path: str) -> tuple[str, list[str]]:
    """Where a folder really is, and the symlinks on the way to it."""
    real = _real(path)
    if real == path:
        return real, []
    try:
        return real, list(symlinks_on_the_way(path))
    except OSError as error:
        if error.errno in NOTHING_THERE:
            return real, []
        raise _unknown(path, error) from error


def _unknown(path: str, error: OSError) -> SourceError:
    """Without this, a torrent that uses our files through a symlink would seem to be somewhere else."""
    return SourceError(f"Transmission has files in {path}, and that folder can't be read: {error.strerror}.")
