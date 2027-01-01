"""Reads config.yml, and refuses anything it doesn't understand."""

import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import yaml

from .names import nfc

Kind = Literal["movie", "tv", "other"]
Place = Literal["library", "downloads"]

KINDS: tuple[Kind, ...] = ("movie", "tv", "other")
DEFAULT_IGNORE = ("@Recycle", "@Recently-Snapshot", ".@__thumb", "#recycle")


class ConfigError(Exception):
    """The message is for the person who wrote the file."""


@dataclass(frozen=True, slots=True)
class Root:
    """A library or downloads folder. Nothing outside of these is ever touched."""

    path: str
    place: Place
    label: str  # For messages
    # Only for a library
    id: str = ""
    name: str = ""
    kind: Kind = "other"
    # Only for downloads, as full paths in NFC
    containers: frozenset[str] = frozenset()
    exclude: frozenset[str] = frozenset()

    def parts(self, path: str) -> list[str] | None:
        """The names below this folder, or None if the path isn't in it."""
        if not path.startswith(self.path + "/"):
            return None
        return path[len(self.path) + 1 :].split("/")


class PathMap:
    """Translates between our paths and those of a service. The longest prefix wins."""

    def __init__(self, pairs: Mapping[str, str]) -> None:
        self.pairs = [(_strip(theirs), _strip(ours)) for theirs, ours in pairs.items()]

    def ours(self, path: str) -> str:
        return self._translate(path, self.pairs)

    def theirs(self, path: str) -> str:
        return self._translate(path, [(ours, theirs) for theirs, ours in self.pairs])

    @staticmethod
    def _translate(path: str, pairs: list[tuple[str, str]]) -> str:
        path = _strip(path)
        for source, target in sorted(pairs, key=lambda pair: len(pair[0]), reverse=True):
            if path == source:
                return target
            if path.startswith(source.rstrip("/") + "/"):
                return target.rstrip("/") + "/" + path[len(source.rstrip("/")) + 1 :]
        return path


def _strip(path: str) -> str:
    return path.rstrip("/") or "/"


@dataclass(frozen=True, slots=True)
class Service:
    url: str
    secret: str = field(repr=False)
    path_map: PathMap
    username: str = ""
    verify_tls: bool = True


@dataclass(frozen=True, slots=True)
class Config:
    share: str | None
    roots: tuple[Root, ...]  # Libraries in the order of the file, then downloads
    ignore: frozenset[str] = frozenset(DEFAULT_IGNORE)
    transmission: Service | None = None
    plex: Service | None = None
    radarr: Service | None = None
    sonarr: Service | None = None
    seerr: Service | None = None
    min_ratio: float = 1.0
    min_days: float = 14
    files_hours: float = 1
    torrents_seconds: float = 60
    plex_minutes: float = 15
    allow_delete: bool = False

    @property
    def libraries(self) -> list[Root]:
        return [root for root in self.roots if root.place == "library"]

    @property
    def downloads(self) -> list[Root]:
        return [root for root in self.roots if root.place == "downloads"]

    def root_of(self, path: str) -> Root | None:
        return next((root for root in self.roots if path.startswith(root.path + "/")), None)


def load(path: str, environ: Mapping[str, str] = os.environ) -> Config:
    try:
        with open(path, encoding="utf-8") as file:
            data = yaml.safe_load(file)
    except OSError as error:
        raise ConfigError(f"Can't read the configuration {path}: {error.strerror}") from error
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} isn't valid YAML: {error}") from error
    return parse(data, environ)


