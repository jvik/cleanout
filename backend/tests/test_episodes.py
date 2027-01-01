"""The episodes of a series, each with its own torrents, location and views."""

import time
from typing import Any

import pytest

from .conftest import GB, MB, Nas

SHOW = "shows/Some Show"


def library(code: str) -> str:
    return f"{SHOW}/Season {code[1:3]}/Some Show - {code} - Name WEBDL-1080p.mkv"


def download(nas: Nas, entry: str, *codes: str) -> None:
    """Episodes in one download, linked to the library."""
    for code in codes:
        file = entry if entry.endswith(".mkv") else f"{entry}/some.show.{code.lower()}.720p.mkv"
        if nas.exists(library(code)):
            nas.link(library(code), file)
        else:
            nas.file(file, GB)
            nas.link(file, library(code))


def episodes(nas: Nas, path: str = SHOW) -> dict[str, dict[str, Any]]:
    """By "S01E01"."""
    found = nas.detail(path)["episodes"]
    return {f"S{e['season']:02}" + "".join(f"E{n:02}" for n in e["episodes"]): e for e in found}


def torrents(nas: Nas, path: str = SHOW) -> dict[str, set[str]]:
    return {code: set(episode["torrents"]) for code, episode in episodes(nas, path).items()}


# ---- Torrents ----


def test_a_pack_and_singles_in_one_season(nas: Nas) -> None:
    download(nas, "DL/sonarr/Some.Show.S01.720p-PACK", "S01E01", "S01E02")
    download(nas, "DL/sonarr/Some.Show.S01E01.720p-GRP", "S01E01")
    download(nas, "DL/Some.Show.S01E03.720p-GRP.mkv", "S01E03")
    nas.file(library("S01E04"), GB)
    pack = nas.torrent("DL/sonarr/Some.Show.S01.720p-PACK")
    single = nas.torrent("DL/sonarr/Some.Show.S01E01.720p-GRP")
    loose = nas.torrent("DL/Some.Show.S01E03.720p-GRP.mkv")
    nas.scan()
    assert torrents(nas) == {"S01E01": {pack, single}, "S01E02": {pack}, "S01E03": {loose}, "S01E04": set()}
    assert {code: e["location"] for code, e in episodes(nas).items()} == {
        "S01E01": "linked",
        "S01E02": "linked",
        "S01E03": "linked",
        "S01E04": "library",
    }


def test_two_torrents_with_one_episode_each_in_the_same_folder(nas: Nas) -> None:
    download(nas, "DL/Some.Show.S01", "S01E01", "S01E02")
    hashes = [nas.transmission.add(nas.dl, [f"Some.Show.S01/some.show.s01e0{n}.720p.mkv"], GB) for n in (1, 2)]
    nas.scan()
    assert torrents(nas) == {"S01E01": {hashes[0]}, "S01E02": {hashes[1]}}


def test_torrents_that_seed_straight_from_the_library(nas: Nas) -> None:
    for code in ("S01E01", "S01E02", "S02E01"):
        nas.file(library(code), GB)
    season = nas.torrent(f"{SHOW}/Season 01")
    single = nas.torrent(library("S02E01"))
    nas.scan()
    assert torrents(nas) == {"S01E01": {season}, "S01E02": {season}, "S02E01": {single}}
    assert {e["location"] for e in episodes(nas).values()} == {"library"}


def test_a_torrent_that_isnt_done(nas: Nas) -> None:
    """It is in the folder for those, and its files end in .part."""
    nas.transmission.incomplete = str(nas.dl / "incomplete")
    nas.file("DL/incomplete/Some.Show.S01/s01e01.mkv", GB)
    nas.file("DL/incomplete/Some.Show.S01/s01e02.mkv.part", MB)
    nas.file("DL/incomplete/Some.Show.S01/s01e04.mkv", MB)  # Not in the torrent
    files = [f"Some.Show.S01/s01e0{n}.mkv" for n in (1, 2, 3)]
    hash_ = nas.transmission.add(nas.dl, files, 3 * GB, percentDone=0.4, status=4)
    nas.scan()
    found = torrents(nas, "DL/incomplete/Some.Show.S01")
    assert found == {"S01E01": {hash_}, "S01E02": {hash_}, "S01E04": set()}


