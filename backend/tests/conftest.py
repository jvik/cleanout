"""A small NAS in a temporary folder, and services that answer like the real ones.

The files are real, with real hard links, but sparse. The services are faked at the HTTP level, so that the
clients are tested too.
"""

import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from cleanout import library, scanner
from cleanout.config import Config, parse
from cleanout.names import top_of
from cleanout.scanner import Listing
from cleanout.sources.arr import Arr
from cleanout.sources.plex import Plex
from cleanout.sources.seerr import Seerr
from cleanout.sources.transmission import Transmission
from cleanout.state import Clients, Problem, State

MB = 1_000_000
GB = 1000 * MB

LIBRARIES = (
    ("Movies", "movie", "movies"),
    ("Kids", "movie", "kids"),
    ("Shows", "tv", "shows"),
    ("Courses", "other", "courses"),
)


class FakeTransmission:
    def __init__(self) -> None:
        self.torrents: dict[str, dict[str, Any]] = {}
        self.session = "first"
        self.down = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.incomplete: str | None = None
        self.before: Callable[[str], None] = lambda method: None  # Lets a test change something in the middle
        self.keeps: set[str] = set()  # Torrents that it refuses to let go

    def add(self, folder: str | Path, files: Iterable[str], size: int, **more: Any) -> str:
        files = list(files)
        hash_ = f"{len(self.torrents) + 1:040x}"
        ratio = more.pop("ratio", 2.0)
        self.torrents[hash_] = {
            "activityDate": 1_760_000_000,
            "addedDate": 1_750_000_000,
            "downloadDir": str(folder),
            "error": 0,
            "errorString": "",
            "files": [{"name": name, "length": 1, "bytesCompleted": 1} for name in files],
            "hashString": hash_,
            "labels": [],
            "name": files[0].partition("/")[0] if files else "magnet",
            "percentDone": 1,
            "rateUpload": 0,
            "secondsSeeding": 100 * 86400,
            "sizeWhenDone": size,
            "status": 6,
            "trackers": [{"announce": "https://tracker.example:443/secret-passkey/announce"}],
            "uploadedEver": int(size * ratio),
            **more,
        }
        return hash_

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.before(body["method"])
        if self.down:
            raise httpx.ConnectError("Connection refused")
        if request.headers.get("X-Transmission-Session-Id") != self.session:
            return httpx.Response(409, headers={"X-Transmission-Session-Id": self.session}, text="<h1>409</h1>")
        arguments = body["arguments"]
        self.calls.append((body["method"], arguments))
        return httpx.Response(200, json={"result": "success", "arguments": self.answer(body["method"], arguments)})

    def answer(self, method: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if method == "session-get":
            return {"incomplete-dir": self.incomplete or "/incomplete", "incomplete-dir-enabled": bool(self.incomplete)}
        # As in the real one: without ids it means all of them
        ids = arguments.get("ids", list(self.torrents))
        if method == "torrent-get":
            fields = arguments["fields"]
            return {"torrents": [{f: self.torrents[i][f] for f in fields} for i in ids if i in self.torrents]}
        assert method == "torrent-remove"
        assert arguments["delete-local-data"] is False
        for id_ in ids:
            if id_ not in self.keeps:
                self.torrents.pop(id_, None)
        return {}


class FakeArr:
    """Radarr or Sonarr."""

    def __init__(self, app: str) -> None:
        self.kind = "movie" if app == "radarr" else "series"
        self.titles: dict[int, dict[str, Any]] = {}
        self.history: list[dict[str, Any]] = []
        self.folders: list[str] = []
        self.episode_files: list[dict[str, Any]] = []
        self.down = False
        self.requests: list[httpx.Request] = []

    def add(self, name: str, path: str | Path, year: int = 2000, monitored: bool = True, **more: Any) -> int:
        id_ = len(self.titles) + 1
        title = {"id": id_, "title": name, "year": year, "path": str(path), "monitored": monitored, **more}
        self.titles[id_] = title
        return id_

    def imported(self, title: int, hash_: str, event: str = "downloadFolderImported") -> None:
        id_ = len(self.history) + 1
        row = {"id": id_, "date": f"2026-01-{id_ // 1440 + 1:02}T{id_ // 60 % 24:02}:{id_ % 60:02}:00Z"}
        self.history.append(row | {"eventType": event, "downloadId": hash_.upper(), f"{self.kind}Id": title})

    def grabbed(self, title: int, hash_: str, indexer: Any, **more: Any) -> None:
        self.imported(title, hash_, "grabbed")
        # What else is in there can have the passkey in it
        data = {"indexer": indexer, "downloadUrl": "https://tracker.example/dl?passkey=secret-passkey"}
        self.history[-1] |= {"data": data, **more}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503, text="Starting up")
        if request.headers.get("X-Api-Key") != "key":
            return httpx.Response(401, json={"error": "Unauthorized"})
        query = {key: values[-1] for key, values in parse_qs(request.url.query.decode()).items()}
        path = request.url.path
        if path == f"/api/v3/{self.kind}":
            return httpx.Response(200, json=list(self.titles.values()))
        if path == "/api/v3/rootfolder":
            return httpx.Response(200, json=[{"id": 1, "path": folder} for folder in self.folders])
        if path == "/api/v3/episodefile":
            files = [file for file in self.episode_files if str(file["seriesId"]) == query["seriesId"]]
            return httpx.Response(200, json=files)
        if path == "/api/v3/history":
            assert query["sortKey"] == "date"
            assert query["sortDirection"] == "descending"
            rows = sorted(self.history, key=lambda row: row["date"], reverse=True)
            size = int(query["pageSize"])
            start = (int(query["page"]) - 1) * size
            return httpx.Response(200, json={"totalRecords": len(rows), "records": rows[start : start + size]})
        match = re.fullmatch(rf"/api/v3/{self.kind}/(\d+)", path)
        assert match, path
        id_ = int(match[1])
        if id_ not in self.titles:
            return httpx.Response(404, json={"message": "NotFound"})
        if request.method == "DELETE":
            assert query["deleteFiles"] == "false"
            del self.titles[id_]
            return httpx.Response(200, json={})
        if request.method == "PUT":
            self.titles[id_] = json.loads(request.content)
            return httpx.Response(202, json=self.titles[id_])
        return httpx.Response(200, json=self.titles[id_])