def parse(data: Any, environ: Mapping[str, str]) -> Config:
    top = _Section(data, "the configuration")
    share = top.text("share", "")
    if share and not share.startswith("/"):
        raise ConfigError(f"`share` must be an absolute path, not {share!r}.")
    # The real path, so that no check later has to wonder about a symlink on the way to our folders
    share = os.path.realpath(share) if share else ""

    roots = [_library(_Section(item, f"libraries[{n}]"), share) for n, item in enumerate(top.items("libraries"))]
    library_map = {}
    for n, item in enumerate(top.items("libraries")):
        # Also when Plex has the same path, or another library's plex_path could be taken for the start of it
        library_map[str(item.get("plex_path") or roots[n].path)] = roots[n].path
    roots += [_downloads(_Section(item, f"downloads[{n}]"), share) for n, item in enumerate(top.items("downloads"))]
    _check_roots(roots)

    ignore = top.texts("ignore", DEFAULT_IGNORE)
    seeding = top.section("seeding")
    refresh = top.section("refresh")
    config = Config(
        share=share or None,
        roots=tuple(roots),
        ignore=frozenset(nfc(name) for name in ignore),
        transmission=_service(top, "transmission", "password", "CLEANOUT_TRANSMISSION_PASSWORD", environ),
        plex=_service(top, "plex", "token", "CLEANOUT_PLEX_TOKEN", environ, PathMap(library_map)),
        radarr=_service(top, "radarr", "api_key", "CLEANOUT_RADARR_API_KEY", environ),
        sonarr=_service(top, "sonarr", "api_key", "CLEANOUT_SONARR_API_KEY", environ),
        # It knows no paths, so it has nothing to translate
        seerr=_service(top, "seerr", "api_key", "CLEANOUT_SEERR_API_KEY", environ, PathMap({})),
        min_ratio=seeding.number("min_ratio", 1.0),
        min_days=seeding.number("min_days", 14),
        files_hours=refresh.number("files_hours", 1, above=0),
        torrents_seconds=refresh.number("torrents_seconds", 60, above=0),
        plex_minutes=refresh.number("plex_minutes", 15, above=0),
        allow_delete=top.flag("allow_delete", False),
    )
    for section in (seeding, refresh, top):
        section.finish()
    return config


def _library(section: _Section, share: str) -> Root:
    name = section.text("name")
    kind = section.text("kind")
    if kind not in KINDS:
        raise ConfigError(f"`kind` in {section.name} must be movie, tv or other, not {kind!r}.")
    path = _folder(section, share)
    section.text("plex_path", "")
    section.finish()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return Root(path, "library", f"The library “{name}”", id=slug, name=name, kind=kind)


def _downloads(section: _Section, share: str) -> Root:
    path = _folder(section, share)
    inside = {}
    for key in ("containers", "exclude"):
        inside[key] = frozenset(_below(path, item, key, section.name) for item in section.texts(key, ()))
    section.finish()
    label = f"The downloads folder “{os.path.basename(path)}”"
    return Root(path, "downloads", label, containers=inside["containers"], exclude=inside["exclude"])


def _folder(section: _Section, share: str) -> str:
    path = section.text("path")
    if not path.startswith("/") and not share:
        raise ConfigError(f"`path` in {section.name} is relative ({path!r}), but `share` isn't set.")
    if ".." in path.split("/"):
        raise ConfigError(f"`path` in {section.name} can't contain `..`.")
    return os.path.realpath(os.path.join(share, path))


def _below(path: str, item: str, key: str, section: str) -> str:
    parts = [part for part in item.split("/") if part not in ("", ".")]
    if not parts or ".." in parts or item.startswith("/"):
        raise ConfigError(f"`{key}` in {section} must name folders inside {path}, not {item!r}.")
    return nfc("/".join([path, *parts]))


def same_folder(roots: Iterable[Root]) -> str | None:
    """Two volumes can be the same folder. Then each file would seem to have a second name that stays."""
    seen: dict[tuple[int, int], Root] = {}
    for root in roots:
        try:
            status = os.stat(root.path)
        except OSError:  # Not there now, which the scan says
            continue
        other = seen.setdefault((status.st_dev, status.st_ino), root)
        if other is not root:
            return f"{other.label} ({other.path}) and {_lower(root.label)} ({root.path}) are the same folder."
    return None


def _check_roots(roots: list[Root]) -> None:
    if not roots:
        raise ConfigError("There is nothing to show. Add at least one folder to `libraries` or `downloads`.")
    seen: dict[str, str] = {}
    for root in roots:
        if root.place == "library":
            # Ids come from the names, so "TV-Shows" and "TV Shows" can't both be used
            if not root.id:
                raise ConfigError(f"The library name “{root.name}” needs at least one letter a-z or a digit.")
            if root.id in seen:
                raise ConfigError(f"Two libraries have names that are too alike: “{seen[root.id]}” and “{root.name}”.")
            seen[root.id] = root.name
    for n, one in enumerate(roots):
        if one.path == "/":
            raise ConfigError(f"{one.label} can't be the root of the file system.")
        for other in roots[n + 1 :]:
            if one.path == other.path:
                raise ConfigError(f"{one.label} and {_lower(other.label)} are the same folder: {one.path}")
            for outer, inner in ((one, other), (other, one)):
                if inner.path.startswith(outer.path + "/"):
                    raise ConfigError(
                        f"{inner.label} ({inner.path}) is inside {_lower(outer.label)} ({outer.path}). "
                        "Each folder must be on its own."
                    )
    if problem := same_folder(roots):
        raise ConfigError(problem)


