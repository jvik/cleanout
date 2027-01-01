"""Reading names: of library folders, releases and files.

All of it is guesswork. It decides what things are called and how they are grouped, never whether two names
are the same file.
"""

import re
import unicodedata
from collections.abc import Container
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

VIDEO_EXTENSIONS = frozenset(
    "3gp asf avi divx flv m2ts m4v mkv mov mp4 mpeg mpg mts ogm ogv rmvb ts vob webm wmv".split()
)

# Folders that Plex reads as extras, lower case
EXTRA_FOLDERS = frozenset(
    "behind the scenes,deleted scenes,extra,extras,featurettes,interviews,other,sample,samples,scenes,shorts,"
    "trailers".split(",")
)
_SAMPLE_FOLDERS = frozenset(("sample", "samples"))
_EXTRA_FILE = re.compile(
    r"-(behindthescenes|deleted|featurette|interview|other|scene|short|trailer)$|^trailer$", re.IGNORECASE
)
_SAMPLE_FILE = re.compile(r"(^|[ ._-])sample([ ._-]|$)", re.IGNORECASE)

_SEASON_FOLDER = re.compile(r"(?:season|series|staffel|sesong|säsong|saison|s)[ ._-]*(\d{1,4})", re.IGNORECASE)
_SPECIALS_FOLDER = re.compile(r"specials?", re.IGNORECASE)

# S01E02, S01E01E02, S01E01-E03, S01E01-03, S01.E02. A range can't end in letters: S01E01-10bit isn't one.
_EPISODE = re.compile(
    r"(?<![a-z0-9])s(\d{1,4})[ ._-]*"
    r"(ep?\d{1,4}(?:[ ._]*-?[ ._]*ep?\d{1,4}(?![0-9])|-\d{1,3}(?![0-9a-z]))*)",
    re.IGNORECASE,
)
_EPISODE_X = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![0-9a-z])", re.IGNORECASE)
_EPISODE_PART = re.compile(r"(-?)[ ._]*(?:ep?)?(\d{1,4})", re.IGNORECASE)
_SEASON = re.compile(r"(?<![a-z0-9])(?:s(\d{2})(?![a-z0-9])|seasons?[ ._-]*(\d{1,4})(?![0-9]))", re.IGNORECASE)
# S01-03, Seasons 1-3, Season 1 & 2. S01-10bit isn't one
_SEASONS = re.compile(
    r"(?<![a-z0-9])(?:s\d{2}|seasons?[ ._-]*\d{1,2})[ ._]*(?:[-–&+,]|to|and)[ ._]*"
    r"(?:s|seasons?[ ._-]*)?\d{1,2}(?![0-9a-z])",
    re.IGNORECASE,
)

