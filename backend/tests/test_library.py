"""What belongs together, from real files and answers like those of the real services."""

import json
import os
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from cleanout import scanner
from cleanout.library import build
from cleanout.scanner import Listing

from .conftest import GB, MB, Nas


def seasons(nas: Nas, path: str) -> dict[int, dict[str, Any]]:
    return {season["number"]: season for season in nas.detail(path)["seasons"]}


def states(nas: Nas, path: str) -> dict[str, str]:
    """The state of each file of a title, by its path below the share."""
    return {os.path.relpath(file["path"], nas.share): file["state"] for file in nas.detail(path)["files"]}


# ---- Films ----


def test_hard_linked_film(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    hash_ = nas.torrent(entry, ratio=3.5)
    nas.scan()
    film = nas.title(title)
    assert list(nas.titles()) == [title]
    assert (film["name"], film["year"], film["kind"], film["location"]) == ("Heat", 1995, "movie", "linked")
    assert film["library"] == {"id": "movies", "name": "Movies"}
    assert film["sizes"] == {"library_only": 2000, "linked": 10 * GB, "downloads_only": 500, "duplicate": 0}
    assert film["size"] == 10 * GB + 2500
    assert film["file_count"] == 3
    assert film["resolution"] == "1080p"
    assert [torrent["hash"] for torrent in film["torrents"]] == [hash_]
    assert film["ratio"] == film["ratio_min"] == pytest.approx(3.5)
    assert film["torrents"][0]["goal_met"] is True
    assert film["torrents"][0]["trackers"] == ["tracker.example"]


def test_film_in_the_library_only(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/Heat.mkv", 5 * GB)
    nas.scan()
    film = nas.title("movies/Heat (1995)")
    assert (film["location"], film["torrents"], film["ratio"], film["ratio_min"]) == ("library", [], None, None)
    assert film["watch"]["state"] == "not_in_plex"


def test_seeding_goal(nas: Nas) -> None:
    for name, more in (
        ("New", {"ratio": 0.2, "secondsSeeding": 2 * 86400}),
        ("Ratio", {"ratio": 1.0, "secondsSeeding": 60}),
        ("Old", {"ratio": 0.1, "secondsSeeding": 14 * 86400}),
        ("Unfinished", {"ratio": 2.0, "percentDone": 0.5, "status": 4}),
    ):
        nas.torrent(nas.film(name)[1], **more)
    nas.scan()
    met = {title["name"]: title["torrents"][0]["goal_met"] for title in nas.titles().values()}
    assert met == {"New": False, "Ratio": True, "Old": True, "Unfinished": False}


def test_copy_instead_of_link(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/Heat (1995).mkv", 5 * GB)
    nas.file("DL/radarr/Heat.1995.1080p-GRP/heat.mkv", 5 * GB)
    nas.scan()
    film = nas.title("movies/Heat (1995)")
    assert list(nas.titles()) == ["movies/Heat (1995)"]
    assert film["location"] == "copied"
    assert film["sizes"] == {"library_only": 5 * GB, "linked": 0, "downloads_only": 5 * GB, "duplicate": 5 * GB}


@pytest.mark.parametrize(
    ("release", "size"),
    [
        ("Ronin.1998.1080p-GRP/ronin.mkv", 5 * GB),  # Another film that happens to have the same size
        ("Heat.2013.1080p-GRP/heat.mkv", 5 * GB),  # Another year
        ("Heat.1995.1080p-GRP/heat.mkv", 5 * GB + 1),  # Another version
        ("Heat.1995.1080p-GRP/heat-sample.mkv", 5 * GB),
    ],
)
def test_not_a_copy(nas: Nas, release: str, size: int) -> None:
    nas.file("movies/Heat (1995)/Heat (1995).mkv", 5 * GB)
    nas.file(f"DL/radarr/{release}", size)
    nas.scan()
    assert len(nas.titles()) == 2
    assert nas.title("movies/Heat (1995)")["location"] == "library"


def test_small_files_are_never_copies(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/Heat (1995).mkv", 9 * MB)
    nas.file("DL/radarr/Heat.1995.1080p-GRP/heat.mkv", 9 * MB)
    nas.scan()
    assert nas.title("movies/Heat (1995)")["location"] == "library"


def test_symlink_from_the_library_to_the_download(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995-GRP/heat.mkv", 5 * GB)
    nas.symlink("DL/radarr/Heat.1995-GRP/heat.mkv", "movies/Heat (1995)/Heat (1995).mkv")
    nas.scan()
    film = nas.title("movies/Heat (1995)")
    assert list(nas.titles()) == ["movies/Heat (1995)"]
    assert (film["location"], film["has_symlinks"], film["size"], film["file_count"]) == ("linked", True, 5 * GB, 1)
    assert states(nas, "movies/Heat (1995)")["movies/Heat (1995)/Heat (1995).mkv"] == "symlink"


def test_symlink_to_a_whole_folder(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995-GRP/heat.mkv", 5 * GB)
    nas.symlink("DL/radarr/Heat.1995-GRP", "movies/Heat (1995)")
    nas.scan()
    film = nas.title("movies/Heat (1995)")
    assert list(nas.titles()) == ["movies/Heat (1995)"]
    assert (film["location"], film["size"]) == ("linked", 5 * GB)


def test_symlink_that_leads_nowhere(nas: Nas) -> None:
    nas.symlink("DL/radarr/gone/heat.mkv", "movies/Heat (1995)/Heat (1995).mkv")
    nas.scan()
    film = nas.title("movies/Heat (1995)")
    assert (film["location"], film["size"], film["file_count"]) == ("library", 0, 1)
    assert list(states(nas, "movies/Heat (1995)").values()) == ["broken_symlink"]


def test_names_of_the_same_file_have_the_same_id(nas: Nas) -> None:
    library = "movies/Heat (1995)"
    nas.file("DL/Heat.1995/heat.mkv", GB)
    nas.link("DL/Heat.1995/heat.mkv", f"{library}/heat.mkv")
    nas.symlink("DL/Heat.1995/heat.mkv", f"{library}/absolute.mkv")
    nas.symlink(f"{library}/absolute.mkv", f"{library}/symlink to a symlink.mkv")
    nas.symlink(f"{library}/heat.mkv", "DL/Heat.1995/from the downloads.mkv")
    nas.file("DL/Heat.Again/heat.mkv", GB)  # Same name and size, but another file
    nas.file("not ours/heat.mkv", GB)
    for name in ("one", "two"):
        nas.symlink("not ours/heat.mkv", f"{library}/outside {name}.mkv")
        nas.symlink("gone.mkv", f"{library}/broken {name}.mkv")
    nas.scan()
    files = nas.detail(library)["files"]
    assert {os.path.basename(f["path"]): f["state"] for f in files if "Again" in f["path"]} == {"heat.mkv": "copy"}
    together: dict[str, set[str]] = {}
    for file in files:
        name = os.path.relpath(file["path"], nas.share).removeprefix(f"{library}/")
        together.setdefault(file["file_id"], set()).add(name)
    downloads = ["DL/Heat.1995/from the downloads.mkv", "DL/Heat.1995/heat.mkv"]
    assert sorted(map(sorted, together.values())) == [
        [*downloads, "absolute.mkv", "heat.mkv", "symlink to a symlink.mkv"],
        ["DL/Heat.Again/heat.mkv"],
        ["broken one.mkv"],
        ["broken two.mkv"],
        ["outside one.mkv", "outside two.mkv"],
    ]


def test_old_version_after_an_upgrade(nas: Nas) -> None:
    title, _ = nas.film("Heat", 1995)
    nas.file("DL/radarr/Heat.1995.720p.HDTV-OLD/old.mkv", 2 * GB)
    nas.scan()
    old = nas.title("DL/radarr/Heat.1995.720p.HDTV-OLD")
    assert (old["location"], old["kind"], old["library"]) == ("downloads", "movie", None)
    assert old["related_id"] == nas.title(title)["id"]
    assert nas.title(title)["related_id"] is None


def test_trilogy_with_two_films_in_the_library(nas: Nas) -> None:
    pack = "DL/radarr/Trilogy.1080p-GRP"
    for number, size in ((1, 3 * GB), (2, 4 * GB), (3, 5 * GB)):
        nas.file(f"{pack}/Part.{number}.mkv", size)
    nas.file(f"{pack}/info.nfo", 700)
    nas.link(f"{pack}/Part.1.mkv", "movies/Part One (2001)/one.mkv")
    nas.link(f"{pack}/Part.2.mkv", "movies/Part Two (2003)/two.mkv")
    nas.torrent(pack)
    nas.scan()
    one, two = nas.title("movies/Part One (2001)"), nas.title("movies/Part Two (2003)")
    assert one["location"] == two["location"] == "linked"
    # What isn't linked to either belongs to the first by name
    assert one["size"] == 3 * GB + 5 * GB + 700
    assert two["size"] == 4 * GB
    [download] = nas.detail("movies/Part Two (2003)")["downloads"]
    assert download["size"] == 12 * GB + 700
    assert download["linked_size"] == 7 * GB
    assert download["shared_with"] == [{"id": one["id"], "name": "Part One (2001)"}]


def test_cross_seeds(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.link(f"{entry}/heat.mkv", "DL/cross/Heat.1995.Other/heat.mkv")
    first = nas.torrent(entry, ratio=1.0)
    second = nas.torrent("DL/cross/Heat.1995.Other", ratio=0.1)
    third = nas.torrent(entry, ratio=0.5)  # The very same files
    nas.scan()
    film = nas.title(title)
    assert list(nas.titles()) == [title]
    assert {torrent["hash"] for torrent in film["torrents"]} == {first, second, third}
    assert film["ratio_min"] == pytest.approx(0.1)
    assert film["sizes"]["linked"] == 5 * GB
    downloads = nas.detail(title)["downloads"]
    assert [len(download["torrents"]) for download in downloads] == [1, 2]
    assert {file["links"] for file in nas.detail(title)["files"] if file["state"] == "linked"} == {3}


def test_the_same_film_twice_as_files_of_their_own(nas: Nas) -> None:
    """Both take up space, so they are two titles. test_duplicates.py has those with the same file."""
    title, _ = nas.film(size=5 * GB)
    nas.file("kids/Heat (1995)/heat.mkv", 5 * GB)
    nas.file("movies/Heat (1995) again/heat.mkv", 1 * GB)
    nas.scan()
    assert set(nas.titles()) == {title, "kids/Heat (1995)", "movies/Heat (1995) again"}
    assert nas.title(title)["folders"] == []
    assert nas.title(title)["cleanup_problem"] is None


def test_loose_files(nas: Nas) -> None:
    nas.file("DL/Heat.1995.1080p-GRP.mkv", 5 * GB)
    nas.link("DL/Heat.1995.1080p-GRP.mkv", "movies/Heat (1995).mkv")
    nas.file("movies/Thumbs.db", 10)  # Not a title
    nas.torrent("DL/Heat.1995.1080p-GRP.mkv")
    nas.scan()
    assert list(nas.titles()) == ["movies/Heat (1995).mkv"]
    film = nas.title("movies/Heat (1995).mkv")
    assert (film["name"], film["year"], film["location"], len(film["torrents"])) == ("Heat", 1995, "linked", 1)


def test_folder_with_only_leftovers(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/poster.jpg", 2000)
    nas.scan()
    assert nas.title("movies/Heat (1995)")["location"] == "library"
    assert nas.title("movies/Heat (1995)")["size"] == 2000


# ---- Series: packs and single episodes ----

PACK = "DL/sonarr/Some.Show.{}.1080p.WEB-GRP"


def episode(nas: Nas, entry: str, code: str, size: int = GB, name: str | None = None) -> None:
    """Downloads an episode into an entry and links it into the library. `code` is S01E02, or S01E01E02."""
    file = f"{entry}/some.show.{code.lower()}.mkv"
    nas.file(file, size)
    nas.link(file, f"shows/Some Show/Season {code[1:3]}/Some Show - {name or code}.mkv")


def test_mixed_packs_and_singles_within_a_season(nas: Nas) -> None:
    """Season 1 is a pack, season 2 is singles, and season 3 is both, with one episode in a pack and a single."""
    for code in ("S01E01", "S01E02"):
        episode(nas, PACK.format("S01"), code)
    for code in ("S02E01", "S02E02"):
        episode(nas, PACK.format(code), code)
    for code in ("S03E01", "S03E02"):
        episode(nas, PACK.format("S03"), code)
    nas.link(f"{PACK.format('S03')}/some.show.s03e02.mkv", f"{PACK.format('S03E02')}/some.show.s03e02.mkv")
    episode(nas, PACK.format("S03E03"), "S03E03")
    nas.file("DL/some.show.s03e04.mkv", GB)  # A loose file
    nas.link("DL/some.show.s03e04.mkv", "shows/Some Show/Season 03/Some Show - S03E04.mkv")
    for entry in sorted(p for p in (nas.dl / "sonarr").iterdir()):
        nas.torrent(entry.relative_to(nas.share))
    nas.torrent("DL/some.show.s03e04.mkv")
    nas.scan()

    assert list(nas.titles()) == ["shows/Some Show"]
    show = nas.title("shows/Some Show")
    assert (show["location"], show["season_count"], show["size"]) == ("linked", 3, 8 * GB)
    found = seasons(nas, "shows/Some Show")
    assert {n: s["episode_count"] for n, s in found.items()} == {1: 2, 2: 2, 3: 4}
    assert {n: s["torrent_count"] for n, s in found.items()} == {1: 1, 2: 2, 3: 4}
    assert {n: s["size"] for n, s in found.items()} == {1: 2 * GB, 2: 2 * GB, 3: 4 * GB}
    assert {s["location"] for s in found.values()} == {"linked"}


def test_one_torrent_for_all_seasons(nas: Nas) -> None:
    for code in ("S01E01", "S02E01"):
        episode(nas, PACK.format("S01-S02"), code)
    nas.file(f"{PACK.format('S01-S02')}/Some.Show.S02E02.mkv", GB)  # Never imported
    nas.torrent(PACK.format("S01-S02"))
    nas.scan()
    found = seasons(nas, "shows/Some Show")
    assert {n: (s["torrent_count"], s["size"]) for n, s in found.items()} == {1: (1, GB), 2: (1, 2 * GB)}


def test_the_library_decides_the_season(nas: Nas) -> None:
    """The release counts in another way than the library does."""
    nas.file("DL/sonarr/Some.Show.S02E01-GRP/ep.mkv", GB)
    nas.link("DL/sonarr/Some.Show.S02E01-GRP/ep.mkv", "shows/Some Show/Specials/Some Show - S00E05.mkv")
    nas.scan()
    found = seasons(nas, "shows/Some Show")
    assert list(found) == [0]
    assert found[0]["episode_count"] == 1


def test_files_with_several_episodes(nas: Nas) -> None:
    nas.file("shows/Some Show/Season 01/Some Show - S01E01E02.mkv", GB)
    nas.file("shows/Some Show/Season 01/Some Show - S01E03-E04.mkv", GB)
    nas.file("shows/Some Show/Season 01/Some Show - S01E05-07.mkv", GB)
    nas.file("shows/Some Show/Season 01/Something else.mkv", GB)
    nas.file("shows/Some Show/Season 01/Some Show - S01E01E02.en.srt", 100)
    nas.scan()
    assert seasons(nas, "shows/Some Show")[1]["episode_count"] == 8


def test_partly_linked_series(nas: Nas) -> None:
    nas.file("shows/Some Show/Season 01/Some Show - S01E01.mkv", GB)
    episode(nas, PACK.format("S02"), "S02E01")
    nas.scan()
    assert nas.title("shows/Some Show")["location"] == "partial"
    assert {n: s["location"] for n, s in seasons(nas, "shows/Some Show").items()} == {1: "library", 2: "linked"}


def test_copied_episode_isnt_mixed_up_with_another_of_the_same_size(nas: Nas) -> None:
    for number in (1, 2, 3):
        nas.file(f"shows/Some Show/Season 01/Some Show - S01E0{number}.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01E02.1080p-GRP/some.show.s01e02.mkv", GB)
    nas.scan()
    assert list(nas.titles()) == ["shows/Some Show"]
    show = nas.title("shows/Some Show")
    assert (show["location"], show["sizes"]["duplicate"], show["size"]) == ("copied", GB, 4 * GB)


def test_series_only_in_the_downloads_is_one_title(nas: Nas) -> None:
    nas.file("DL/sonarr/Some.Show.S01.1080p-GRP/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01.1080p-GRP/Some.Show.S01E02.mkv", GB)
    nas.file("DL/sonarr/some.show.s02e01.720p/some.show.s02e01.mkv", GB)
    nas.file("DL/Some.Show.S02E02E03.mkv", GB)
    nas.scan()
    [(path, show)] = nas.titles().items()
    assert (show["location"], show["kind"], show["name"]) == ("downloads", "tv", "Some Show")
    assert show["season_count"] == 2
    assert len(nas.detail(path)["downloads"]) == 3
    assert {n: s["episode_count"] for n, s in seasons(nas, path).items()} == {1: 2, 2: 3}


def test_series_left_in_the_downloads_is_related_to_the_library(nas: Nas) -> None:
    episode(nas, PACK.format("S01"), "S01E01")
    nas.file("DL/sonarr/Some.Show.S01E01.480p-OLD/old.mkv", 100 * MB)
    nas.scan()
    old = nas.title("DL/sonarr/Some.Show.S01E01.480p-OLD")
    assert old["related_id"] == nas.title("shows/Some Show")["id"]


# ---- Kinds ----


@pytest.mark.parametrize(
    ("files", "labels", "kind"),
    [
        (["DL/Some.Film.2019.1080p/film.mkv"], [], "movie"),
        (["DL/Some.Film.2019.1080p/readme.txt"], [], "other"),
        (["DL/radarr/xyz-123/abc.mkv"], [], "movie"),
        (["DL/sonarr/xyz-123/abc.mkv"], [], "tv"),
        (["DL/xyz-123/abc.mkv"], ["tv-sonarr"], "tv"),
        (["DL/xyz-123/Show.S01E01.mkv"], [], "tv"),
        (["DL/Album (2019)/01 Song.flac"], [], "other"),
        (["DL/linux.iso"], [], "other"),
    ],
)
def test_what_a_download_is(nas: Nas, files: list[str], labels: list[str], kind: str) -> None:
    for file in files:
        nas.file(file)
    nas.torrent("/".join(files[0].split("/")[: 3 if files[0].count("/") == 3 else 2]), labels=labels)
    nas.scan()
    assert [title["kind"] for title in nas.titles().values()] == [kind]


@pytest.mark.parametrize(
    ("entry", "labels"), [("DL/lidarr/Band.Live.2019.1080p", []), ("DL/Band.Live.2019.1080p", ["lidarr"])]
)
def test_a_concert_from_lidarr_isnt_a_film(nas: Nas, entry: str, labels: list[str]) -> None:
    nas.file(f"{entry}/band.live.2019.mkv", GB)
    nas.torrent(entry, labels=labels)
    nas.scan()
    assert [title["kind"] for title in nas.titles().values()] == ["other"]


def test_a_season_has_the_torrent_that_seeds_from_its_library_folder(nas: Nas) -> None:
    for folder in ("Season 02", "Some.Show.S03.1080p-GRP"):
        nas.file(f"shows/Some Show/{folder}/Some Show - S{folder.split('.S')[-1][:2]}E01.mkv", GB)
    nas.torrent("shows/Some Show/Some.Show.S03.1080p-GRP", ratio=0.8)
    nas.scan()
    found = {number: season["torrent_count"] for number, season in seasons(nas, "shows/Some Show").items()}
    assert found == {2: 0, 3: 1}
    assert seasons(nas, "shows/Some Show")[3]["ratio_min"] == pytest.approx(0.8)


def test_library_of_kind_other(nas: Nas) -> None:
    nas.file("DL/Course.S01E01/lesson.mp4", GB)
    nas.link("DL/Course.S01E01/lesson.mp4", "courses/Python/Season 01/Lesson S01E01.mp4")
    nas.scan()
    course = nas.title("courses/Python")
    assert (course["kind"], course["season_count"], course["location"]) == ("other", None, "linked")
    assert nas.detail("courses/Python")["seasons"] == []


# ---- Where things are ----


def test_ignored_and_excluded_folders(nas: Nas) -> None:
    nas.file("movies/@Recycle/Old (2000)/old.mkv", GB)
    nas.file("movies/Heat (1995)/.@__thumb/heat.jpg", GB)
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("DL/excluded/Book/book.epub", GB)
    nas.scan()
    assert list(nas.titles()) == ["movies/Heat (1995)"]
    assert nas.title("movies/Heat (1995)")["size"] == GB


def test_download_folders_that_transmission_reports_are_looked_into(nas: Nas) -> None:
    nas.file("DL/manual/films/Heat.1995.1080p/heat.mkv", GB)
    nas.file("DL/manual/films/Ronin.1998.1080p/ronin.mkv", GB)
    nas.torrent("DL/manual/films/Heat.1995.1080p")
    nas.scan()
    assert set(nas.titles()) == {"DL/manual/films/Heat.1995.1080p", "DL/manual/films/Ronin.1998.1080p"}


def test_torrent_that_is_still_downloading(nas: Nas) -> None:
    nas.file("DL/incomplete/Heat.1995.1080p/heat.mkv.part", GB)
    nas.transmission.incomplete = str(nas.dl / "incomplete")
    nas.transmission.add(nas.dl / "radarr", ["Heat.1995.1080p/heat.mkv"], 5 * GB, percentDone=0.2, status=4)
    nas.scan()
    film = nas.title("DL/incomplete/Heat.1995.1080p")
    assert (film["kind"], film["location"], film["torrents"][0]["state"]) == ("movie", "downloads", "downloading")


def test_path_maps(nas: Nas) -> None:
    title, entry = nas.film()
    nas.configure(
        transmission=nas.make_config(
            transmission={"url": "http://t", "username": "u", "path_map": {"/downloads": str(nas.dl)}}
        ).transmission
    )
    folder = entry.partition("/radarr/")[2]
    nas.transmission.add("/downloads/radarr", [f"{folder}/heat.mkv"], 10 * GB)
    nas.scan()
    assert len(nas.title(title)["torrents"]) == 1


def test_torrents_in_unknown_folders_give_a_hint(nas: Nas) -> None:
    nas.film()
    nas.transmission.add("/downloads/radarr", ["Heat.1995/heat.mkv"], GB)
    nas.scan()
    source = nas.state.status_view()["sources"]["transmission"]
    assert source["state"] == "ok"
    assert "path_map" in source["message"]
    assert "/downloads/radarr" in source["message"]


def test_torrent_states(nas: Nas) -> None:
    wanted = {
        "Seeding": ({"status": 6}, "seeding"),
        "Waiting": ({"status": 5}, "queued"),
        "Stopped": ({"status": 0}, "stopped"),
        "Checking": ({"status": 2}, "checking"),
        "Loading": ({"status": 4, "percentDone": 0.5}, "downloading"),
        "Warning": ({"status": 6, "error": 1, "errorString": "Slow down"}, "seeding"),
        "Refused": ({"status": 6, "error": 2, "errorString": "Unregistered torrent"}, "error"),
        "Local": ({"status": 0, "error": 3, "errorString": "No data found"}, "error"),
    }
    for name, (more, _) in wanted.items():
        nas.torrent(nas.film(name)[1], **more)
    nas.scan()
    torrents = {title["name"]: title["torrents"][0] for title in nas.titles().values()}
    assert {name: torrent["state"] for name, torrent in torrents.items()} == {n: s for n, (_, s) in wanted.items()}
    assert torrents["Refused"]["error"] == "Unregistered torrent"
    assert torrents["Seeding"]["error"] is None


# ---- Names ----


def test_difficult_names(nas: Nas) -> None:
    for name in ("Blåbærsyltetøy & Ærlighet", 'It\'s "Quoted"', "100% #1?", "千と千尋の神隠し", "A" * 200):
        nas.film(name, 2001)
    nas.scan()
    assert len(nas.titles()) == 5
    assert {title["location"] for title in nas.titles().values()} == {"linked"}


def test_invalid_utf8(nas: Nas) -> None:
    folder = os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)"
    os.mkdir(folder)
    with open(folder + b"/Bj\xf8rn.mkv", "wb") as file:
        file.truncate(GB)
    nas.scan()
    [film] = nas.titles().values()
    assert (film["name"], film["year"], film["size"]) == ("Bj\ufffdrn", 1999, GB)
    assert nas.state.detail(film["id"])["id"] == film["id"]


def test_names_written_in_another_unicode_form(nas: Nas) -> None:
    """A Mac writes å as two characters, and services don't all keep that."""
    nfd = unicodedata.normalize("NFD", "Blå (2001)")
    nfc = unicodedata.normalize("NFC", "Blå (2001)")
    release = unicodedata.normalize("NFD", "Blå.2001.1080p")
    nas.file(f"DL/radarr/{release}/film.mkv", GB)
    nas.link(f"DL/radarr/{release}/film.mkv", f"movies/{nfd}/film.mkv")
    nas.transmission.add(nas.dl / "radarr", [unicodedata.normalize("NFC", release) + "/film.mkv"], GB)
    nas.radarr.add("Blue", nas.share / "movies" / nfc, 2001)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", 1, f"/plex/movies/{nfc}/film.mkv", viewCount=1, lastViewedAt=1_700_000_000)
    nas.scan()
    film = nas.title(f"movies/{nfd}")
    assert film["name"] == "Blue"
    assert film["watch"]["state"] == "watched"
    assert len(film["torrents"]) == 1


@pytest.mark.parametrize(("on_disk", "in_transmission"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_download_folder_written_in_another_unicode_form(nas: Nas, on_disk: Any, in_transmission: Any) -> None:
    folder = unicodedata.normalize(on_disk, "DL/på")
    nas.file(f"{folder}/Heat.1995.1080p/heat.mkv", GB)
    nas.file(f"{folder}/Ronin.1998.1080p/ronin.mkv", GB)
    theirs = unicodedata.normalize(in_transmission, f"{nas.share}/{folder}")
    nas.transmission.add(theirs, ["Heat.1995.1080p/heat.mkv"], GB)
    nas.scan()
    assert {title["name"]: len(title["torrents"]) for title in nas.titles().values()} == {"Heat": 1, "Ronin": 0}


def test_folders_of_seasons_in_the_library(nas: Nas) -> None:
    for path in (
        "Season 1/Some Show - 01.mkv",
        "Season 02/Some Show - 01.mkv",
        "Some.Show.S03.1080p.WEB-GRP/some.show.301.mkv",
        "Some.Show.S04E05.1080p.WEB-GRP/abc.mkv",
        "Specials/Some Show - 01.mkv",
    ):
        nas.file(f"shows/Some Show/{path}", GB)
    nas.scan()
    assert list(seasons(nas, "shows/Some Show")) == [0, 1, 2, 3, 4]


# ---- Plex ----


def test_who_watched_what(nas: Nas) -> None:
    for name in ("Never", "Owner", "Other", "Both", "Started", "Unknown"):
        nas.file(f"movies/{name} (2000)/{name}.mkv", GB)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.section("9", "artist", "/plex/music")

    def add(name: str, **more: Any) -> str:
        return nas.plex.add("1", 1, f"/plex/movies/{name} (2000)/{name}.mkv", **more)

    add("Never")
    add("Owner", viewCount=2, lastViewedAt=1_700_000_500)
    other = add("Other")
    both = add("Both", viewCount=1, lastViewedAt=1_700_000_100)
    add("Started", viewOffset=1000)
    nas.plex.viewed(other, 2, 1_700_000_900)
    nas.plex.viewed(both, 1, 1_700_000_100)
    nas.plex.viewed(both, 2, 1_700_000_200)
    nas.plex.viewed(both, 2, 1_700_000_300)
    nas.scan()
    watch = {title["name"]: title["watch"] for title in nas.titles().values()}
    seen = {name: (w["state"], w["plays"], w["last_viewed_by"]) for name, w in watch.items()}
    assert seen == {
        "Never": ("never", 0, None),
        "Owner": ("watched", 2, "owner"),
        "Other": ("watched", 1, "mathilde"),
        "Both": ("watched", 3, "mathilde"),
        "Started": ("partial", 0, None),
        "Unknown": ("not_in_plex", 0, None),
    }
    assert watch["Both"]["last_viewed_at"] == "2023-11-14T22:18:20Z"
    assert watch["Owner"]["episodes_total"] is None


def test_watched_episodes(nas: Nas) -> None:
    nas.plex.section("2", "show", "/plex/shows")
    show = nas.plex.add("2", 2, addedAt=1_600_000_000)
    for season, number in ((1, 1), (1, 2), (2, 1), (2, 2)):
        name = f"Season 0{season}/Some Show - S0{season}E0{number}.mkv"
        nas.file(f"shows/Some Show/{name}", GB)
        key = nas.plex.add("2", 4, f"/plex/shows/Some Show/{name}", parentIndex=season, grandparentRatingKey=show)
        if (season, number) != (2, 2):
            nas.plex.viewed(key, 2, 1_700_000_000 + season * 10 + number)
    nas.scan()
    watch = nas.title("shows/Some Show")["watch"]
    assert (watch["state"], watch["episodes_watched"], watch["episodes_total"]) == ("partial", 3, 4)
    assert nas.title("shows/Some Show")["added_at"] == "2020-09-13T12:26:40Z"
    assert {n: s["watch"]["state"] for n, s in seasons(nas, "shows/Some Show").items()} == {1: "watched", 2: "partial"}


def test_without_plex_nothing_is_known_about_watching(nas: Nas) -> None:
    title, _ = nas.film()
    nas.without("plex")
    nas.scan()
    assert nas.title(title)["watch"]["state"] == "unknown"


# ---- Radarr and Sonarr ----


def test_what_radarr_knows(nas: Nas) -> None:
    title, _ = nas.film("Heat", 1995)
    quality = {"quality": {"quality": {"id": 7, "name": "Bluray-1080p"}}}
    nas.radarr.add("Heat: The Film", nas.share / title, 1996, movieFile=quality)
    nas.scan()
    film = nas.title(title)
    assert (film["name"], film["year"]) == ("Heat: The Film", 1996)
    assert film["arr"] == {"app": "radarr", "monitored": True, "quality": "Bluray-1080p", "ended": None}


def test_what_sonarr_knows(nas: Nas) -> None:
    episode(nas, PACK.format("S01"), "S01E01")
    files = {"episodeFileCount": 3, "sizeOnDisk": 1}
    id_ = nas.sonarr.add("Some Show", nas.share / "shows/Some Show", ended=True, statistics=files, monitored=False)
    for quality in ("WEBDL-720p", "WEBDL-1080p", "WEBDL-1080p"):
        nas.sonarr.episode_files.append({"id": 1, "seriesId": id_, "quality": {"quality": {"name": quality}}})
    nas.scan()
    arr = nas.title("shows/Some Show")["arr"]
    assert arr == {"app": "sonarr", "monitored": False, "quality": "WEBDL-1080p", "ended": True}


def test_radarr_knows_nothing_about_series(nas: Nas) -> None:
    episode(nas, PACK.format("S01"), "S01E01")
    title, _ = nas.film()
    nas.radarr.add("A film", nas.share / "shows/Some Show")
    nas.sonarr.add("A series", nas.share / title)
    nas.scan()
    assert {title["name"]: title["arr"] for title in nas.titles().values()} == {"Heat": None, "Some Show": None}


@pytest.mark.parametrize("event", ["grabbed", "downloadFolderImported"])
def test_history_says_what_an_unreadable_download_is(nas: Nas, event: str) -> None:
    title, _ = nas.film("Heat", 1995)
    episode(nas, PACK.format("S01"), "S01E01")
    nas.file("DL/xyz-abc123/a.mkv", GB)
    nas.file("DL/qrs-def456/b.mkv", GB)
    film = nas.radarr.add("Heat", nas.share / title, 1995)
    show = nas.sonarr.add("Some Show", nas.share / "shows/Some Show", 2010)
    nas.radarr.imported(film, nas.torrent("DL/xyz-abc123"), event)
    nas.sonarr.imported(show, nas.torrent("DL/qrs-def456"), event)
    nas.scan()
    old = nas.title("DL/xyz-abc123")
    assert (old["kind"], old["name"], old["year"], old["location"]) == ("movie", "Heat", 1995, "downloads")
    assert old["related_id"] == nas.title(title)["id"]
    old = nas.title("DL/qrs-def456")
    assert (old["kind"], old["name"], old["location"]) == ("tv", "Some Show", "downloads")
    assert old["related_id"] == nas.title("shows/Some Show")["id"]


def test_an_import_beats_what_it_was_grabbed_for(nas: Nas) -> None:
    nas.file("DL/xyz-abc123/a.mkv", GB)
    hash_ = nas.torrent("DL/xyz-abc123")
    wrong = nas.radarr.add("Wrong", nas.share / "movies/Wrong (2000)")
    right = nas.radarr.add("Right", nas.share / "movies/Right (2000)")
    nas.radarr.imported(wrong, hash_, "grabbed")
    nas.radarr.imported(right, hash_)
    nas.scan()
    assert nas.title("DL/xyz-abc123")["name"] == "Right"


def test_downloads_whose_files_say_nothing_get_the_name_of_their_folder(nas: Nas) -> None:
    """Each torrent has a folder for itself in Transmission, so each file is a download. They aren't one title."""
    for show in ("Alpha", "Beta"):
        nas.file(f"DL/sonarr/{show}/S01E01.mkv", GB)
        nas.transmission.add(nas.dl / "sonarr" / show, ["S01E01.mkv"], GB)
    for film in ("Gamma.2001.1080p", "Delta.2002.1080p"):
        nas.file(f"DL/radarr/{film}/movie.mkv", GB)
        nas.transmission.add(nas.dl / "radarr" / film, ["movie.mkv"], GB)
    nas.scan()
    assert {title["name"] for title in nas.titles().values()} == {"Alpha", "Beta", "Gamma", "Delta"}


def test_loose_episodes_without_a_name_arent_one_series(nas: Nas) -> None:
    for folder in ("DL", "DL/sonarr"):
        nas.file(f"{folder}/S01E01.mkv", GB)
    nas.scan()
    assert len(nas.titles()) == 2


def test_downloads_arent_joined_by_the_history_alone(nas: Nas) -> None:
    """An app can be wrong. Then choosing one film must not take another one with it."""
    film = nas.radarr.add("Heat", nas.share / "movies/Heat (1995)", 1995)
    for name in ("abc-1", "xyz-2"):
        nas.file(f"DL/radarr/{name}/a.mkv", GB)
        nas.radarr.imported(film, nas.torrent(f"DL/radarr/{name}"))
    nas.scan()
    assert {path: title["name"] for path, title in nas.titles().items()} == {
        "DL/radarr/abc-1": "Heat",
        "DL/radarr/xyz-2": "Heat",
    }


@pytest.mark.parametrize("name", ["Show.S01-03.1080p", "Show.S01-S03.1080p", "Show Seasons 1-3", "Show Season 1 & 2"])
def test_a_range_of_seasons_isnt_its_first_one(nas: Nas, name: str) -> None:
    nas.file(f"DL/sonarr/{name}/Disc 2/05.mkv", GB)
    nas.scan()
    [path] = nas.titles()
    assert nas.detail(path)["seasons"] == [] or nas.detail(path)["seasons"][0]["number"] is None


@pytest.mark.parametrize("containers", [["films/radarr"], ["films/radarr", "films"]])
def test_a_folder_around_a_container_is_one_too(nas: Nas, containers: list[str]) -> None:
    nas.config = nas.make_config(downloads=[{"path": "DL", "containers": containers}])
    nas.film(dl="DL/films/radarr")
    nas.file("DL/films/radarr/Other.1999.1080p/other.mkv", GB)
    nas.file("DL/films/loose.2001.mkv", GB)
    nas.scan()
    downloads = nas.detail("movies/Heat (1995)")["downloads"]
    assert [Path(download["path"]).name for download in downloads] == ["Heat.1995.1080p.BluRay.x264-GRP"]
    assert len(nas.titles()) == 3


@pytest.mark.parametrize("what", ["folder", "file", "symlink"])
def test_exclude_written_in_another_unicode_form(nas: Nas, what: str) -> None:
    nfc, nfd = (unicodedata.normalize(form, "Bøker på lur.mkv") for form in ("NFC", "NFD"))
    nas.config = nas.make_config(downloads=[{"path": "DL", "exclude": [nfc]}])
    if what == "folder":
        nas.file(f"DL/{nfd}/film.mkv", GB)
    elif what == "file":
        nas.file(f"DL/{nfd}", GB)
    else:
        nas.file("precious/film.mkv", GB)
        nas.symlink("precious/film.mkv", f"DL/{nfd}")
    nas.scan()
    assert nas.titles() == {}


# ---- Indexers ----


def indexers(nas: Nas) -> dict[str, str | None]:
    nas.scan()
    return {path: title["torrents"][0]["indexer"] for path, title in nas.titles().items() if title["torrents"]}


@pytest.mark.parametrize("name", ["Some Indexer", "Some Indexer (Prowlarr)", " Some Indexer  (Prowlarr) "])
def test_the_indexer_is_in_the_history(nas: Nas, name: str) -> None:
    title, entry = nas.film()
    nas.radarr.grabbed(1, nas.torrent(entry), name)  # Also when Radarr doesn't have the film any more
    assert indexers(nas) == {title: "Some Indexer"}


def test_the_newest_grab_of_either_app_has_the_indexer(nas: Nas) -> None:
    title, entry = nas.film()
    hash_ = nas.torrent(entry)
    nas.radarr.grabbed(1, hash_, "Newest", date="2026-03-01T00:00:00Z")
    nas.radarr.grabbed(1, hash_, "Oldest", date="2026-01-01T00:00:00Z")
    nas.sonarr.grabbed(1, hash_, "Middle", date="2026-02-01T00:00:00Z")
    assert indexers(nas) == {title: "Newest"}
    nas.sonarr.grabbed(1, hash_, "Newer", date="2026-04-01T00:00:00Z")
    assert indexers(nas) == {title: "Newer"}


def test_a_torrent_without_history_has_the_indexer_of_the_others_from_its_tracker(nas: Nas) -> None:
    def torrent(name: str, *hosts: str) -> str:
        nas.file(f"DL/{name}.2001.1080p/film.mkv", GB)
        trackers = [{"announce": f"https://{host}:2710/secret-passkey/announce"} for host in hosts]
        return nas.torrent(f"DL/{name}.2001.1080p", trackers=trackers)

    nas.radarr.grabbed(1, torrent("Known", "one.example"), "One")
    torrent("Same", "one.example", "two.example")
    nas.radarr.grabbed(1, torrent("First", "two.example"), "Two")
    nas.sonarr.grabbed(1, torrent("Second", "two.example"), "Two but different")
    torrent("Unsure", "two.example")
    torrent("Alone", "three.example")
    torrent("Nothing")
    gone = torrent("Gone", "three.example")
    nas.radarr.grabbed(1, gone, "Three")
    del nas.transmission.torrents[gone]  # So nobody knows which tracker it had
    found = {Path(path).name.partition(".")[0]: indexer for path, indexer in indexers(nas).items()}
    assert found == {
        "Known": "One",
        "Same": "One",
        "First": "Two",
        "Second": "Two but different",
        "Unsure": "two.example",
        "Alone": "three.example",
        "Nothing": None,
    }


@pytest.mark.parametrize("name", [None, "", " (Prowlarr)", 5, ["a"]])
def test_an_event_without_an_indexer(nas: Nas, name: Any) -> None:
    title, entry = nas.film()
    nas.radarr.grabbed(1, nas.torrent(entry), name)
    assert indexers(nas) == {title: "tracker.example"}


def test_the_page_never_gets_a_passkey(nas: Nas) -> None:
    title, entry = nas.film()
    nas.radarr.grabbed(1, nas.torrent(entry), "Some Indexer")
    nas.film("Ronin", 1998)
    nas.torrent("DL/radarr/Ronin.1998.1080p.BluRay.x264-GRP")
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    for answer in (nas.titles(), nas.detail(title), plan, nas.state.status_view()):
        assert "secret-passkey" not in json.dumps(answer)
    assert "secret-passkey" not in (nas.data / "cache.json").read_text()


def test_a_new_indexer_is_something_to_notice(nas: Nas) -> None:
    _, entry = nas.film()
    hash_ = nas.torrent(entry)
    nas.scan()
    revision = nas.state.revision
    nas.radarr.grabbed(1, hash_, "Some Indexer")
    nas.state.refresh_services()
    assert nas.state.revision > revision


def test_root_folders_are_only_suggestions(nas: Nas) -> None:
    (nas.share / "anime/Some Anime").mkdir(parents=True)
    nas.file("anime/Some Anime/S01E01.mkv", GB)
    nas.sonarr.folders = [str(nas.share / "shows"), "/data/anime", "/data/shows/"]
    nas.configure(
        sonarr=nas.make_config(
            sonarr={"url": "http://sonarr", "path_map": {"/data": str(nas.share)}},
        ).sonarr
    )
    nas.scan()
    suggested = nas.state.status_view()["suggested_libraries"]
    assert suggested == [{"path": str(nas.share / "anime"), "kind": "tv", "app": "sonarr"}]
    assert nas.titles() == {}


def snapshot(nas: Nas, paths: list[str]) -> list[Any]:
    """Everything about linked titles that only the disk may decide."""
    found: list[Any] = []
    titles = nas.titles()
    assert len([t for t in titles.values() if t["library"]]) == len(paths)
    for path in paths:
        title, detail = titles[path], nas.detail(path)
        found.append([path, title["id"], title["kind"], title["location"], title["size"], title["sizes"]])
        found.append([title["season_count"], [t["hash"] for t in title["torrents"]], title["resolution"]])
        found.append(detail["files"])
        found.append([{k: v for k, v in d.items() if k != "shared_with"} for d in detail["downloads"]])
        found.append([[s["number"], s["size"], s["episode_count"], s["torrent_count"]] for s in detail["seasons"]])
    for items in ([paths[0]], [paths[1]], paths, [(paths[-1], [1])]):
        for places in (("library",), ("downloads",), ("library", "downloads", "torrents")):
            for shared in (False, True):
                plan = nas.plan(*items, places=places, shared=shared)
                found.append([plan["files"], plan["freed_bytes"], plan["torrents"], plan["blockers"]])
                found.append([(s["download_path"], s["size"], s["included"]) for s in plan["shared"]])
                found.append([plan["places"][place] for place in ("library", "downloads", "torrents")])
    return found


def test_apps_never_decide_what_is_linked_deleted_or_freed(nas: Nas) -> None:
    """Off, down, right and misleading: for what is in the library, the disk gives the same answer each time."""
    pack = "DL/radarr/Duo.1080p-GRP"
    nas.file(f"{pack}/alpha.mkv", 3 * GB)
    nas.file(f"{pack}/beta.mkv", 4 * GB)
    nas.file(f"{pack}/extra.mkv", 1 * GB)
    nas.link(f"{pack}/alpha.mkv", "movies/Alpha (2001)/alpha.mkv")
    nas.link(f"{pack}/beta.mkv", "movies/Beta (2002)/beta.mkv")
    duo = nas.torrent(pack)
    copied = nas.file("movies/Gamma (2003)/gamma.mkv", 2 * GB).relative_to(nas.share)
    nas.file("DL/radarr/Gamma.2003.1080p-GRP/g.mkv", 2 * GB)
    gamma = nas.torrent("DL/radarr/Gamma.2003.1080p-GRP")
    episode(nas, PACK.format("S01"), "S01E01")
    episode(nas, PACK.format("S01E02"), "S01E02")
    season = nas.torrent(PACK.format("S01"))
    paths = ["movies/Alpha (2001)", "movies/Beta (2002)", str(copied.parent), "shows/Some Show"]

    nas.scan()
    nothing_known = snapshot(nas, paths)

    nas.radarr.add("Alpha", nas.share / paths[0], 2001)
    nas.radarr.add("Beta", nas.share / paths[1], 2002)
    nas.sonarr.add("Some Show", nas.share / paths[3])
    nas.radarr.imported(1, duo)
    nas.sonarr.imported(1, season)
    nas.state.refresh_services()
    assert snapshot(nas, paths) == nothing_known

    # Everything is wrong: the films have each other's folders and names, and the history points to others
    nas.radarr.titles = {}
    nas.radarr.add("Zulu", nas.share / paths[0], 1950)
    nas.radarr.add("Alpha", nas.share / paths[1], 2001)
    nas.radarr.add("Something else", nas.share / paths[2], 1999)
    nas.radarr.add("Some Show", nas.share / paths[3], 1999)
    nas.sonarr.titles = {}
    nas.sonarr.add("Gamma", nas.share / paths[2], 2003)
    nas.sonarr.add("Another Show", nas.share / paths[3], 1999)
    for hash_ in (duo, gamma, season):
        nas.radarr.imported(3, hash_)
        nas.sonarr.imported(1, hash_)
    nas.state.refresh_services()
    assert nas.title(paths[0])["name"] == "Zulu"
    assert snapshot(nas, paths) == nothing_known

    nas.radarr.down = nas.sonarr.down = True
    nas.state.refresh_services()
    assert snapshot(nas, paths) == nothing_known

    nas.without("radarr", "sonarr")
    nas.scan()
    assert snapshot(nas, paths) == nothing_known


def test_the_order_of_the_files_doesnt_matter(nas: Nas) -> None:
    for name in ("Heat", "Ronin"):
        nas.film(name)
    nas.link("DL/radarr/Heat.1995.1080p.BluRay.x264-GRP/heat.mkv", "DL/radarr/Ronin.1995.1080p.BluRay.x264-GRP/x.mkv")
    records = scanner.scan(nas.config, Listing(), lambda count: None).files
    one, other = build(nas.config, records), build(nas.config, records[::-1])
    assert {id_: title.sizes for id_, title in one.titles.items()} == {id_: t.sizes for id_, t in other.titles.items()}
