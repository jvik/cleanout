"""What is read from the disk and the services. Only data, so that `library` can be tested with made-up input."""

from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple

AppName = Literal["radarr", "sonarr"]
TorrentState = Literal["seeding", "queued", "downloading", "checking", "stopped", "error"]

PLEX_OWNER = 1  # The account that a Plex server gives its owner. The others have their number at plex.tv

type FileKey = tuple[int, int]  # (st_dev, st_ino). Two names with the same key are the same file


class FileRecord(NamedTuple):
    """One name in a folder. A file with two hard links has two records."""

    path: str
    root: str
    dev: int
    ino: int
    size: int
    nlink: int
    mtime: float
    target: str | None = None  # Only for symlinks: the real path it leads to
    broken: bool = False  # A symlink that leads nowhere
    to_folder: bool = False  # A symlink to a whole folder
    target_dev: int = 0  # Of what a symlink leads to. Both are 0 if that isn't known
    target_ino: int = 0
    via: tuple[str, ...] = ()  # The other symlinks that it passes on the way. It is lost if one of them goes

    @property
    def key(self) -> FileKey:
        return (self.dev, self.ino)

    @property
    def file_id(self) -> str:
        """For the page: the same for all names that lead to the same file, symlinks included."""
        dev, ino = (self.target_dev, self.target_ino) if self.target_ino else self.key
        return f"{dev:x}-{ino:x}"

    @property
    def is_symlink(self) -> bool:
        return self.target is not None


@dataclass(slots=True)
class Torrent:
    hash: str  # Lower case
    name: str
    state: TorrentState
    error: str | None
    progress: float
    uploaded: int
    size: int
    seeding_seconds: int
    upload_rate: int
    added_at: int
    last_active_at: int
    trackers: list[str]
    labels: list[str]
    folder: str  # Our path of downloadDir
    files: list[str]  # Below the folder
    # Full paths: the symlinks that it passes on the way to its files, and where those files really are
    elsewhere: list[str] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        return self.uploaded / self.size if self.size else 0.0

    def paths(self, incomplete_folder: str | None = None) -> set[str]:
        """All that it may be using: its files, and the folders around them, of which one can be a symlink of ours."""
        folders = [self.folder]
        if self.progress < 1 and incomplete_folder:
            folders.append(incomplete_folder)
        found: set[str] = set()
        level = {f"{folder}/{file}" for folder in folders for file in self.files} | set(self.elsewhere)
        while level:
            found |= level
            level = {path.rpartition("/")[0] for path in level} - found - {""}
        return found


@dataclass(slots=True)
class TorrentData:
    torrents: list[Torrent]
    incomplete_folder: str | None = None  # Where unfinished torrents are, if they are kept apart

    def to_json(self) -> dict[str, Any]:
        return {"torrents": [_fields(t) for t in self.torrents], "incomplete_folder": self.incomplete_folder}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TorrentData:
        return cls([Torrent(**t) for t in data["torrents"]], data["incomplete_folder"])


@dataclass(slots=True)
class PlexItem:
    """A film, a home video or an episode."""

    files: list[str]  # Our paths
    season: int | None
    added_at: int
    last_viewed_at: int
    last_viewed_by: str | None
    plays: int
    started: bool  # Somebody is in the middle of it
    title: str | None = None
    episode: int | None = None
    # Of the film, or of the series that the episode is in
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    viewers: list[int] = field(default_factory=list)  # Accounts that have watched it


@dataclass(slots=True)
class PlexSection:
    key: str
    folders: list[str]  # Our paths


@dataclass(slots=True)
class PlexData:
    items: list[PlexItem] = field(default_factory=list)
    sections: list[PlexSection] = field(default_factory=list)
    accounts: list[int] = field(default_factory=list)
    owner_name: str | None = None  # None too if another account has the same name

    def to_json(self) -> dict[str, Any]:
        return {
            "items": [_fields(i) for i in self.items],
            "sections": [_fields(s) for s in self.sections],
            "accounts": self.accounts,
            "owner_name": self.owner_name,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PlexData:
        return cls(
            [PlexItem(**i) for i in data["items"]],
            [PlexSection(**s) for s in data["sections"]],
            data.get("accounts", []),
            data.get("owner_name"),
        )


@dataclass(slots=True)
class ArrTitle:
    """A film in Radarr or a series in Sonarr."""

    app: AppName
    id: int
    name: str
    year: int | None
    path: str  # Ours
    monitored: bool
    quality: str | None
    ended: bool | None
    monitored_seasons: list[int]
    tmdb_id: int | None = None
    tvdb_id: int | None = None


@dataclass(slots=True)
class ArrData:
    app: AppName
    titles: list[ArrTitle] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)  # Root folders, our paths
    # Torrent hash -> the titles it was grabbed for or imported to. True for imported
    history: dict[str, dict[int, bool]] = field(default_factory=dict)
    # Torrent hash -> when it was last grabbed, and from which indexer
    indexers: dict[str, tuple[str, str]] = field(default_factory=dict)
    last_history_date: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "titles": [_fields(t) for t in self.titles],
            "folders": self.folders,
            "history": {hash_: list(ids.items()) for hash_, ids in self.history.items()},
            "indexers": self.indexers,
            "last_history_date": self.last_history_date,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ArrData:
        history = {hash_: dict(ids) for hash_, ids in data["history"].items()}
        indexers = {hash_: (date, name) for hash_, (date, name) in data["indexers"].items()}
        titles = [ArrTitle(**t) for t in data["titles"]]
        return cls(data["app"], titles, data["folders"], history, indexers, data["last_history_date"])


@dataclass(slots=True)
class SeerrRequest:
    kind: Literal["movie", "tv"]  # TMDB numbers films and series on their own, so an ID means nothing without this
    tmdb_id: int | None
    tvdb_id: int | None
    by: str  # Never an e-mail address
    plex_id: int | None  # Their number at plex.tv
    plex_name: str | None  # Their username there, which is unique
    at: int
    seasons: list[int] | None


@dataclass(slots=True)
class SeerrData:
    requests: list[SeerrRequest] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"requests": [_fields(r) for r in self.requests]}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SeerrData:
        return cls([SeerrRequest(**r) for r in data["requests"]])


def positive(value: Any) -> int | None:
    """An ID from a service. Some say 0 when they don't have it."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _fields(item: Any) -> dict[str, Any]:
    return {name: getattr(item, name) for name in item.__slots__}
