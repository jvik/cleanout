"""A film or series in several folders of the libraries, as the same files: one row, and the extra folders can go."""

import os
import shutil
from typing import Any

import pytest

from cleanout.state import Problem

from .conftest import GB, MB, Nas, codes, said

FILM, EPISODE = 1, 4
EXTRA = "movies/Heat (1995)"
KEPT = "movies/Heat (1995) {tmdb-949}"
ENTRY = "DL/radarr/Heat.1995.1080p-GRP"


@pytest.fixture
def heat(nas: Nas) -> str:
    """Radarr has given the film a new folder, and Plex still has the old one, with everything that was watched."""
    nas.file(f"{ENTRY}/heat.mkv", 10 * GB)
    nas.link(f"{ENTRY}/heat.mkv", f"{KEPT}/Heat.mkv")
    nas.file(f"{KEPT}/poster.jpg", 2000)
    nas.link(f"{ENTRY}/heat.mkv", f"{EXTRA}/Heat 1080p.mkv")
    nas.file(f"{EXTRA}/poster.jpg", 2000)
    nas.torrent(ENTRY)
    nas.radarr.add("Heat", nas.share / KEPT, 1995, tmdbId=949)
    nas.plex.section("1", "movie", "/plex/movies")
    key = nas.plex.add("1", FILM, f"/plex/{EXTRA}/Heat 1080p.mkv")
    nas.plex.viewed(key, 2, 1_750_000_000)
    return KEPT


def below(nas: Nas, folder: str) -> set[str]:
    return {str(path) for path in (nas.share / folder).rglob("*") if path.is_file()}


def folders(nas: Nas, path: str) -> list[str]:
    return [os.path.relpath(folder["path"], nas.share) for folder in nas.title(path)["folders"]]


# ---- One row ----


def test_it_is_one_title_that_is_counted_once(nas: Nas, heat: str) -> None:
    nas.scan()
    assert list(nas.titles()) == [heat]
    film = nas.title(heat)
    assert film["sizes"] == {"library_only": 4000, "linked": 10 * GB, "downloads_only": 0, "duplicate": 0}
    assert (film["location"], film["file_count"], len(film["torrents"])) == ("linked", 3, 1)
    assert film["folders"] == [
        {
            "path": str(nas.share / KEPT),
            "library": {"id": "movies", "name": "Movies"},
            "app": "radarr",
            "in_plex": False,
        },
        {"path": str(nas.share / EXTRA), "library": {"id": "movies", "name": "Movies"}, "app": None, "in_plex": True},
    ]
    assert film["cleanup_problem"] is None
    # What Radarr has of the one and Plex of the other
    assert film["arr"]["app"] == "radarr"
    assert (film["watch"]["state"], film["watch"]["last_viewed_by"]) == ("watched", "mathilde")


def test_the_details_have_both_folders(nas: Nas, heat: str) -> None:
    nas.scan()
    detail = nas.detail(heat)
    assert {f["path"] for f in detail["files"]} == below(nas, KEPT) | below(nas, EXTRA) | below(nas, ENTRY)
    names = [file for file in detail["files"] if file["main"]]
    assert {(file["file_id"], file["links"], file["state"]) for file in names} == {(names[0]["file_id"], 3, "linked")}
    # It isn't shared with itself
    assert [download["shared_with"] for download in detail["downloads"]] == [[]]


def test_in_two_libraries_that_plex_both_has(nas: Nas) -> None:
    """Each library has an item of its own in Plex. It is watched if it has been in any of them."""
    title, _ = nas.film()
    nas.link(f"{title}/Heat (1995) Bluray-1080p.mkv", "kids/Heat (1995)/heat.mkv")
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.section("2", "movie", "/plex/kids")
    first = nas.plex.add("1", FILM, f"/plex/{title}/Heat (1995) Bluray-1080p.mkv", addedAt=1_700_000_000)
    second = nas.plex.add("2", FILM, "/plex/kids/Heat (1995)/heat.mkv", addedAt=1_710_000_000)
    nas.plex.viewed(first, 1, 1_740_000_000)
    nas.plex.viewed(second, 2, 1_750_000_000)
    nas.scan()
    [film] = nas.titles().values()
    assert film["watch"] | {"last_viewed_at": None} == {
        "state": "watched",
        "last_viewed_at": None,
        "last_viewed_by": "mathilde",
        "plays": 2,
        "episodes_watched": None,
        "episodes_total": None,
    }
    assert film["watch"]["last_viewed_at"].startswith("2025-06-15")
    assert film["added_at"].startswith("2024-03-09")


