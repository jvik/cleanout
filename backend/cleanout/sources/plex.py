"""Plex: when things were last viewed, and by whom.

`lastViewedAt` and `viewCount` on an item belong to the owner of the token. What the others have watched is only
in the history, so both are read.
"""

import os
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_from_bytes

import httpx

from ..config import Service
from ..models import PLEX_OWNER as OWNER
from ..models import PlexData, PlexItem, PlexSection, positive
from . import HttpSource, SourceError

PAGE = 1000
FILM, SHOW, EPISODE = 1, 2, 4  # Plex's numbers for types
SECTION_TYPES = ("movie", "show")


@dataclass(slots=True)
class _Views:
    by_others: int = 0
    by_owner: int = 0
    last_at: int = 0
    last_by: int | None = None
    accounts: set[int] = field(default_factory=set)


class Plex(HttpSource):
    label = "Plex"
    credentials = "the token"

    def __init__(self, service: Service, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(service, headers={"X-Plex-Token": service.secret}, transport=transport)

    def fetch(self, libraries: list[str]) -> PlexData:
        """What Plex has in our library folders."""
        accounts = {a["id"]: a["name"] for a in self._container("/accounts").get("Account", []) if a.get("name")}
        views = self._history()
        owner = accounts.get(OWNER)
        is_shared = sum(name.casefold() == owner.casefold() for name in accounts.values()) > 1 if owner else False
        data = PlexData(accounts=sorted(accounts), owner_name=None if is_shared else owner)
        for section in self._container("/library/sections").get("Directory", []):
            folders = [self.path_map.ours(location["path"]) for location in section.get("Location", [])]
            if section["type"] not in SECTION_TYPES or not any(_overlap(a, b) for a in folders for b in libraries):
                continue
            data.sections.append(PlexSection(str(section["key"]), folders))
            path = f"/library/sections/{section['key']}/all"
            # When a series was added and its IDs, which its episodes don't say. Their own IDs are of the episodes
            is_show = section["type"] == "show"
            shows = {}
            if is_show:
                shows = {row["ratingKey"]: row for row in self._pages(path, {"type": SHOW, "includeGuids": 1})}
            for row in self._pages(path, {"type": EPISODE} if is_show else {"type": FILM, "includeGuids": 1}):
                item = self._item(row, views.get(str(row.get("ratingKey")), _Views()), accounts)
                whole = shows.get(row.get("grandparentRatingKey"), {}) if is_show else row
                item.added_at = whole.get("addedAt", item.added_at)
                item.tmdb_id, item.tvdb_id = _id_at(whole, "tmdb"), _id_at(whole, "tvdb")
                data.items.append(item)
        return data

    def rescan(self, section: str, folder: str) -> None:
        """Asks Plex to look at one folder again, so that what was deleted disappears there too."""
        # Not as params, which must be valid UTF-8. Names on a disk don't have to be
        path = quote_from_bytes(os.fsencode(self.path_map.theirs(folder)), safe="/")
        self.check(self.request("GET", f"/library/sections/{section}/refresh?path={path}"))

    def _item(self, row: dict[str, Any], views: _Views, accounts: dict[int, str]) -> PlexItem:
        last_at = views.last_at
        last_by = accounts.get(views.last_by) if views.last_by is not None else None
        if row.get("lastViewedAt", 0) > last_at:
            last_at = row["lastViewedAt"]
            last_by = accounts.get(OWNER)
        files = [part["file"] for media in row.get("Media", []) for part in media.get("Part", []) if "file" in part]
        by_owner = {OWNER} if row.get("viewCount", 0) > 0 else set()
        return PlexItem(
            files=[self.path_map.ours(file) for file in files],
            season=row.get("parentIndex"),
            added_at=row.get("addedAt", 0),
            last_viewed_at=last_at,
            last_viewed_by=last_by,
            # Marking something as watched raises viewCount, but isn't in the history
            plays=views.by_others + max(views.by_owner, row.get("viewCount", 0)),
            started=row.get("viewOffset", 0) > 0,
            title=row.get("title"),
            episode=row.get("index"),
            viewers=sorted(views.accounts | by_owner),
        )

    def _history(self) -> dict[str, _Views]:
        views: dict[str, _Views] = defaultdict(_Views)
        seen = set()
        for row in self._pages("/status/sessions/history/all", {"sort": "viewedAt:desc"}):
            key = row.get("ratingKey")  # Gone if it is no longer in the library
            # Something viewed while we read moves a row to the next page, where it comes again
            if key is None or row.get("historyKey") in seen:
                continue
            if row.get("historyKey") is not None:
                seen.add(row["historyKey"])
            item = views[str(key)]
            if (account := positive(row.get("accountID"))) is not None:
                item.accounts.add(account)
            if row.get("accountID") == OWNER:
                item.by_owner += 1
            else:
                item.by_others += 1
            if row.get("viewedAt", 0) > item.last_at:
                item.last_at = row["viewedAt"]
                item.last_by = row.get("accountID")
        return views

    def _container(self, path: str, **options: Any) -> dict[str, Any]:
        answer = self.json("GET", path, **options)
        container = answer.get("MediaContainer") if isinstance(answer, dict) else None
        if not isinstance(container, dict):
            raise SourceError("Plex gave an answer that Cleanout doesn't understand.")
        return container

    def _pages(self, path: str, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        start = 0
        while True:
            headers = {"X-Plex-Container-Start": str(start), "X-Plex-Container-Size": str(PAGE)}
            container = self._container(path, params=params, headers=headers)
            rows = container.get("Metadata", [])
            yield from rows
            start += len(rows)
            if not rows or start >= container.get("totalSize", 0):
                return


def _id_at(row: dict[str, Any], site: str) -> int | None:
    """From [{"id": "imdb://tt0113277"}, {"id": "tmdb://949"}]."""
    for guid in row.get("Guid") or []:
        name, _, number = str(guid.get("id")).partition("://")
        if name == site and number.isascii() and number.isdigit():
            return positive(int(number))
    return None


def _overlap(one: str, other: str) -> bool:
    return (one + "/").startswith(other + "/") or (other + "/").startswith(one + "/")