@pytest.mark.parametrize(("disk", "torrent"), [("e\u0301", "\u00e9"), ("\u00e9", "e\u0301")])
def test_a_folder_written_in_another_unicode_form(nas: Nas, disk: str, torrent: str) -> None:
    download(nas, f"DL/S{disk}rie.S01", "S01E01")
    hash_ = nas.transmission.add(nas.dl, [f"S{torrent}rie.S01/some.show.s01e01.720p.mkv"], GB)
    nas.scan()
    assert torrents(nas) == {"S01E01": {hash_}}


# ---- Which files ----


def test_what_an_episode_has(nas: Nas) -> None:
    download(nas, "DL/Some.Show.S01.2160p", "S01E01E02")
    nas.file(f"{SHOW}/Season 01/Some Show - S01E01 - Name.srt")
    nas.file(f"{SHOW}/Season 01/Sample/sample-s01e01.mkv")
    nas.scan()
    detail = nas.detail(SHOW)
    [episode] = detail["episodes"]
    assert {file["file_id"] for file in detail["files"] if file["main"]} == {episode["file_id"]}
    assert {key: episode[key] for key in ("season", "episodes", "file_name", "size", "resolution", "title")} == {
        "season": 1,
        "episodes": [1, 2],
        "file_name": "Some Show - S01E01E02 - Name WEBDL-1080p.mkv",
        "size": GB,
        "resolution": "1080p",
        "title": None,
    }


def test_the_order(nas: Nas) -> None:
    for name in ("S02E01", "S01E10", "S01E02", "S00E01", "S01E02E03"):
        nas.file(f"{SHOW}/{name}.mkv", GB)
    nas.file(f"{SHOW}/and this.mkv", GB)
    nas.scan()
    found = [(e["season"], e["episodes"]) for e in nas.detail(SHOW)["episodes"]]
    assert found == [(0, [1]), (1, [2]), (1, [2, 3]), (1, [10]), (2, [1]), (None, [])]


def test_a_copy_is_a_file_of_its_own(nas: Nas) -> None:
    nas.file(library("S01E01"), GB)
    nas.file("DL/Some.Show.S01E01.1080p-GRP/e.s01e01.mkv", GB)
    hash_ = nas.torrent("DL/Some.Show.S01E01.1080p-GRP")
    nas.scan()
    detail = nas.detail(SHOW)
    found = {(e["file_name"], e["location"], *e["torrents"]) for e in detail["episodes"]}
    assert found == {(library("S01E01").rpartition("/")[2], "copied"), ("e.s01e01.mkv", "copied", hash_)}
    assert sum(e["size"] for e in detail["episodes"]) == detail["size"]


def test_another_version_in_the_downloads(nas: Nas) -> None:
    download(nas, "DL/Some.Show.S01", "S01E01")
    nas.file("DL/Some.Show.S01/some.show.s01e02.720p.mkv", 2 * GB)
    nas.scan()
    assert {code: (e["location"], e["file_name"]) for code, e in episodes(nas).items()} == {
        "S01E01": ("linked", "Some Show - S01E01 - Name WEBDL-1080p.mkv"),
        "S01E02": ("downloads", "some.show.s01e02.720p.mkv"),
    }


def test_a_series_that_is_only_in_the_downloads(nas: Nas) -> None:
    nas.file("DL/Some.Show.S01.720p-GRP/a.s01e01.mkv", GB)
    nas.file("DL/Some.Show.S02E01.mkv", GB)
    hash_ = nas.torrent("DL/Some.Show.S01.720p-GRP")
    nas.scan()
    found = episodes(nas, "DL/Some.Show.S01.720p-GRP")
    assert {code: (e["location"], e["resolution"], e["torrents"]) for code, e in found.items()} == {
        "S01E01": ("downloads", "720p", [hash_]),
        "S02E01": ("downloads", None, []),
    }


def test_symlinked_episodes(nas: Nas) -> None:
    nas.file("DL/Some.Show.S01E01/a.s01e01.mkv", GB)
    nas.symlink("DL/Some.Show.S01E01/a.s01e01.mkv", library("S01E01"))
    nas.symlink("nowhere.mkv", library("S01E02"))
    hash_ = nas.torrent("DL/Some.Show.S01E01")
    nas.scan()
    found = {code: (e["location"], e["size"], e["torrents"]) for code, e in episodes(nas).items()}
    assert found == {"S01E01": ("linked", GB, [hash_]), "S01E02": ("library", 0, [])}