class FakePlex:
    def __init__(self) -> None:
        self.sections: list[dict[str, Any]] = []
        self.items: dict[str, dict[int, list[dict[str, Any]]]] = {}
        self.history: list[dict[str, Any]] = []
        self.accounts = [{"id": 0, "name": ""}, {"id": 1, "name": "owner"}, {"id": 2, "name": "mathilde"}]
        self.down = False
        self.refuses: set[str] = set()  # Folders that it can't scan
        self.asked = 0
        self.rescans: list[tuple[str, str]] = []

    def section(self, key: str, type_: str, path: str | Path) -> None:
        self.sections.append({"key": key, "type": type_, "title": key, "Location": [{"id": 1, "path": str(path)}]})
        self.items[key] = {1: [], 2: [], 4: []}

    def add(self, section: str, type_: int, *files: str | Path, **more: Any) -> str:
        key = str(sum(len(rows) for types in self.items.values() for rows in types.values()) + 100)
        media = [{"Part": [{"file": str(file)}]} for file in files]
        row = {"ratingKey": key, "title": key, "addedAt": 1_700_000_000, "Media": media}
        self.items[section][type_].append(row | more)
        return key

    def viewed(self, key: str, account: int, at: int) -> None:
        number = len(self.history) + 1
        self.history.append({"historyKey": f"/h/{number}", "ratingKey": key, "accountID": account, "viewedAt": at})

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        if self.down:
            raise httpx.ReadTimeout("Too slow")
        if request.headers.get("X-Plex-Token") != "token":
            return httpx.Response(401, text="<html>Unauthorized</html>")
        query = {key: values[-1] for key, values in parse_qs(request.url.query.decode()).items()}
        path = request.url.path
        rows: list[dict[str, Any]]
        if path == "/accounts":
            return httpx.Response(200, json={"MediaContainer": {"Account": self.accounts}})
        if path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": self.sections}})
        if path == "/status/sessions/history/all":
            rows = sorted(self.history, key=lambda row: -row["viewedAt"])
        elif match := re.fullmatch(r"/library/sections/(\w+)/refresh", path):
            if query["path"] in self.refuses:
                return httpx.Response(500)
            self.rescans.append((match[1], query["path"]))
            return httpx.Response(200)
        else:
            match = re.fullmatch(r"/library/sections/(\w+)/all", path)
            assert match, path
            rows = self.items[match[1]][int(query["type"])]
            if query.get("includeGuids") != "1":  # Left out unless asked for
                rows = [{key: value for key, value in row.items() if key != "Guid"} for row in rows]
        start = int(request.headers["X-Plex-Container-Start"])
        page = rows[start : start + int(request.headers["X-Plex-Container-Size"])]
        container = {"size": len(page), "totalSize": len(rows), "offset": start}
        return httpx.Response(200, json={"MediaContainer": container | ({"Metadata": page} if page else {})})


