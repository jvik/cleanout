"""The titles as the page gets them. frontend/src/api/types.ts is the contract."""

from typing import Any

from . import names
from .config import Config
from .library import (
    Catalog,
    Entry,
    Episode,
    Title,
    TitleFile,
    Watch,
    episodes,
    location,
    seeded,
    sizes,
    watch,
    why_not_clean,
)
from .models import Torrent
from .text import iso, ratio


def goal_met(config: Config, torrent: Torrent) -> bool:
    if torrent.progress < 1:
        return False
    return torrent.ratio >= config.min_ratio or torrent.seeding_seconds >= config.min_days * 86400


def torrent_view(config: Config, torrent: Torrent, indexer: str | None) -> dict[str, Any]:
    return {
        "hash": torrent.hash,
        "name": torrent.name,
        "state": torrent.state,
        "error": torrent.error,
        "progress": torrent.progress,
        "ratio": torrent.ratio,
        "uploaded": torrent.uploaded,
        "size": torrent.size,
        "seeding_seconds": torrent.seeding_seconds,
        "upload_rate": torrent.upload_rate,
        "added_at": iso(torrent.added_at),
        "last_active_at": iso(torrent.last_active_at),
        "trackers": torrent.trackers,
        "indexer": indexer,
        "goal_met": goal_met(config, torrent),
    }


def title_view(config: Config, title: Title) -> dict[str, Any]:
    torrents = title.torrents
    total = sum(t.size for t in torrents)
    return {
        "id": title.id,
        "kind": title.kind,
        "name": title.name,
        "year": title.year,
        "sort_name": names.sort_name(title.name),
        "library": {"id": title.library.id, "name": title.library.name} if title.library else None,
        "path": title.path,
        "location": title.location,
        "size": title.sizes.total,
        "sizes": {
            "library_only": title.sizes.library_only,
            "linked": title.sizes.linked,
            "downloads_only": title.sizes.downloads_only,
            "duplicate": title.sizes.duplicate,
        },
        # Names that only lead to another file aren't files of their own, unless there is nothing behind them
        "file_count": len({f.record.key for f in title.files if not f.record.is_symlink or f.record.broken}),
        "season_count": len(title.seasons) if title.kind == "tv" else None,
        "resolution": _resolution([f for f in title.files if f.main] or title.files, title.entries),
        "added_at": iso(_added_at(title)),
        "watch": _watch_view(title, title.watch),
        "torrents": [torrent_view(config, torrent, title.indexers.get(torrent.hash)) for torrent in torrents],
        "ratio": (sum(t.uploaded for t in torrents) / total if total else 0.0) if torrents else None,
        "ratio_min": min((t.ratio for t in torrents), default=None),
        "arr": {
            "app": title.arr.app,
            "monitored": title.arr.monitored,
            "quality": title.arr.quality,
            "ended": title.arr.ended,
        }
        if title.arr
        else None,
        "requests": [
            {"by": request.by, "at": iso(request.at), "seasons": request.seasons, "viewed": request.viewed}
            for request in title.requests
        ],
        "related_id": title.related.shown.id if title.related else None,
        "has_symlinks": any(f.record.is_symlink for f in title.files),
        "folders": [_folder_view(folder) for folder in title.folders],
        "cleanup_problem": why_not_clean(title) if title.folders else None,
    }


def _folder_view(title: Title) -> dict[str, Any]:
    return {
        "path": title.path,
        "library": {"id": title.library.id, "name": title.library.name} if title.library else None,
        "app": title.arr.app if title.arr else None,
        "in_plex": None if title.watch.state == "unknown" else bool(title.plex),
    }


def detail_view(config: Config, title: Title) -> dict[str, Any]:
    return title_view(config, title) | {
        "files": [_file_view(file) for file in title.files],
        "episodes": [_episode_view(title, episode) for episode in episodes(title)],
        "seasons": [_season_view(title, season) for season in title.seasons],
        "downloads": [_download_view(title, entry) for entry in title.entries],
    }


def titles_view(config: Config, catalog: Catalog | None, revision: int) -> dict[str, Any]:
    return {
        "revision": revision,
        "libraries": [{"id": root.id, "name": root.name, "kind": root.kind} for root in config.libraries],
        "titles": [title_view(config, title) for title in catalog.rows] if catalog else [],
    }