def test_a_whole_season_that_is_a_symlink(nas: Nas) -> None:
    nas.file("DL/Some.Show.S01/a.s01e01.mkv", GB)
    nas.file(library("S02E01"), GB)
    nas.symlink("DL/Some.Show.S01", f"{SHOW}/Season 01")
    nas.plex.section("2", "show", "/plex/shows")
    nas.plex.add("2", 4, f"/plex/{SHOW}/Season 01/a.s01e01.mkv", parentIndex=1, index=1, title="Pilot", viewCount=1)
    nas.scan()
    found = {code: (e["location"], e["title"], e["watch"]["state"]) for code, e in episodes(nas).items()}
    assert found == {"S01E01": ("linked", "Pilot", "watched"), "S02E01": ("library", None, "not_in_plex")}


def test_only_series_have_episodes(nas: Nas) -> None:
    title, _ = nas.film()
    nas.file("courses/Python/Season 01/Lesson S01E01.mp4", GB)
    nas.scan()
    assert nas.detail(title)["episodes"] == nas.detail("courses/Python")["episodes"] == []


# ---- Plex ----


def test_what_plex_says(nas: Nas) -> None:
    for code in ("S01E01", "S01E02E03", "S01E04", "S01E05"):
        nas.file(library(code), GB)
    nas.file(f"{SHOW}/Season 01/Other version S01E01.mkv", 2 * GB)
    nas.plex.section("2", "show", "/plex/shows")

    def add(code: str, number: int, **more: Any) -> str:
        return nas.plex.add("2", 4, f"/plex/{library(code)}", parentIndex=1, index=number, **more)

    nas.plex.viewed(add("S01E01", 1, title="Pilot"), 2, 1_760_000_000)
    add("S01E02E03", 3, title="Part two", viewCount=2, lastViewedAt=1_750_000_000)
    add("S01E02E03", 2, title="Part one", viewCount=1)
    add("S01E04", 4, title="Last", viewOffset=5)
    nas.scan()
    found = {e["file_name"]: e for e in nas.detail(SHOW)["episodes"]}
    assert [(e["title"], e["watch"]["state"], e["watch"]["plays"]) for _, e in sorted(found.items())] == [
        (None, "not_in_plex", 0),  # The other version
        ("Pilot", "watched", 1),
        ("Part one / Part two", "watched", 3),
        ("Last", "partial", 0),
        (None, "not_in_plex", 0),
    ]
    assert found[library("S01E01").rpartition("/")[2]]["watch"] == {
        "state": "watched",
        "last_viewed_at": "2025-10-09T08:53:20Z",
        "last_viewed_by": "mathilde",
        "plays": 1,
        "episodes_watched": None,
        "episodes_total": None,
    }


def test_without_plex(nas: Nas) -> None:
    nas.file(library("S01E01"), GB)
    nas.without("plex")
    nas.scan()
    assert episodes(nas)["S01E01"]["watch"]["state"] == "unknown"


# ---- Speed ----


@pytest.mark.parametrize("unfinished", [False, True])
def test_a_series_of_700_episodes(nas: Nas, unfinished: bool) -> None:
    """A pack for each season, and a torrent for each episode as well."""
    nas.plex.section("2", "show", "/plex/shows")
    more = {"percentDone": 0.99, "status": 4} if unfinished else {}
    every = []
    for season in range(1, 15):
        codes = [f"S{season:02}E{number:02}" for number in range(1, 51)]
        every += codes
        download(nas, f"DL/Some.Show.S{season:02}-PACK", *codes)
        nas.torrent(f"DL/Some.Show.S{season:02}-PACK", **more)
        for number, code in enumerate(codes, 1):
            download(nas, f"DL/Some.Show.{code}-GRP", code)
            nas.torrent(f"DL/Some.Show.{code}-GRP", **more)
            nas.plex.add("2", 4, f"/plex/{library(code)}", parentIndex=season, index=number, title=code)
    nas.scan()
    id_ = nas.title(SHOW)["id"]
    start = time.perf_counter()
    detail = nas.state.detail(id_)
    took = time.perf_counter() - start
    print(f"700 episodes: {took * 1000:.0f} ms")
    assert [episode["title"] for episode in detail["episodes"]] == every
    assert {len(episode["torrents"]) for episode in detail["episodes"]} == {2}
    assert took < 0.5