class FakeSeerr:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.down = False
        self.asked = 0

    def ask(
        self,
        who: str | None,
        kind: str,
        tmdb: int | None = None,
        tvdb: int | None = None,
        seasons: Iterable[int] = (),
        plex_id: int | None = None,
        plex_name: str | None = None,
        **more: Any,
    ) -> None:
        """Without a name, Seerr shows the e-mail address."""
        number = len(self.rows) + 1
        email = f"secret{number}@example.org"
        person = {"id": number, "email": email, "username": who, "plexUsername": plex_name, "plexId": plex_id}
        row = {
            "id": number,
            "status": 2,
            "type": kind,
            "createdAt": f"2026-01-01T{number // 60 % 24:02}:{number % 60:02}:00.000Z",
            "media": {"id": number, "mediaType": kind, "tmdbId": tmdb, "tvdbId": tvdb},
            "requestedBy": person | {"displayName": who or plex_name or email},
            "seasons": [{"id": n, "seasonNumber": n, "status": 2} for n in seasons],
        }
        self.rows.append(row | more)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        assert request.method == "GET"
        if self.down:
            raise httpx.ConnectError("Connection refused")
        if request.headers.get("X-Api-Key") != "seerr-key":
            return httpx.Response(403, json={"status": 403, "error": "You do not have permission"})
        assert request.url.path == "/api/v1/request"
        query = {key: values[-1] for key, values in parse_qs(request.url.query.decode()).items()}
        assert query["sort"] == "added"
        rows = sorted(self.rows, key=lambda row: (row["createdAt"], row["id"]), reverse=True)
        skip, take = int(query["skip"]), int(query["take"])
        info = {"pages": -(-len(rows) // take), "pageSize": take, "results": len(rows), "page": skip // take + 1}
        return httpx.Response(200, json={"pageInfo": info, "results": rows[skip : skip + take]})


type Tree = dict[str, tuple[Any, ...]]


class Nas:
    """The folders, the services, and the app that looks at them."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(os.path.realpath(folder))
        self.share = self.folder / "share"
        self.dl = self.share / "DL"
        for _, _, path in LIBRARIES:
            (self.share / path).mkdir(parents=True)
        for container in ("radarr", "sonarr"):
            (self.dl / container).mkdir(parents=True)
        self.data = self.folder / "data"
        self.data.mkdir()
        self.transmission = FakeTransmission()
        self.radarr = FakeArr("radarr")
        self.sonarr = FakeArr("sonarr")
        self.plex = FakePlex()
        self.seerr = FakeSeerr()
        self.config = self.make_config()
        self._state: State | None = None

    def make_config(self, **changes: Any) -> Config:
        data = {
            "share": str(self.share),
            "libraries": [{"name": n, "kind": k, "path": p, "plex_path": f"/plex/{p}"} for n, k, p in LIBRARIES],
            "downloads": [{"path": "DL", "containers": ["radarr", "sonarr"], "exclude": ["excluded"]}],
            "transmission": {"url": "http://transmission/rpc", "username": "user"},
            "plex": {"url": "http://plex"},
            "radarr": {"url": "http://radarr"},
            "sonarr": {"url": "http://sonarr"},
            "seerr": {"url": "http://seerr"},
            "allow_delete": True,
        }
        environ = {
            "CLEANOUT_TRANSMISSION_PASSWORD": "transmission-password",
            "CLEANOUT_PLEX_TOKEN": "token",
            "CLEANOUT_RADARR_API_KEY": "key",
            "CLEANOUT_SONARR_API_KEY": "key",
            "CLEANOUT_SEERR_API_KEY": "seerr-key",
        }
        return parse(data | changes, environ)

    # ---- Files ----

    def file(self, path: str | Path, size: int = 1000) -> Path:
        full = self.share / path
        full.parent.mkdir(parents=True, exist_ok=True)
        with open(full, "xb") as file:
            file.truncate(size)
        return full

    def link(self, source: str | Path, path: str | Path) -> Path:
        full = self.share / path
        full.parent.mkdir(parents=True, exist_ok=True)
        os.link(self.share / source, full)
        return full

    def symlink(self, target: str | Path, path: str | Path) -> Path:
        full = self.share / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.symlink_to(self.share / target)
        return full

    def torrent(self, entry: str | Path, **more: Any) -> str:
        """A torrent with everything in a download, which is given by its path below the share."""
        full = self.share / entry
        found = [full] if full.is_file() else sorted(p for p in full.rglob("*") if p.is_file())
        size = sum(path.stat().st_size for path in found)
        return self.transmission.add(full.parent, [str(p.relative_to(full.parent)) for p in found], size, **more)

    def film(
        self, name: str = "Heat", year: int = 1995, size: int = 10 * GB, folder: str = "movies", dl: str = "DL/radarr"
    ) -> tuple[str, str]:
        """A film as Radarr leaves it: downloaded, and hard linked into the library. Returns both folders."""
        title = f"{folder}/{name} ({year})"
        entry = f"{dl}/{name.replace(' ', '.')}.{year}.1080p.BluRay.x264-GRP"
        source = self.file(f"{entry}/{name.lower()}.mkv", size)
        self.file(f"{entry}/release.nfo", 500)
        self.link(source, f"{title}/{name} ({year}) Bluray-1080p.mkv")
        self.file(f"{title}/poster.jpg", 2000)
        return title, entry

    def tree(self) -> Tree:
        """Everything there is, also outside the share. What a delete did is the difference between two of these."""
        found: Tree = {}
        for folder, folders, files in os.walk(self.folder):
            if folder == str(self.data):
                continue
            for name in folders + files:
                path = os.path.join(folder, name)
                status = os.lstat(path)
                target = os.readlink(path) if os.path.islink(path) else None
                size = None if name in folders and target is None else status.st_size
                found[path] = (status.st_ino, status.st_mode, size, target)
        found.pop(str(self.data))
        return found

    def used(self) -> int:
        """What the files take up, each counted once."""
        return sum({ino: size for ino, _, size, target in self.tree().values() if size and target is None}.values())

    # ---- The app ----

    @property
    def clients(self) -> Clients:
        config = self.config

        def transport(fake: Any) -> httpx.MockTransport:
            return httpx.MockTransport(fake.handle)

        return Clients(
            Transmission(config.transmission, transport(self.transmission)) if config.transmission else None,
            Plex(config.plex, transport(self.plex)) if config.plex else None,
            {
                app: Arr(app, service, transport(fake))  # type: ignore[arg-type]
                for app, service, fake in (
                    ("radarr", config.radarr, self.radarr),
                    ("sonarr", config.sonarr, self.sonarr),
                )
                if service
            },
            Seerr(config.seerr, transport(self.seerr)) if config.seerr else None,
        )

    @property
    def state(self) -> State:
        if self._state is None:
            self._state = State(self.config, str(self.data), self.clients, settle_seconds=0)
        return self._state

    def configure(self, **changes: Any) -> None:
        """Only for plain fields such as allow_delete."""
        self.config = replace(self.config, **changes)
        self._state = None

    def without(self, *services: str) -> None:
        self.configure(**dict.fromkeys(services))

    def scan(self) -> library.Catalog:
        """What the threads do, one after the other."""
        self.state.refresh_files()
        assert self.state.scan.error is None
        self.state.refresh_torrents()
        self.state.refresh_services()
        assert self.state.catalog
        return self.state.catalog

    def was_on_another_device(self, *paths: str) -> None:
        """As if the last scan had found what is there on another mount than now."""
        tops = {str(self.share / path) for path in paths}
        records = self.state.files or []
        self.state.files = [r._replace(dev=r.dev + 1) if top_of(r.path, tops) else r for r in records]
        self.state.rebuild()

    def titles(self) -> dict[str, dict[str, Any]]:
        """As the page gets them, by their path below the share."""
        found = json.loads(self.state.titles_json())["titles"]
        return {os.path.relpath(title["path"], self.share): title for title in found}

    def title(self, path: str | Path) -> dict[str, Any]:
        return self.titles()[str(path)]

    def detail(self, path: str | Path) -> dict[str, Any]:
        return self.state.detail(self.title(path)["id"])

    def plan(
        self,
        *items: str | tuple[str, list[int]],
        places: Iterable[str] = ("library",),
        shared: bool = False,
        duplicates: bool = False,
    ) -> dict[str, Any]:
        """`items` are paths of titles, or (path, seasons). `duplicates` takes only their extra folders."""
        pairs = [(item, None) if isinstance(item, str) else (item[0], frozenset(item[1])) for item in items]
        wanted = [(self.title(path)["id"], seasons) for path, seasons in pairs]
        return self.state.plan(wanted, places, shared, duplicates)  # type: ignore[arg-type]

    def carry_out(self, plan: dict[str, Any], before_job: Callable[[], Any] | None = None) -> dict[str, Any]:
        """Confirms a plan and waits for the job. If it is refused, the answer looks like a job that did nothing.

        `before_job` is for a change that comes too late for the new look at everything."""
        run = State._run_job.__get__(self.state)

        def run_after_change(*args: Any) -> None:
            if before_job:
                before_job()
            run(*args)

        self.state._run_job = run_after_change  # type: ignore[method-assign]
        try:
            job = self.state.start_delete(plan["id"])
        except Problem as problem:
            assert problem.status == 409
            return {"state": "refused", "errors": [str(problem)], "freed_bytes": 0, "deleted_files": 0, "steps": []}
        assert self.state._job_thread
        self.state._job_thread.join(30)
        return self.state.job_view(job["id"])

    def delete(
        self,
        *items: str | tuple[str, list[int]],
        places: Iterable[str] = ("library",),
        shared: bool = False,
        duplicates: bool = False,
    ) -> dict[str, Any]:
        """Plans, deletes, and checks that the plan was right about the files, the folders and the space."""
        plan = self.plan(*items, places=places, shared=shared, duplicates=duplicates)
        assert plan["blockers"] == []
        before, used = self.tree(), self.used()
        job = self.carry_out(plan)
        after = self.tree()
        gone = {path for path, entry in before.items() if path not in after and entry[2] is not None}
        assert gone == {file["path"] for file in plan["files"]}
        assert before.keys() - after.keys() - gone == set(plan["folders"])
        assert {path: entry for path, entry in before.items() if path in after} == after
        assert (job["state"], job["errors"]) == ("done", [])
        assert used - self.used() == plan["freed_bytes"] == job["freed_bytes"]
        assert job["deleted_files"] == len(gone)
        return plan

    def exists(self, path: str | Path) -> bool:
        return os.path.lexists(self.share / path)


@pytest.fixture
def nas(tmp_path: Path) -> Nas:
    return Nas(tmp_path)


@pytest.fixture
def records(nas: Nas) -> Callable[[], list[scanner.FileRecord]]:
    return lambda: scanner.scan(nas.config, Listing(), lambda count: None).files


def codes(plan: dict[str, Any]) -> list[str]:
    return [message["code"] for message in plan["messages"]]


def said(plan: dict[str, Any], code: str) -> str:
    """The message with this code, of which there must be exactly one."""
    messages = [message["message"] for message in plan["messages"] if message["code"] == code]
    assert len(messages) == 1, plan["messages"]
    return messages[0].replace("\u00a0", " ")