def test_a_loose_file_and_a_folder(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.link("movies/Heat (1995)/heat.mkv", "movies/Heat.1995.1080p.mkv")
    nas.scan()
    [film] = nas.titles().values()
    assert film["size"] == GB
    plan = nas.delete(os.path.relpath(film["path"], nas.share), duplicates=True)
    assert len(plan["files"]) == 1
    assert nas.exists("movies/Heat (1995)/heat.mkv") != nas.exists("movies/Heat.1995.1080p.mkv")


def test_a_series_in_two_folders(nas: Nas) -> None:
    for number in (1, 2):
        nas.file(f"shows/Some Show (2010)/Season 01/Some Show - S01E0{number}.mkv", GB + number)
    nas.link("shows/Some Show (2010)/Season 01/Some Show - S01E01.mkv", "shows/Some Show/S01/some.show.s01e01.mkv")
    nas.scan()
    assert list(nas.titles()) == ["shows/Some Show (2010)"]  # It has all of it
    show = nas.detail("shows/Some Show (2010)")
    assert (show["size"], show["season_count"], len(show["episodes"])) == (2 * GB + 3, 1, 2)
    assert show["seasons"][0]["episode_count"] == 2


def test_a_folder_with_a_trilogy_isnt_each_of_its_films(nas: Nas) -> None:
    for name in ("One", "Two", "Three"):
        nas.file(f"movies/The Trilogy/{name}.mkv", GB)
        nas.link(f"movies/The Trilogy/{name}.mkv", f"movies/{name} (2001)/{name}.mkv")
    nas.scan()
    assert len(nas.titles()) == 4
    assert all(title["folders"] == [] for title in nas.titles().values())


def test_samples_and_subtitles_dont_make_two_films_the_same(nas: Nas) -> None:
    nas.film()
    nas.film("Ronin", 1998)
    nas.link("movies/Heat (1995)/poster.jpg", "movies/Ronin (1998)/other.jpg")
    nas.scan()
    assert len(nas.titles()) == 2


def test_what_somebody_asked_for_is_said_once(nas: Nas, heat: str) -> None:
    nas.seerr.ask("Anna", "movie", tmdb=949)
    nas.scan()
    assert [request["by"] for request in nas.title(heat)["requests"]] == ["Anna"]
    assert codes(nas.plan(heat, places=["library", "arr"])).count("requested") == 1


# ---- Which one stays ----


def test_the_folder_that_radarr_uses_stays_also_when_plex_has_the_other(nas: Nas, heat: str) -> None:
    nas.scan()
    assert folders(nas, heat) == [KEPT, EXTRA]


def test_without_radarr_the_one_in_plex_stays(nas: Nas, heat: str) -> None:
    nas.radarr.titles.clear()
    nas.scan()
    assert folders(nas, EXTRA) == [EXTRA, KEPT]


def test_the_one_with_everything_stays(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.link("movies/Heat (1995)/heat.mkv", "kids/Heat (1995)/heat.mkv")
    nas.scan()
    assert folders(nas, "kids/Heat (1995)") == ["kids/Heat (1995)", "movies/Heat (1995)"]
    nas.file("movies/Heat (1995)/heat 2160p.mkv", 3 * GB)
    nas.scan()
    assert folders(nas, "movies/Heat (1995)") == ["movies/Heat (1995)", "kids/Heat (1995)"]


def test_the_one_that_is_seeded_stays(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.link("movies/Heat (1995)/heat.mkv", "kids/Heat (1995)/heat.mkv")
    nas.torrent("movies/Heat (1995)")
    nas.scan()
    assert folders(nas, "movies/Heat (1995)") == ["movies/Heat (1995)", "kids/Heat (1995)"]


# ---- Deleting all of it ----


def test_a_delete_takes_both_folders(nas: Nas, heat: str) -> None:
    nas.scan()
    plan = nas.delete(heat, places=["library", "downloads", "torrents", "arr"])
    assert {file["path"] for file in plan["files"]} >= {
        str(nas.share / EXTRA / "Heat 1080p.mkv"),
        str(nas.share / KEPT / "Heat.mkv"),
    }
    assert plan["title_count"] == 1
    assert plan["freed_bytes"] == 10 * GB + 4000
    assert (len(plan["torrents"]), len(plan["arr"]), plan["shared"], plan["messages"]) == (1, 1, [], [])
    assert not nas.exists(EXTRA)
    assert not nas.exists(KEPT)
    assert not nas.exists(ENTRY)


def test_the_library_alone_says_once_that_the_download_stays(nas: Nas, heat: str) -> None:
    nas.scan()
    plan = nas.plan(heat)
    assert codes(plan) == ["linked_download_stays", "still_monitored"]
    assert "frees only 4 kB of 10 GB" in said(plan, "linked_download_stays")


def test_a_season_goes_from_both_folders(nas: Nas) -> None:
    for season in (1, 2):
        file = f"Season 0{season}/Some Show - S0{season}E01.mkv"
        nas.file(f"shows/Some Show/{file}", GB)
        nas.link(f"shows/Some Show/{file}", f"shows/Some Show (2010)/{file}")
    nas.scan()
    [path] = nas.titles()
    plan = nas.delete((path, [1]))
    assert (len(plan["files"]), plan["freed_bytes"]) == (2, GB)
    assert nas.exists("shows/Some Show/Season 02/Some Show - S02E01.mkv")
    assert nas.exists("shows/Some Show (2010)/Season 02/Some Show - S02E01.mkv")


# ---- Only the extra folder ----


def test_only_the_extra_folder_goes(nas: Nas, heat: str) -> None:
    nas.scan()
    plan = nas.delete(heat, duplicates=True)
    assert {os.path.relpath(f["path"], nas.share): f["frees"] for f in plan["files"]} == {
        f"{EXTRA}/Heat 1080p.mkv": False,
        f"{EXTRA}/poster.jpg": True,
    }
    assert plan["folders"] == [str(nas.share / EXTRA)]
    assert (plan["torrents"], plan["arr"], plan["shared"]) == ([], [], [])
    assert [place for place, view in plan["places"].items() if view["selected"]] == ["library"]
    assert plan["freed_bytes"] == 2000
    assert nas.state.history_view()["jobs"][0]["titles"] == ["extra folder of Heat (1995)"]
    assert len(nas.transmission.torrents) == len(nas.radarr.titles) == 1
    # And then it is an ordinary title
    nas.scan()
    assert nas.title(heat)["folders"] == []


def test_what_it_says_first(nas: Nas, heat: str) -> None:
    nas.file(f"{EXTRA}/commentary.srt", 5000)
    nas.scan()
    plan = nas.plan(heat, duplicates=True)
    assert codes(plan) == ["only_in_duplicate", "plex_uses_duplicate", "duplicate_kept"]
    # The poster is in both
    assert "1 file (5 kB) in the extra folder is not in the one that stays: “commentary.srt”." in said(
        plan, "only_in_duplicate"
    )
    assert str(nas.share / KEPT) in said(plan, "duplicate_kept")
    assert {message["title_id"] for message in plan["messages"]} == {nas.title(heat)["id"]}


def test_plex_looks_in_the_folder_that_stays_first(nas: Nas, heat: str) -> None:
    nas.scan()
    nas.delete(heat, duplicates=True)
    assert nas.plex.rescans == [("1", f"/plex/{KEPT}"), ("1", f"/plex/{EXTRA}")]


def test_many_at_a_time(nas: Nas) -> None:
    names = [f"Film {letter}" for letter in "ABCDEF"]
    for name in names:
        nas.file(f"movies/{name} (2001)/{name}.mkv", GB)
        nas.link(f"movies/{name} (2001)/{name}.mkv", f"kids/{name} (2001)/{name}.mkv")
        nas.link(f"movies/{name} (2001)/{name}.mkv", f"kids/{name} (2001) again/{name}.mkv")
    nas.scan()
    assert len(nas.titles()) == 6
    plan = nas.delete(*nas.titles(), duplicates=True)
    assert (plan["title_count"], len(plan["files"]), plan["freed_bytes"]) == (6, 12, 0)
    assert codes(plan) == ["duplicate_kept"]
    assert "extra folder of" not in said(plan, "duplicate_kept")


# ---- When it can't ----


def problem(nas: Nas, path: str) -> str:
    """Why the page shows no button. A plan must say the same."""
    title = nas.title(path)
    assert title["cleanup_problem"]
    assert nas.plan(path, duplicates=True)["blockers"] == [title["cleanup_problem"]]
    return str(title["cleanup_problem"]).replace("\u00a0", " ")


def test_radarr_has_both(nas: Nas, heat: str) -> None:
    nas.radarr.add("Heat", nas.share / EXTRA, 1995)
    nas.scan()
    assert "Radarr uses" in problem(nas, next(iter(nas.titles())))


def test_a_torrent_seeds_the_extra_folder(nas: Nas, heat: str) -> None:
    nas.torrent(EXTRA)
    nas.scan()
    assert "seeds straight from" in problem(nas, heat)


def test_another_version_in_the_extra_folder(nas: Nas, heat: str) -> None:
    nas.file(f"{EXTRA}/Heat 2160p.mkv", 40 * GB)
    nas.scan()
    assert "“Heat 2160p.mkv” is only in" in problem(nas, heat)
    # Taking both is still possible
    assert nas.plan(heat)["blockers"] == []


def test_something_else_that_is_large(nas: Nas, heat: str) -> None:
    nas.file(f"{EXTRA}/Heat.iso", 4 * GB)
    nas.scan()
    assert "“Heat.iso” is only in" in problem(nas, heat)


def test_a_symlink_from_another_title(nas: Nas, heat: str) -> None:
    nas.symlink(f"{EXTRA}/Heat 1080p.mkv", "courses/Acting/Lesson.mkv")
    nas.scan()
    [blocker] = nas.plan(heat, duplicates=True)["blockers"]
    assert "is a symlink to something that would be deleted" in blocker


@pytest.mark.parametrize("app", ["radarr", "sonarr"])
def test_radarr_must_have_answered(nas: Nas, heat: str, app: str) -> None:
    """Otherwise its folder could be the one that goes."""
    getattr(nas, app).down = True
    nas.scan()
    [film] = nas.titles()
    blockers = nas.plan(film, duplicates=True)["blockers"]
    assert [("nobody knows which" in blocker) for blocker in blockers] == ([True] if app == "radarr" else [])
    assert nas.plan(film)["blockers"] == []


def test_radarr_that_isnt_set_up(nas: Nas, heat: str) -> None:
    nas.without("radarr", "sonarr")
    nas.scan()
    nas.delete(EXTRA, duplicates=True)  # Plex has this one, so now it stays
    assert nas.exists(f"{EXTRA}/Heat 1080p.mkv")
    assert not nas.exists(KEPT)


@pytest.mark.parametrize(
    ("places", "shared", "seasons"),
    [
        (["library", "downloads"], False, None),
        (["downloads"], False, None),
        ([], False, None),
        (["library", "arr"], False, None),
        (["library"], True, None),
        (["library"], False, [1]),
    ],
)
def test_it_is_only_about_whole_folders_in_the_library(
    nas: Nas, places: list[str], shared: bool, seasons: list[int] | None
) -> None:
    for folder in ("Some Show", "Some Show (2010)"):
        target = f"shows/{folder}/Season 01/Some Show - S01E01.mkv"
        if nas.exists("shows/Some Show"):
            nas.link("shows/Some Show/Season 01/Some Show - S01E01.mkv", target)
        else:
            nas.file(target, GB)
    nas.scan()
    [path] = nas.titles()
    with pytest.raises(Problem) as error:
        nas.plan((path, seasons) if seasons else path, places=places, shared=shared, duplicates=True)
    assert error.value.status == 400


def test_a_title_in_one_folder(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title, duplicates=True)
    assert plan["files"] == []
    assert "isn't in the library twice" in plan["blockers"][0]


# ---- When something changes on the way ----


def leave(nas: Nas, path: str) -> None:
    os.unlink(nas.share / path)


def another(nas: Nas, path: str) -> None:
    """The same name and size, but another file."""
    new = nas.file("new", (nas.share / path).stat().st_size)
    new.rename(nas.share / path)


@pytest.mark.parametrize("change", [leave, another])
def test_the_file_that_was_to_stay_is_gone(nas: Nas, heat: str, change: Any) -> None:
    """The download still has the file, but that isn't the folder that the person was told would stay."""
    nas.scan()
    plan = nas.plan(heat, duplicates=True)
    change(nas, f"{KEPT}/Heat.mkv")
    before = nas.tree()
    job = nas.carry_out(plan)
    assert job["state"] == "refused"
    assert nas.tree() == before


@pytest.mark.parametrize("change", [leave, another])
def test_it_disappears_right_before_the_job(nas: Nas, heat: str, change: Any) -> None:
    nas.scan()
    plan = nas.plan(heat, duplicates=True)
    job = nas.carry_out(plan, lambda: change(nas, f"{KEPT}/Heat.mkv"))
    assert job["state"] in ("partial", "failed")
    assert job["errors"]
    assert nas.exists(f"{EXTRA}/Heat 1080p.mkv")


def test_radarr_moves_to_the_other_folder(nas: Nas, heat: str) -> None:
    nas.scan()
    plan = nas.plan(heat, duplicates=True)
    nas.radarr.titles[1]["path"] = str(nas.share / EXTRA)
    nas.state.refresh_services()
    assert nas.carry_out(plan)["state"] == "refused"
    assert nas.exists(EXTRA)


def test_the_page_is_old(nas: Nas, heat: str) -> None:
    """The extra folder was removed by hand after the last scan."""
    nas.scan()
    shutil.rmtree(nas.share / EXTRA)
    plan = nas.plan(heat, duplicates=True)
    assert plan["files"] == []
    assert "isn't in the library twice any more" in plan["blockers"][0]


def test_an_extra_folder_that_is_new_since_the_scan(nas: Nas) -> None:
    """It isn't known until the next scan, and until then it is only known that something else has the file."""
    title, _ = nas.film(size=20 * MB)
    nas.scan()
    nas.link(f"{title}/Heat (1995) Bluray-1080p.mkv", "movies/Heat (1995) {tmdb-949}/Heat.mkv")
    plan = nas.plan(title, places=["library", "downloads"])
    assert codes(plan) == ["linked_outside"]
    assert plan["freed_bytes"] == 2500