def noticeable(title: dict[str, Any], files: int) -> tuple[Any, ...]:
    """What a person would notice if it changed. A torrent that seeds changes its numbers all the time."""
    torrents = tuple(
        (
            *(t[key] for key in ("hash", "name", "state", "error", "indexer", "goal_met")),
            int(t["progress"] * 100),
            ratio(t["ratio"]),
        )
        for t in title["torrents"]
    )
    rest = {key: value for key, value in title.items() if key not in ("torrents", "ratio", "ratio_min")}
    return torrents, repr(rest), files


def files_signature(title: Title) -> int:
    return hash(tuple((f.record.path, f.record.size, f.state, f.links, f.record.file_id) for f in title.files))


def _watch_view(title: Title, seen: Watch) -> dict[str, Any]:
    counted = title.kind == "tv" and seen.state not in ("unknown", "not_in_plex")
    return {
        "state": seen.state,
        "last_viewed_at": iso(seen.last_viewed_at),
        "last_viewed_by": seen.last_viewed_by,
        "plays": seen.plays,
        "episodes_watched": seen.watched if counted else None,
        "episodes_total": seen.total if counted else None,
    }


def _resolution(files: list[TitleFile], entries: list[Entry]) -> str | None:
    """Of what is in the library, and else of the downloads."""
    for place in ("library", "downloads"):
        paths = [file.record.path for file in files if file.place == place]
        found = [names.resolution(path.rpartition("/")[2]) for path in paths]
        if place == "downloads":
            found += [names.resolution(entry.name) for entry in entries]
        if best := max((height for height in found if height), default=None):
            return f"{best}p"
    return None


def _added_at(title: Title) -> float:
    if from_plex := max((item.added_at for item in title.plex), default=0):
        return from_plex
    files = [f for f in title.files if f.main] or title.files
    return max((f.record.mtime for f in files), default=0)


def _file_view(file: TitleFile) -> dict[str, Any]:
    return {
        "path": file.record.path,
        "place": file.place,
        "size": file.size,
        "file_id": file.record.file_id,
        "links": file.links,
        "state": file.state,
        "main": file.main,
        "season": file.season,
        "download_id": file.entry.id if file.entry else None,
    }


def _episode_view(title: Title, episode: Episode) -> dict[str, Any]:
    record = episode.files[0].record
    return {
        "file_id": record.file_id,
        "season": episode.season,
        "episodes": list(episode.episodes),
        "title": episode.title,
        "file_name": record.path.rpartition("/")[2],
        "size": max(file.size for file in episode.files),  # A symlink has none of its own
        "location": episode.location,
        "resolution": _resolution(episode.files, [file.entry for file in episode.files if file.entry]),
        "watch": _watch_view(title, episode.watch) | {"episodes_watched": None, "episodes_total": None},
        "torrents": [torrent.hash for torrent in episode.torrents],
    }


def _season_view(title: Title, season: int) -> dict[str, Any]:
    files = [file for file in title.files if file.season == season]
    entries = {file.entry.path: file.entry for file in files if file.entry and file.main}
    torrents = {t.hash: t for entry in entries.values() for t in entry.torrents}
    for torrent in title.library_torrents:
        if any(file.season == season and file.main for file in seeded(torrent, title)):
            torrents[torrent.hash] = torrent
    episodes = {episode for file in files if file.main for episode in file.episodes}
    # An episode with a name that doesn't say which one it is
    unknown = {file.record.key for file in files if file.main and not file.episodes}
    return {
        "number": season,
        "size": sizes(files).total,
        "location": location(title, season),
        "episode_count": len(episodes) + len(unknown),
        "watch": _watch_view(title, watch(title, season)),
        "ratio_min": min((t.ratio for t in torrents.values()), default=None),
        "torrent_count": len(torrents),
    }


def _download_view(title: Title, entry: Entry) -> dict[str, Any]:
    # One for each file, however many names and titles it has
    own = {file.record.key: file for file in entry.files if not file.record.is_symlink}
    others = {other.shown.id: other.label for other in entry.titles if other.shown is not title}
    return {
        "id": entry.id,
        "path": entry.path,
        "size": sum(file.record.size for file in own.values()),
        "linked_size": sum(file.record.size for file in own.values() if file.state == "linked"),
        "torrents": [torrent.hash for torrent in entry.torrents],
        "shared_with": [{"id": id_, "name": label} for id_, label in others.items()],
    }