def _lower(label: str) -> str:
    return label[0].lower() + label[1:]


def _service(
    top: _Section,
    name: str,
    secret_name: str,
    variable: str,
    environ: Mapping[str, str],
    path_map: PathMap | None = None,
) -> Service | None:
    section = top.section(name)
    url = section.text("url", "")
    file = section.text(f"{secret_name}_file", "")
    username = section.text("username", "") if name == "transmission" else ""
    verify_tls = section.flag("verify_tls", True)
    if path_map is None:
        pairs = section.mapping("path_map")
        path_map = PathMap({theirs: os.path.realpath(ours) for theirs, ours in pairs.items()})
    section.finish()
    if not url:
        return None
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise ConfigError(f"`url` in {name} must start with http:// or https://.")

    secret = environ.get(variable, "")
    if file and not secret:
        try:
            secret = Path(file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as error:
            raise ConfigError(f"Can't read `{secret_name}_file` in {name} ({file}): {error}") from error
    # Transmission can run without a password
    if not secret and (name != "transmission" or username):
        raise ConfigError(f"{name} has a URL but no secret. Set `{secret_name}_file`, or {variable}.")
    return Service(url.rstrip("/"), secret, path_map, username, verify_tls)


class _Section:
    """A mapping in the file, that remembers which keys have been asked for."""

    def __init__(self, data: Any, name: str) -> None:
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ConfigError(f"{name} must be a list of `key: value`, not {data!r}.")
        self.data = cast(dict[str, Any], data)
        self.name = name
        self.known: list[str] = []

    def _get[T](self, key: str, default: T | None, is_valid: Callable[[Any], bool], expected: str) -> T:
        self.known.append(key)
        value = self.data.get(key)
        if value is None:
            if default is None:
                raise ConfigError(f"`{key}` is missing in {self.name}.")
            return default
        if not is_valid(value):
            raise ConfigError(f"`{key}` in {self.name} must be {expected}, not {value!r}.")
        return cast(T, value)

    def text(self, key: str, default: str | None = None) -> str:
        value = self._get(key, default, lambda v: isinstance(v, str), "text")
        if default is None and not value.strip():
            raise ConfigError(f"`{key}` in {self.name} is empty.")
        return value

    def texts(self, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        is_list = lambda v: isinstance(v, list) and all(isinstance(i, str) for i in v)  # noqa: E731
        return tuple(self._get(key, default, is_list, "a list of names"))

    def mapping(self, key: str) -> dict[str, str]:
        def is_mapping(value: Any) -> bool:
            return isinstance(value, dict) and all(isinstance(i, str) for pair in value.items() for i in pair)

        return self._get(key, {}, is_mapping, "`their path: our path`")

    def number(self, key: str, default: float, above: float | None = None) -> float:
        def is_number(value: Any) -> bool:
            if isinstance(value, bool) or not isinstance(value, int | float):
                return False
            return value > above if above is not None else value >= 0

        return self._get(key, default, is_number, "a number above 0" if above is not None else "a number")

    def flag(self, key: str, default: bool) -> bool:
        return self._get(key, default, lambda v: isinstance(v, bool), "true or false")

    def section(self, key: str) -> _Section:
        self.known.append(key)
        return _Section(self.data.get(key), key)

    def items(self, key: str) -> list[dict[str, Any]]:
        is_list = lambda v: isinstance(v, list)  # noqa: E731
        items: list[Any] = self._get(key, [], is_list, "a list")
        for number, item in enumerate(items):
            if not isinstance(item, dict):
                raise ConfigError(f"{key}[{number}] must be `key: value` pairs, not {item!r}.")
        return items

    def finish(self) -> None:
        unknown = [str(key) for key in self.data if key not in self.known]
        if unknown:
            known = ", ".join(dict.fromkeys(self.known))
            raise ConfigError(f"Unknown key `{unknown[0]}` in {self.name}. Known keys: {known}.")