_RESOLUTION = re.compile(r"(?<![a-z0-9])(?:(4320|2160|1440|1080|720|576|540|480)[pi]|(4k|uhd))(?![a-z0-9])", re.I)
# Where the title must have ended, for names without a year
_QUALITY = re.compile(
    r"(?<![a-z0-9])(?:(?:4320|2160|1440|1080|720|576|540|480)[pi]|\d{3,4}x\d{3,4}|4k|uhd|blu-?ray|bdrip|brrip|bdremux|remux|"
    r"web-?dl|web-?rip|hdtv|hdrip|dvd-?rip|dvdr|[xh][ .]?26[45]|hevc|xvid)(?![a-z0-9])",
    re.IGNORECASE,
)
# Neither 2160p nor 1920x1080 has a year in it, but 2019x264 does
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?![\dpi]|[xX](?!26[45])\d{3})")
_YEAR_IN_BRACKETS = re.compile(r"[(\[]((?:19|20)\d{2})[)\]]")
_FOLDER_WITH_YEAR = re.compile(r"(.*\S)\s*[(\[]((?:18|19|20)\d{2})[)\]]")
_SITE_PREFIX = re.compile(r"^(?:\[[^\]]*\]|www\.\S+\s*-+)[ ._-]*", re.IGNORECASE)
_ARTICLE = re.compile(r"^(?:the|a|an)\s+(?=\S)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Release:
    """What a folder or file name seems to say."""

    name: str
    year: int | None
    is_tv: bool
    named: bool = True  # False for "S01E01.mkv". Then `name` is all of it


@dataclass(frozen=True, slots=True)
class FileInfo:
    """What the path of a file, below its title or download, says about it."""

    video: bool
    main: bool  # A video that isn't a sample or an extra
    sample: bool  # A video that is called one
    season: int | None
    episodes: tuple[int, ...]


def is_video(name: str) -> bool:
    return _extension(name) in VIDEO_EXTENSIONS


def without_part(name: str) -> str:
    """Transmission adds .part to files that it hasn't finished."""
    return name.removesuffix(".part")


def _extension(name: str) -> str:
    _, dot, extension = without_part(name).rpartition(".")
    return extension.lower() if dot else ""


def _without_extension(name: str) -> str:
    return without_part(name).rpartition(".")[0] if is_video(name) else name


@lru_cache(maxsize=200_000)
def parse_folder(name: str) -> tuple[str, int | None]:
    """The name and year of something in a library, where names are tidy: "Some Film (2019)"."""
    stem = _without_extension(name)
    if match := _FOLDER_WITH_YEAR.match(stem):
        return match[1], int(match[2])
    if stem != name:  # A loose file, which may have a release name
        release = parse_release(name)
        return release.name, release.year
    return stem, None


@lru_cache(maxsize=200_000)
def parse_release(name: str) -> Release:
    """The name and year of a download: "Some.Film.2019.1080p.BluRay.x264-GROUP"."""
    text = _SITE_PREFIX.sub("", _without_extension(name))
    # Dots are spaces in release names, but not in "Dr. Strangelove (1964)"
    text = text.replace("_", " ") if " " in text else re.sub(r"[._]", " ", text)

    marker = _EPISODE.search(text) or _EPISODE_X.search(text) or _SEASON.search(text)
    if marker:
        title = text[: marker.start()]
        year = None
        years = list(_YEAR.finditer(title))
        # A series can be called 1923. Then that isn't the year
        if years and title[: years[-1].start()].strip(" ([-"):
            year = int(years[-1][1])
            title = title[: years[-1].start()]
        title = _trim(title)
        return Release(title or name, year, True, bool(title))

    quality = _QUALITY.search(text)
    end = quality.start() if quality and quality.start() > 0 else len(text)
    found = _find_year(text, end)
    if found:
        return Release(_trim(text[: found.start()]) or name, int(found[1]), False)
    return Release(_trim(text[:end]) or name, None, False)


def _find_year(text: str, end: int) -> re.Match[str] | None:
    """The last one before the quality, since the title can have a year too: Blade Runner 2049 2017 1080p."""
    newest = datetime.now(UTC).year + 1
    for pattern, limit in ((_YEAR_IN_BRACKETS, len(text)), (_YEAR, end), (_YEAR, len(text))):
        matches = [m for m in pattern.finditer(text, 0, limit) if m.start() > 0 and int(m[1]) <= newest]
        if matches:
            return matches[-1]
    return None


def _trim(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" -([.")


@lru_cache(maxsize=200_000)
def file_info(relative_path: str) -> FileInfo:
    """`relative_path` starts below the folder of the title or download. A loose file is only its name."""
    *folders, name = relative_path.split("/")
    stem = _without_extension(name)
    video = is_video(name)
    around = {folder.lower() for folder in folders}
    sample = bool(_SAMPLE_FILE.search(stem) or around & _SAMPLE_FOLDERS)
    extra = bool(_EXTRA_FILE.search(stem) or around & EXTRA_FOLDERS)
    season, episodes = _season_of(folders, name, stem)
    return FileInfo(video, video and not sample and not extra, video and sample, season, episodes)


def _season_of(folders: list[str], name: str, stem: str) -> tuple[int | None, tuple[int, ...]]:
    from_name, episodes = parse_episodes(stem)
    # The name too, since a whole season can be a symlink
    for folder in (name, *reversed(folders)):
        if match := _SEASON_FOLDER.fullmatch(folder):
            return int(match[1]), episodes
        if _SPECIALS_FOLDER.fullmatch(folder):
            return 0, episodes
    if from_name is not None:
        return from_name, episodes
    for folder in reversed(folders):
        season, _ = parse_episodes(folder)
        if season is not None:
            return season, episodes
        if _SEASONS.search(folder):  # It could be any of them
            return None, episodes
        found = {int(m[1] or m[2]) for m in _SEASON.finditer(folder)}
        if len(found) == 1:
            return found.pop(), episodes
    return None, episodes


def parse_episodes(text: str) -> tuple[int | None, tuple[int, ...]]:
    """ "S01E01-E03" -> (1, (1, 2, 3))"""
    if match := _EPISODE.search(text):
        episodes: list[int] = []
        for dash, digits in _EPISODE_PART.findall(match[2]):
            episode = int(digits)
            if dash and episodes and episodes[-1] < episode <= episodes[-1] + 50:
                episodes.extend(range(episodes[-1] + 1, episode + 1))
            elif episode not in episodes:
                episodes.append(episode)
        return int(match[1]), tuple(episodes)
    if match := _EPISODE_X.search(text):
        return int(match[1]), (int(match[2]),)
    return None, ()


def resolution(text: str) -> int | None:
    found = [2160 if m[2] else int(m[1]) for m in _RESOLUTION.finditer(text)]
    return max(found, default=None)


_LETTERS = str.maketrans({"æ": "ae", "ø": "o", "ð": "d", "þ": "th", "ł": "l", "&": " and "})


@lru_cache(maxsize=200_000)
def normalize(name: str) -> str:
    """For comparing names: without case, accents and punctuation, which release names drop."""
    text = unicodedata.normalize("NFKD", name.casefold()).translate(_LETTERS)
    text = re.sub(r"['’`´]", "", text)
    text = "".join(c if c.isalnum() else " " for c in text if not unicodedata.combining(c))
    return " ".join(text.split()) or name.casefold()


@lru_cache(maxsize=200_000)
def sort_name(name: str) -> str:
    return _ARTICLE.sub("", name.lower()).strip()


def nfc(path: str) -> str:
    """macOS writes å as two characters, and services don't always return what is on the disk."""
    return path if path.isascii() else unicodedata.normalize("NFC", path)


def top_of(path: str, folders: Container[str]) -> str | None:
    """Which of the folders the path is, or is in. The nearest, if there are several."""
    while path:
        if path in folders:
            return path
        path = path.rpartition("/")[0]
    return None


def spellings(path: str) -> set[str]:
    """How Transmission may write a path of ours. It leaves out the .part, unless that is the real name."""
    return {nfc(path), nfc(without_part(path))}


def fold(path: str) -> str:
    """Also without case, since DL/Radarr and DL/radarr are the same folder on an SMB share."""
    return nfc(path).casefold()
