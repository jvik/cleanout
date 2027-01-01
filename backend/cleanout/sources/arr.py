"""Radarr and Sonarr, which share most of their v3 API."""

import re
import threading
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from ..config import Service
from ..models import AppName, ArrData, ArrTitle, positive
from ..names import nfc
from . import HttpSource, SourceError

PAGE = 1000
PAGE_OF_NEWS = 100
# Each page is work for the app, so a broken answer mustn't keep us asking
MOST_PAGES = 1000
GRABBED, IMPORTED = "grabbed", "downloadFolderImported"
_TORRENT_HASH = re.compile(r"[0-9a-f]{40}")


class Arr(HttpSource):
    def __init__(self, app: AppName, service: Service, transport: httpx.BaseTransport | None = None) -> None:
        self.app = app
        self.label = app.capitalize()
        self._titles = "/api/v3/movie" if app == "radarr" else "/api/v3/series"
        self._id_field = "movieId" if app == "radarr" else "seriesId"
        # Series id -> (what its files looked like, quality). Asking takes one request for each series
        self._qualities: dict[int, tuple[Any, str | None]] = {}
        self._lock = threading.Lock()
        super().__init__(service, headers={"X-Api-Key": service.secret}, transport=transport)

    def fetch(self, known: ArrData | None = None) -> ArrData:
        """Everything about the titles, and what is new in the history since `known`."""
        with self._lock:
            rows = self._list(self._titles)
            qualities = self._series_qualities(rows) if self.app == "sonarr" else {}
            data = ArrData(
                app=self.app,
                titles=[self._title(row, qualities) for row in rows if row.get("path")],
                folders=[self.path_map.ours(row["path"]) for row in self._list("/api/v3/rootfolder")],
            )
            self._read_history(data, known or ArrData(self.app))
            return data

    def _list(self, path: str, **options: Any) -> list[dict[str, Any]]:
        rows = self.json("GET", path, **options)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise SourceError(f"{self.label} gave an answer that Cleanout doesn't understand.")
        return rows

    def _title(self, row: dict[str, Any], qualities: dict[int, str | None]) -> ArrTitle:
        quality = qualities.get(row["id"]) if self.app == "sonarr" else _quality(row.get("movieFile") or {})
        return ArrTitle(
            app=self.app,
            id=row["id"],
            name=row["title"],
            year=row.get("year") or None,
            path=self.path_map.ours(row["path"]),
            monitored=bool(row.get("monitored")),
            quality=quality,
            ended=bool(row.get("ended")) if self.app == "sonarr" else None,
            monitored_seasons=[s["seasonNumber"] for s in row.get("seasons") or [] if s.get("monitored")],
            tmdb_id=positive(row.get("tmdbId")),
            tvdb_id=positive(row.get("tvdbId")),
        )

    def _series_qualities(self, rows: list[dict[str, Any]]) -> dict[int, str | None]:
        changed = []
        for row in rows:
            statistics = row.get("statistics") or {}
            version = (statistics.get("episodeFileCount"), statistics.get("sizeOnDisk"))
            if row["id"] not in self._qualities or self._qualities[row["id"]][0] != version:
                changed.append((row["id"], version))

        def ask(series: int) -> str | None:
            try:
                files = self._list("/api/v3/episodefile", params={"seriesId": series})
            except SourceError:
                return None  # Nice to know, but not worth losing the rest for
            return _most_common(_quality(file) for file in files)

        with ThreadPoolExecutor(4) as pool:
            for (series, version), quality in zip(changed, pool.map(ask, [c[0] for c in changed]), strict=True):
                self._qualities[series] = (version, quality)
        return {row["id"]: self._qualities[row["id"]][1] for row in rows}

    def _read_history(self, data: ArrData, known: ArrData) -> None:
        """Newest first, until something that was read the last time."""
        last = known.last_history_date
        data.history = {hash_: dict(ids) for hash_, ids in known.history.items()}
        data.indexers = dict(known.indexers)
        newest = last
        for page in range(1, MOST_PAGES):
            params: dict[str, Any] = {
                "page": page,
                "pageSize": PAGE_OF_NEWS if last else PAGE,
                "sortKey": "date",
                "sortDirection": "descending",
            }
            answer = self.json("GET", "/api/v3/history", params=params)
            rows = answer.get("records") if isinstance(answer, dict) else None
            if not isinstance(rows, list):
                raise SourceError(f"{self.label} gave an answer that Cleanout doesn't understand.")
            dates = [row["date"][:19] for row in rows]
            if page == 1 and max(dates, default="") < last:
                # Rows have disappeared. The database may be another one, where the IDs are other titles
                self._read_history(data, ArrData(self.app))
                return
            for row in rows:
                self._remember(data, row)
            newest = max([newest, *dates])
            # Rows from the very same second are read again, which does no harm
            if min(dates, default="") < last or page * params["pageSize"] >= answer.get("totalRecords", 0):
                break
        data.last_history_date = newest

    def _remember(self, data: ArrData, row: dict[str, Any]) -> None:
        hash_ = (row.get("downloadId") or "").lower()
        title = row.get(self._id_field)
        # Downloads from Usenet have other kinds of IDs
        if row.get("eventType") not in (GRABBED, IMPORTED) or not _TORRENT_HASH.fullmatch(hash_):
            return
        more = row.get("data")
        indexer = more.get("indexer") if isinstance(more, dict) else None
        if row["eventType"] == GRABBED and isinstance(indexer, str):
            indexer = indexer.strip().removesuffix("(Prowlarr)").strip()
            if indexer and row["date"] >= data.indexers.get(hash_, ("", ""))[0]:
                data.indexers[hash_] = (row["date"], indexer)
        if title:
            titles = data.history.setdefault(hash_, {})
            titles[title] = titles.get(title, False) or row["eventType"] == IMPORTED

    def remove(self, title: ArrTitle) -> bool:
        """Takes a title out of the app, for good. Returns False if it was gone already. The files stay."""
        if self._current(title) is None:
            return False
        exclusion = "addImportExclusion" if self.app == "radarr" else "addImportListExclusion"
        params = {"deleteFiles": "false", exclusion: "true"}
        self.check(self.request("DELETE", f"{self._titles}/{title.id}", params=params))
        return True

    def unmonitor(self, title: ArrTitle, seasons: Iterable[int]) -> None:
        row = self._current(title)
        if row is None:
            return
        wanted = set(seasons)
        for season in row.get("seasons", []):
            if season["seasonNumber"] in wanted:
                season["monitored"] = False
        self.check(self.request("PUT", f"{self._titles}/{title.id}", json=row))

    def _current(self, title: ArrTitle) -> dict[str, Any] | None:
        """The title as the app has it now, after making sure that the ID is still the same title."""
        response = self.request("GET", f"{self._titles}/{title.id}")
        if response.status_code == 404:
            return None
        row = self.decode(self.check(response))
        if not isinstance(row, dict) or nfc(self.path_map.ours(row.get("path") or "")) != nfc(title.path):
            raise SourceError(f"{self.label} has changed “{title.name}” since it was last asked. Scan again.")
        return row


def _quality(file: dict[str, Any]) -> str | None:
    name = ((file.get("quality") or {}).get("quality") or {}).get("name")
    return name if isinstance(name, str) else None


def _most_common(qualities: Iterable[str | None]) -> str | None:
    counted = Counter(quality for quality in qualities if quality)
    return counted.most_common(1)[0][0] if counted else None
