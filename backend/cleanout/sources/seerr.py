"""Seerr, and Overseerr and Jellyseerr before it: who asked for what. Only read.

Its answers have people's e-mail addresses. They stop here: nothing but what `SeerrRequest` has is passed on.
"""

import re
from datetime import UTC, datetime
from typing import Any

import httpx

from ..config import Service
from ..models import SeerrData, SeerrRequest, positive
from . import HttpSource, SourceError

PAGE = 100
# A broken answer mustn't keep us asking
MOST_PAGES = 1000
DECLINED = 3
NOBODY = "Someone"
_EMAIL = re.compile(r"\S@\S")


class Seerr(HttpSource):
    label = "Seerr"

    def __init__(self, service: Service, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(service, headers={"X-Api-Key": service.secret}, transport=transport)

    def fetch(self) -> SeerrData:
        found: dict[str, SeerrRequest | None] = {}
        skip = 0
        for _ in range(MOST_PAGES):
            params = {"take": PAGE, "skip": skip, "sort": "added"}
            answer = self.json("GET", "/api/v1/request", params=params)
            rows = answer.get("results") if isinstance(answer, dict) else None
            info = answer.get("pageInfo") if isinstance(answer, dict) else None
            if not isinstance(rows, list) or not isinstance(info, dict) or not all(isinstance(r, dict) for r in rows):
                raise SourceError("Seerr gave an answer that Cleanout doesn't understand.")
            for row in rows:
                # A new request moves the others to the next page, where the last one comes again
                found.setdefault(str(row.get("id")), _request(row))
            skip += len(rows)
            if not rows or skip >= (positive(info.get("results")) or 0):
                break
        return SeerrData([request for request in found.values() if request])


def _request(row: dict[str, Any]) -> SeerrRequest | None:
    """None if it was declined, or doesn't say what it is for."""
    media, person = _mapping(row.get("media")), _mapping(row.get("requestedBy"))
    kind = media.get("mediaType")
    tmdb_id, tvdb_id = positive(media.get("tmdbId")), positive(media.get("tvdbId"))
    if row.get("status") == DECLINED or kind not in ("movie", "tv") or not (tmdb_id or tvdb_id):
        return None
    seasons = None
    if kind == "tv":
        rows = row.get("seasons")
        asked = [s for s in map(_mapping, rows) if _is_season(s)] if isinstance(rows, list) else []
        numbers = {s["seasonNumber"] for s in asked if s.get("status") != DECLINED}
        if asked and not numbers:
            return None
        seasons = sorted(numbers) or None
    return SeerrRequest(
        kind=kind,
        tmdb_id=tmdb_id,
        tvdb_id=tvdb_id,
        by=_name(person),
        plex_id=positive(person.get("plexId")),
        plex_name=_without_email(person.get("plexUsername")),
        at=_time(row.get("createdAt")),
        seasons=seasons,
    )


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _is_season(season: dict[str, Any]) -> bool:
    number = season.get("seasonNumber")
    return number == 0 or positive(number) is not None


def _name(person: dict[str, Any]) -> str:
    """Seerr shows the e-mail address of those who have no name."""
    names = (_without_email(person.get(key)) for key in ("displayName", "username", "plexUsername", "jellyfinUsername"))
    return next((name for name in names if name), NOBODY)


def _without_email(name: Any) -> str | None:
    return name.strip() or None if isinstance(name, str) and not _EMAIL.search(name) else None


def _time(text: Any) -> int:
    try:
        at = datetime.fromisoformat(text)
    except TypeError, ValueError:
        return 0
    return int((at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp())
