"""What a plan says, before anything is done. test_executor.py checks that the same happens on the disk."""

import json
import os
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from cleanout import planner, scanner

from .conftest import GB, MB, Nas, codes, said

ALL = ("library", "downloads", "torrents", "arr")


def paths(nas: Nas, plan: dict[str, Any], place: str | None = None) -> set[str]:
    return {os.path.relpath(f["path"], nas.share) for f in plan["files"] if place in (None, f["place"])}


def files_in(nas: Nas, *folders: str) -> set[str]:
    found = set()
    for folder in folders:
        full = nas.share / folder
        found |= {str(p.relative_to(nas.share)) for p in full.rglob("*") if p.is_symlink() or p.is_file()}
        if full.is_file():
            found.add(folder)
    return found


def series(nas: Nas) -> None:
    """Season 1 is a pack, season 2 is singles, and season 3 is both. E02 in season 3 is in the pack and in a single.

    There is also one torrent with an episode from season 1 and one from season 2."""
    show = "shows/Some Show"
    for season, entry, numbers in (
        (1, "DL/sonarr/Some.Show.S01", (1, 2)),
        (2, "DL/sonarr/Some.Show.S02E01", (1,)),
        (2, "DL/sonarr/Some.Show.S02E02", (2,)),
        (3, "DL/sonarr/Some.Show.S03", (1, 2)),
    ):
        for number in numbers:
            file = f"{entry}/some.show.s0{season}e0{number}.mkv"
            nas.file(file, GB)
            nas.link(file, f"{show}/Season 0{season}/Some Show - S0{season}E0{number}.mkv")
    nas.link("DL/sonarr/Some.Show.S03/some.show.s03e02.mkv", "DL/some.show.s03e02.mkv")
    nas.file("DL/some.show.s03e03.mkv", GB)
    nas.link("DL/some.show.s03e03.mkv", f"{show}/Season 03/Some Show - S03E03.mkv")
    nas.file(f"{show}/poster.jpg", 1000)
    nas.file(f"{show}/Season 01/folder.jpg", 1000)
    for entry in ("sonarr/Some.Show.S01", "sonarr/Some.Show.S02E01", "sonarr/Some.Show.S02E02", "sonarr/Some.Show.S03"):
        nas.torrent(f"DL/{entry}")
    nas.torrent("DL/some.show.s03e02.mkv")
    nas.torrent("DL/some.show.s03e03.mkv")


# ---- What is freed ----


def test_the_library_alone_frees_nothing_of_a_linked_film(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library"])
    assert paths(nas, plan) == files_in(nas, title)
    assert plan["freed_bytes"] == 2000  # The poster
    assert {os.path.basename(f["path"]): f["frees"] for f in plan["files"]} == {
        "Heat (1995) Bluray-1080p.mkv": False,
        "poster.jpg": True,
    }
    assert plan["torrents"] == []
    assert {place: v["frees_alone"] for place, v in plan["places"].items()} == {
        "library": 2000,
        "downloads": 500,
        "torrents": 0,
        "arr": 0,
    }
    message = said(plan, "linked_download_stays")
    assert "Choose the downloads too to free 10 GB more" in message
    assert "frees only 2 kB of 10 GB" in message


def test_everywhere_frees_all_of_it_once(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    hash_ = nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert paths(nas, plan) == files_in(nas, title, entry)
    assert plan["freed_bytes"] == 10 * GB + 2500
    assert [torrent["hash"] for torrent in plan["torrents"]] == [hash_]
    torrents = plan["places"]["torrents"]
    assert (torrents["selected"], torrents["forced"]) == (True, True)
    assert torrents["reason"]
    assert plan["messages"] == []
    assert plan["blockers"] == []


def test_downloads_alone(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    nas.scan()
    plan = nas.plan(title, places=["downloads"])
    assert paths(nas, plan) == files_in(nas, entry)
    assert plan["freed_bytes"] == 500
    assert "Choose the library too to free 10 GB more" in said(plan, "linked_library_stays")


def test_torrents_alone_leave_the_files(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["torrents"])
    assert (plan["files"], plan["freed_bytes"], len(plan["torrents"])) == ([], 0, 1)
    assert plan["blockers"] == []


def test_a_name_outside_our_folders(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    nas.link(f"{entry}/heat.mkv", "backup/heat.mkv")
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert plan["freed_bytes"] == 2500
    assert codes(plan) == ["linked_outside"]
    assert "10 GB stays on the disk" in said(plan, "linked_outside")


def test_a_name_that_appeared_after_the_scan(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    nas.scan()
    nas.link(f"{entry}/heat.mkv", "backup/heat.mkv")
    plan = nas.plan(title, places=["library", "downloads"])
    assert plan["freed_bytes"] == 2500
    assert codes(plan) == ["linked_outside"]


def test_the_server_says_too_few_links(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """Some SMB servers say 1 for everything."""
    title, _ = nas.film(size=10 * GB)
    real = scanner.make_record
    monkeypatch.setattr(scanner, "make_record", lambda *args: (r := real(*args)) and r._replace(nlink=1))
    nas.scan()
    assert {file["links"] for file in nas.detail(title)["files"] if file["main"]} == {2}
    assert nas.plan(title, places=["library"])["freed_bytes"] == 2000
    assert nas.plan(title, places=["library", "downloads"])["freed_bytes"] == 10 * GB + 2500


def test_the_same_file_in_another_title(nas: Nas) -> None:
    title, entry = nas.film(size=10 * GB)
    collection = "kids/Everything by Michael"
    nas.link(f"{entry}/heat.mkv", f"{collection}/heat.mkv")
    nas.file(f"{collection}/ali.mkv", GB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    # The download is the other title's too, so it is kept
    assert paths(nas, plan) == files_in(nas, title)
    plan = nas.plan(title, places=["library", "downloads"], shared=True)
    assert plan["freed_bytes"] == 2500
    assert "“Everything by Michael” in Kids" in said(plan, "linked_other_title")
    both = nas.plan(title, collection, places=["library", "downloads"])
    assert both["freed_bytes"] == 11 * GB + 2500


def test_a_copy_is_freed_by_itself(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/Heat (1995).mkv", 5 * GB)
    nas.file("DL/radarr/Heat.1995.1080p-GRP/heat.mkv", 5 * GB)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["downloads"])
    assert (plan["freed_bytes"], plan["messages"]) == (5 * GB, [])
    assert plan["places"]["library"]["frees_alone"] == plan["places"]["downloads"]["frees_alone"] == 5 * GB


# ---- Seasons ----


@pytest.mark.parametrize(
    ("season", "downloads"),
    [
        (1, {"DL/sonarr/Some.Show.S01"}),
        (2, {"DL/sonarr/Some.Show.S02E01", "DL/sonarr/Some.Show.S02E02"}),
        (3, {"DL/sonarr/Some.Show.S03", "DL/some.show.s03e02.mkv", "DL/some.show.s03e03.mkv"}),
    ],
)
def test_a_season_takes_exactly_its_packs_and_singles(nas: Nas, season: int, downloads: set[str]) -> None:
    series(nas)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [season]), places=["library", "downloads"])
    assert paths(nas, plan, "library") == files_in(nas, f"shows/Some Show/Season 0{season}")
    assert paths(nas, plan, "downloads") == files_in(nas, *downloads)
    assert len(plan["torrents"]) == len(downloads)
    assert plan["shared"] == []
    extra = 1000 if season == 1 else 0
    assert plan["freed_bytes"] == {1: 2, 2: 2, 3: 3}[season] * GB + extra


def test_two_of_three_seasons(nas: Nas) -> None:
    series(nas)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), ("shows/Some Show", [3]), places=["library", "downloads"])
    assert plan["title_count"] == 1
    assert paths(nas, plan, "library") == files_in(nas, "shows/Some Show/Season 01", "shows/Some Show/Season 03")
    assert plan["freed_bytes"] == 5 * GB + 1000


def test_a_torrent_with_more_seasons_is_shared(nas: Nas) -> None:
    for season in (1, 2):
        file = f"DL/sonarr/Some.Show.S01-S02/s0{season}e01.mkv"
        nas.file(file, GB)
        nas.link(file, f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv")
    pack = nas.torrent("DL/sonarr/Some.Show.S01-S02")
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["library", "downloads"])
    assert paths(nas, plan) == {"shows/Some Show/Season 01/Some Show - S01E01.mkv"}
    assert (plan["freed_bytes"], plan["torrents"]) == (0, [])
    [shared] = plan["shared"]
    assert (shared["included"], shared["titles"]) == (False, ["Some Show, season 2"])
    assert [torrent["hash"] for torrent in shared["torrents"]] == [pack]
    assert set(codes(plan)) == {"shared_kept", "linked_shared_stays"}
    whole = nas.plan("shows/Some Show", places=["library", "downloads"])
    assert (whole["shared"], whole["freed_bytes"]) == ([], 2 * GB)


def test_a_single_that_is_also_in_a_pack_of_another_season(nas: Nas) -> None:
    """A release that counts otherwise: the file decides, not the name of the folder."""
    series(nas)
    nas.link("DL/sonarr/Some.Show.S01/some.show.s01e01.mkv", "DL/sonarr/Some.Show.S02E01/bonus.mkv")
    nas.scan()
    plan = nas.plan(("shows/Some Show", [2]), places=["downloads"])
    assert paths(nas, plan) == files_in(nas, "DL/sonarr/Some.Show.S02E02")
    [shared] = plan["shared"]
    assert shared["titles"] == ["Some Show, season 1"]


def test_seasons_of_a_series_that_is_only_in_the_downloads(nas: Nas) -> None:
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S02/Some.Show.S02E01.mkv", GB)
    nas.file("DL/Some.Show.S02E02.mkv", GB)
    nas.scan()
    [path] = nas.titles()
    plan = nas.plan((path, [2]), places=["downloads"])
    assert paths(nas, plan) == {"DL/Some.Show.S02E02.mkv", "DL/sonarr/Some.Show.S02/Some.Show.S02E01.mkv"}
    assert plan["freed_bytes"] == 2 * GB
    assert plan["places"]["library"]["available"] is False
    whole = nas.plan(path, places=["downloads"])
    assert whole["freed_bytes"] == 3 * GB


def test_files_without_a_season_only_go_with_the_whole_series(nas: Nas) -> None:
    series(nas)
    nas.scan()
    every = nas.plan(("shows/Some Show", [1, 2, 3]), places=["library"])
    assert "shows/Some Show/poster.jpg" not in paths(nas, every)
    assert "shows/Some Show/poster.jpg" in paths(nas, nas.plan("shows/Some Show", places=["library"]))


# ---- Shared downloads ----


def trilogy(nas: Nas) -> str:
    for number in (1, 2, 3):
        nas.file(f"DL/radarr/Trilogy/part{number}.mkv", number * GB)
    nas.link("DL/radarr/Trilogy/part1.mkv", "movies/Alpha (2001)/a.mkv")
    nas.link("DL/radarr/Trilogy/part2.mkv", "movies/Beta (2002)/b.mkv")
    return nas.torrent("DL/radarr/Trilogy")


def test_a_shared_download_is_kept(nas: Nas) -> None:
    trilogy(nas)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", places=["library", "downloads", "torrents"])
    assert paths(nas, plan) == {"movies/Alpha (2001)/a.mkv"}
    assert (plan["freed_bytes"], plan["torrents"]) == (0, [])
    assert plan["places"]["downloads"]["available"] is False
    assert "“Trilogy” and its torrent (6 GB) is kept, because it also has" in said(plan, "shared_kept")


def test_a_shared_download_can_be_included(nas: Nas) -> None:
    hash_ = trilogy(nas)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", places=["library", "downloads"], shared=True)
    assert paths(nas, plan) == files_in(nas, "movies/Alpha (2001)", "DL/radarr/Trilogy")
    assert plan["freed_bytes"] == 4 * GB  # Beta stays in the library
    assert [torrent["hash"] for torrent in plan["torrents"]] == [hash_]
    assert [message["level"] for message in plan["messages"] if message["code"] == "shared_included"] == ["danger"]


def test_a_shared_download_of_two_selected_titles_isnt_shared(nas: Nas) -> None:
    trilogy(nas)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", "movies/Beta (2002)", places=["library", "downloads"])
    assert (plan["shared"], plan["freed_bytes"]) == ([], 6 * GB)
    assert "part3.mkv" in said(plan, "only_in_download")


def test_one_torrent_in_two_downloads_ties_them_together(nas: Nas) -> None:
    """Without a folder of its own, each file of a torrent is a download. Removing the torrent affects them all."""
    nas.file("DL/a.mkv", GB)
    nas.file("DL/b.mkv", GB)
    nas.link("DL/a.mkv", "movies/Alpha (2001)/a.mkv")
    nas.link("DL/b.mkv", "movies/Beta (2002)/b.mkv")
    nas.transmission.add(nas.dl, ["a.mkv", "b.mkv"], 2 * GB)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", places=["library", "downloads"])
    assert paths(nas, plan) == {"movies/Alpha (2001)/a.mkv"}
    assert plan["torrents"] == []
    assert plan["shared"][0]["titles"] == ["Beta (2002)"]


def test_cross_seeds_go_together(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.link(f"{entry}/heat.mkv", "DL/cross/Heat.Other/heat.mkv")
    hashes = {nas.torrent(entry), nas.torrent("DL/cross/Heat.Other"), nas.torrent(entry)}
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert {torrent["hash"] for torrent in plan["torrents"]} == hashes
    assert plan["freed_bytes"] == 5 * GB + 2500


# ---- Symlinks ----


def test_a_symlink_goes_with_its_download(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995/heat.mkv", 5 * GB)
    nas.symlink("DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/Heat.mkv")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["downloads"])
    library = plan["places"]["library"]
    assert (library["selected"], library["forced"]) == (True, True)
    assert paths(nas, plan) == {"DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/Heat.mkv"}
    assert plan["freed_bytes"] == 5 * GB
    assert "symlink_forced" in codes(plan)


def test_a_symlink_from_another_title_is_a_blocker(nas: Nas) -> None:
    title, _ = nas.film(size=5 * GB)
    nas.symlink(f"{title}/Heat (1995) Bluray-1080p.mkv", "kids/Heat (1995)/heat.mkv")
    nas.scan()
    plan = nas.plan(title, places=["library"])
    assert any("is a symlink to something that would be deleted" in blocker for blocker in plan["blockers"])
    assert nas.plan(title, "kids/Heat (1995)", places=["library"])["blockers"] == []


def test_only_the_seasons_with_symlinks_are_forced(nas: Nas) -> None:
    for season in (1, 2):
        nas.file(f"DL/sonarr/Some.Show.S0{season}/Some.Show.S0{season}E01.mkv", GB)
        link = f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv"
        nas.symlink(f"DL/sonarr/Some.Show.S0{season}/Some.Show.S0{season}E01.mkv", link)
    nas.file("shows/Some Show/Season 03/Some Show - S03E01.mkv", GB)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["downloads"])
    assert paths(nas, plan, "library") == {"shows/Some Show/Season 01/Some Show - S01E01.mkv"}


@pytest.mark.parametrize("season", [1, None])
def test_choosing_the_downloads_takes_nothing_but_symlinks_from_the_library(nas: Nas, season: int | None) -> None:
    """Real files next to a symlink that would dangle aren't what was chosen."""
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01/theme.mp3", MB)
    nas.symlink("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", "shows/Some Show/Season 01/Some Show - S01E01.mkv")
    for number in (2, 3):
        nas.file(f"shows/Some Show/Season 01/Some Show - S01E0{number}.mkv", GB)
    nas.file("shows/Some Show/Season 02/Some Show - S02E01.mkv", GB)
    nas.symlink("DL/sonarr/Some.Show.S01/theme.mp3", "shows/Some Show/Season 01/theme.mp3")
    nas.scan()
    plan = nas.plan(("shows/Some Show", [season]) if season else "shows/Some Show", places=["downloads"])
    assert paths(nas, plan, "library") == {
        "shows/Some Show/Season 01/Some Show - S01E01.mkv",
        "shows/Some Show/Season 01/theme.mp3",
    }
    library = plan["places"]["library"]
    assert (library["forced"], library["count"], library["bytes"]) == (True, 2, 0)
    message = said(plan, "symlink_forced")
    assert "Some Show" in message
    assert "loses 2 files in the library" in message


@pytest.mark.parametrize("link", ["courses/Show/Season 01", "courses/Show"])
def test_a_symlink_to_a_folder_that_loses_something_blocks(nas: Nas, link: str) -> None:
    """The folder itself can stay, as when one of the seasons goes. The other title would still lose it."""
    for season in (1, 2):
        nas.file(f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv", GB)
    nas.symlink("shows/Some Show/Season 01" if link.endswith("01") else "shows/Some Show", link)
    nas.scan()
    assert any(link in blocker for blocker in nas.plan(("shows/Some Show", [1]))["blockers"])
    blockers = nas.plan(("shows/Some Show", [2]))["blockers"]
    assert bool(blockers) == (link == "courses/Show")


def test_every_step_of_a_chain_of_symlinks_counts(nas: Nas) -> None:
    """movies -> DL -> kids. Without the one in the middle, the first leads nowhere."""
    nas.file("kids/Heat (1995)/heat.mkv", GB)
    nas.symlink("kids/Heat (1995)/heat.mkv", "DL/radarr/Heat.1995.1080p/heat.mkv")
    nas.symlink("DL/radarr/Heat.1995.1080p/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.scan()
    plan = nas.plan("kids/Heat (1995)", places=["downloads"], shared=True)
    assert any("movies/Heat (1995)/heat.mkv" in blocker for blocker in plan["blockers"])


def test_a_torrent_that_seeds_through_a_symlink_in_the_library(nas: Nas) -> None:
    """DL -> movies -> kids. Only the title in the middle is chosen, and its file is a symlink itself."""
    nas.file("kids/Heat (1995)/heat.mkv", GB)
    nas.symlink("kids/Heat (1995)/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.symlink("movies/Heat (1995)/heat.mkv", "DL/radarr/Heat.1995.1080p/heat.mkv")
    hash_ = nas.transmission.add(nas.dl / "radarr", ["Heat.1995.1080p/heat.mkv"], GB)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    assert plan["blockers"] or [torrent["hash"] for torrent in plan["torrents"]] == [hash_]


def test_a_symlink_that_a_torrent_keeps_can_block(nas: Nas) -> None:
    """A torrent seeds two films straight from the library. One of them is a symlink to the download that goes."""
    nas.file("DL/radarr/Heat.1995.1080p/heat.mkv", GB)
    nas.symlink("DL/radarr/Heat.1995.1080p/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.file("movies/Ronin (1998)/ronin.mkv", GB)
    nas.transmission.add(nas.share / "movies", ["Heat (1995)/heat.mkv", "Ronin (1998)/ronin.mkv"], 2 * GB, name="both")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"])
    assert any("has to stay" in blocker for blocker in plan["blockers"])


def test_a_torrent_in_the_library_through_a_symlink_to_a_season(nas: Nas) -> None:
    """The torrent has a path below a symlink, where there is no file of its own."""
    nas.file("DL/sonarr/Some.Show.S01.1080p/Some.Show.S01E01.mkv", GB)
    nas.symlink("DL/sonarr/Some.Show.S01.1080p", "shows/Some Show/Season 01")
    nas.file("shows/Some Show/Season 02/Some Show - S02E01.mkv", GB)
    files = ["Some Show/Season 01/Some.Show.S01E01.mkv", "Some Show/Season 02/Some Show - S02E01.mkv"]
    nas.transmission.add(nas.share / "shows", files, 2 * GB)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["library", "downloads"])
    assert plan["blockers"]
    assert plan["torrents"] == []


@pytest.mark.parametrize("target", ["DL/radarr", "DL", "movies", "."])
def test_a_symlink_to_a_container_belongs_to_nobody(nas: Nas, target: str) -> None:
    title, entry = nas.film()
    nas.film("Ronin", 1998)
    nas.symlink(target, "DL/shortcut")
    nas.symlink(target, "kids/shortcut")
    nas.scan()
    assert len(nas.titles()) == 2
    plan = nas.plan(title, places=["library", "downloads"])
    assert plan["blockers"] == []
    assert paths(nas, plan) == files_in(nas, title, entry)


@pytest.mark.parametrize("torrents", [1, 2])
@pytest.mark.parametrize("inside", [False, True])
def test_a_symlink_to_a_download_whose_torrent_has_no_folder_of_its_own(nas: Nas, torrents: int, inside: bool) -> None:
    """The torrents are downloaded to it, as to a shared folder. But the symlink makes it a season, which would be
    empty without them."""
    pack = "DL/sonarr/Some.Show.S01"
    names = [f"Some.Show.S01E0{number}.mkv" for number in (1, 2)]
    for name in names:
        nas.file(f"{pack}/{name}", GB)
    for some in [names] if torrents == 1 else [[name] for name in names]:
        nas.transmission.add(nas.share / pack, some, GB)
    season = f"shows/Some Show/Season 01{'/Pack' if inside else ''}"
    nas.symlink(pack, season)
    nas.scan()
    plan = nas.plan("shows/Some Show", places=["downloads"])
    assert paths(nas, plan) == {season, *(f"{pack}/{name}" for name in names)}
    assert plan["places"]["library"]["forced"]
    assert "symlink_forced" in codes(plan)
    assert len(plan["torrents"]) == torrents


def test_a_symlink_from_another_title_to_such_a_download(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995.1080p/heat.mkv", GB)
    nas.link("DL/radarr/Heat.1995.1080p/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.transmission.add(nas.share / "DL/radarr/Heat.1995.1080p", ["heat.mkv"], GB)
    nas.symlink("DL/radarr/Heat.1995.1080p", "kids/Heat (1995)")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"])
    assert paths(nas, plan) == {"movies/Heat (1995)/heat.mkv"}
    assert plan["shared"][0]["titles"] == ["Heat (1995)"]
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"], shared=True)
    assert any("kids/Heat (1995)" in blocker for blocker in plan["blockers"])


# ---- The folders that go ----


def test_only_folders_that_really_go_are_shown(nas: Nas) -> None:
    """A folder with something else in it stays, so it isn't in the list."""
    title, entry = nas.film()
    (nas.share / title / "Empty/Deeper").mkdir(parents=True)
    nas.file(f"{title}/.@__thumb/a.jpg", 10)
    series(nas)
    (nas.share / "shows/Some Show/Season 02/Empty").mkdir()
    nas.file("shows/Some Show/Season 03/.@__thumb/a.jpg", 10)
    nas.scan()

    def folders(plan: dict[str, Any]) -> list[str]:
        return [os.path.relpath(path, nas.share) for path in plan["folders"]]

    plan = nas.plan(title, places=["library", "downloads"])
    assert folders(plan) == [f"{title}/Empty/Deeper", entry, f"{title}/.@__thumb", f"{title}/Empty", title]
    assert folders(nas.plan(title, places=["torrents"])) == []
    # Seasons: the rest of the series stays, and so do an empty folder and an ignored one that nobody has chosen
    assert folders(nas.plan(("shows/Some Show", [1]))) == ["shows/Some Show/Season 01"]
    assert folders(nas.plan(("shows/Some Show", [2]))) == []
    assert folders(nas.plan(("shows/Some Show", [3]))) == []
    assert folders(nas.plan("shows/Some Show"))[-1] == "shows/Some Show"


# ---- What counts as something that a title would miss ----


@pytest.mark.parametrize(
    ("name", "size"),
    [("Some.Show.S02.iso", 40 * GB), ("Season 2/some.show.s02e01.rar", 40 * GB), ("Season 2/some.show.s02e01.srt", 99)],
)
def test_another_season_that_isnt_a_video_is_protected(nas: Nas, name: str, size: int) -> None:
    nas.file("DL/sonarr/Some.Show.S01-S02/Some.Show.S01E01.mkv", GB)
    nas.file(f"DL/sonarr/Some.Show.S01-S02/{name}", size)
    nas.scan()
    plan = nas.plan((next(iter(nas.titles())), [1]), places=["downloads"])
    assert plan["files"] == []
    assert len(plan["shared"]) == 1


@pytest.mark.parametrize("name", ["Some.Show.Making.Of.mkv", "Other/Another.Film.1999.mkv", "Extras/extra.mkv"])
def test_a_large_video_without_a_season_is_protected(nas: Nas, name: str) -> None:
    nas.file("DL/sonarr/Some.Show/Some.Show.S01E01.mkv", GB)
    nas.file(f"DL/sonarr/Some.Show/{name}", 8 * GB)
    nas.link("DL/sonarr/Some.Show/Some.Show.S01E01.mkv", "shows/Some Show/Season 01/Some Show - S01E01.mkv")
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["downloads"])
    assert (plan["files"], len(plan["shared"])) == ([], 1)


def test_something_big_that_is_only_in_the_download_is_told(nas: Nas) -> None:
    title, entry = nas.film()
    nas.file(f"{entry}/Another.Film.1999.iso", 40 * GB)
    nas.scan()
    assert "Another.Film.1999.iso" in said(nas.plan(title, places=["library", "downloads"]), "only_in_download")


@pytest.mark.parametrize("name", ["Featurettes/Making Of.mkv", "Other/Another.Film.1999.mkv", "heat-trailer.mkv"])
def test_a_video_that_isnt_the_film_is_told_too(nas: Nas, name: str) -> None:
    title, entry = nas.film()
    nas.file(f"{entry}/{name}", 8 * GB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert os.path.basename(name) in said(plan, "only_in_download")


@pytest.mark.parametrize(
    ("name", "size", "is_told"),
    [
        ("Sample/heat.mkv", 299 * MB, False),
        ("heat-sample.mkv", 60 * MB, False),
        ("heat-sample.mkv", 300 * MB, True),
        ("Sample/heat.iso", 60 * MB, True),
        ("heat-trailer.mkv", 60 * MB, True),
    ],
)
def test_a_sample_is_no_reason_for_a_warning(nas: Nas, name: str, size: int, is_told: bool) -> None:
    """Most releases have one. But it is shown like everything else that goes."""
    title, entry = nas.film()
    nas.file(f"{entry}/{name}", size)
    nas.file(f"{entry}/Sample/another.sample.mkv", 9 * MB)
    nas.scan()
    plan = nas.delete(title, places=["library", "downloads"])
    assert ("only_in_download" in codes(plan)) == is_told
    assert {f"{entry}/{name}", f"{entry}/Sample/another.sample.mkv"} <= paths(nas, plan)


@pytest.mark.parametrize(("size", "is_shared"), [(60 * MB, False), (300 * MB, True)])
def test_a_sample_doesnt_make_a_torrent_shared(nas: Nas, size: int, is_shared: bool) -> None:
    """Of another season, or as a loose file, which is a title of its own."""
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01/Sample/Some.Show.S02E01.sample.mkv", size)
    nas.link("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", "shows/Some Show/Season 01/Some Show - S01E01.mkv")
    nas.file("DL/Heat.1995.mkv", GB)
    nas.file("DL/unknown-sample.mkv", size)
    nas.link("DL/Heat.1995.mkv", "movies/Heat (1995)/heat.mkv")
    nas.transmission.add(nas.dl, ["Heat.1995.mkv", "unknown-sample.mkv"], GB, name="Heat")
    nas.scan()
    for item in (("shows/Some Show", [1]), "movies/Heat (1995)"):
        plan = nas.plan(item, places=["library", "downloads"])
        assert bool(plan["shared"]) == is_shared, item


def test_a_sample_that_is_all_a_library_title_has(nas: Nas) -> None:
    """It can be a short film with that word in its name."""
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("movies/Free Sample (2012)/Free Sample.mkv", 100 * MB)
    names = ["Heat (1995)/heat.mkv", "Free Sample (2012)/Free Sample.mkv"]
    nas.transmission.add(nas.share / "movies", names, GB, name="both")
    nas.scan()
    assert nas.plan("movies/Heat (1995)")["shared"][0]["titles"] == ["Free Sample (2012)"]


@pytest.mark.parametrize(("count", "is_told"), [(1, False), (4, True)])
def test_small_files_that_are_only_in_the_download_add_up(nas: Nas, count: int, is_told: bool) -> None:
    title, entry = nas.film()
    for number in range(count):
        nas.file(f"{entry}/Soundtrack/{number}.mp3", 4 * MB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert ("only_in_download" in codes(plan)) == is_told
    if is_told:
        assert "16 MB" in said(plan, "only_in_download")


def test_a_torrent_is_shared_with_an_album_of_small_songs(nas: Nas) -> None:
    for number in range(4):
        nas.file(f"courses/Album/{number}.mp3", 4 * MB)
    nas.file("courses/Course/lesson.mkv", GB)
    songs = [f"Album/{number}.mp3" for number in range(4)]
    nas.transmission.add(nas.share / "courses", ["Course/lesson.mkv", *songs], GB, name="both")
    nas.scan()
    plan = nas.plan("courses/Course")
    assert (plan["files"], plan["shared"][0]["titles"]) == ([], ["Album"])


def test_a_torrent_is_shared_with_what_has_no_videos(nas: Nas) -> None:
    for name in ("One", "Two"):
        nas.file(f"courses/{name}/book.pdf", 1000)
    nas.transmission.add(nas.share / "courses", ["One/book.pdf", "Two/book.pdf"], 2000, name="Books")
    nas.file("DL/Pack/Heat.1995.1080p/heat.mkv", GB)
    nas.file("DL/Pack/Album/01.flac", 100 * MB)
    nas.link("DL/Pack/Heat.1995.1080p/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.transmission.add(nas.dl, ["Pack/Heat.1995.1080p/heat.mkv", "Pack/Album/01.flac"], GB, name="Pack")
    nas.transmission.add(nas.dl / "Pack", ["Heat.1995.1080p/heat.mkv"], GB, name="Single")
    nas.scan()
    assert nas.plan("courses/One")["shared"][0]["titles"] == ["Two"]
    assert nas.plan("movies/Heat (1995)", places=["library", "downloads"])["shared"]


def test_a_cross_seed_without_a_folder_doesnt_make_the_nfo_matter(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.transmission.add(nas.share / entry, ["heat.mkv"], GB, name="no folder")
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert (plan["shared"], len(plan["torrents"])) == ([], 2)
    assert plan["freed_bytes"] > 10 * GB


# ---- Torrents and apps ----


@pytest.mark.parametrize(
    "folder", ["DL//radarr", "DL/./radarr", "DL/sonarr/../radarr", "DL/radarr/", "DL/films", "DL/up/DL/radarr"]
)
def test_torrent_folders_that_are_written_in_another_way(nas: Nas, folder: str) -> None:
    title, entry = nas.film()
    nas.symlink("DL/radarr", "DL/films")
    nas.symlink(".", "DL/up")
    hash_ = nas.torrent(entry, downloadDir=f"{nas.share}/{folder}")
    nas.scan()
    assert [torrent["hash"] for torrent in nas.title(title)["torrents"]] == [hash_]
    plan = nas.plan(title, places=["library", "downloads"])
    assert [torrent["hash"] for torrent in plan["torrents"]] == [hash_]


def test_a_torrent_with_dots_in_its_files(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("DL/radarr/other.mkv", GB)
    hash_ = nas.transmission.add(nas.dl / "radarr", ["../../movies/Heat (1995)/heat.mkv"], GB, name="odd")
    nas.scan()
    assert [torrent["hash"] for torrent in nas.plan("movies/Heat (1995)")["torrents"]] == [hash_]


def test_a_torrent_whose_folder_is_the_whole_share(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    hash_ = nas.transmission.add(nas.share, ["movies/Heat (1995)/heat.mkv"], GB)
    nas.scan()
    assert [torrent["hash"] for torrent in nas.plan("movies/Heat (1995)")["torrents"]] == [hash_]


def test_a_torrent_that_only_differs_in_case_blocks(nas: Nas) -> None:
    """On an SMB share it is the same folder. On this disk it isn't, so nobody can know."""
    title, entry = nas.film()
    nas.torrent(entry, downloadDir=str(nas.dl / "Radarr"))
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert any("only upper and lower case differ" in blocker for blocker in plan["blockers"])
    # Two films that are there with both names are no mystery
    nas.transmission.torrents.clear()
    for name in ("Album", "album"):
        nas.file(f"DL/{name}/01.flac", 100 * MB)
    nas.torrent("DL/album")
    nas.scan()
    assert nas.plan("DL/Album", places=["downloads"])["blockers"] == []


@pytest.mark.parametrize("theirs", ["heat.mkv", "heat.mkv.part"])
def test_an_unfinished_torrent_in_the_library(nas: Nas, theirs: str) -> None:
    nas.file("movies/Heat (1995)/heat.mkv.part", GB)
    hash_ = nas.transmission.add(nas.share / "movies", [f"Heat (1995)/{theirs}"], GB, percentDone=0.5)
    nas.scan()
    assert [torrent["hash"] for torrent in nas.plan("movies/Heat (1995)")["torrents"]] == [hash_]


def test_a_file_that_got_another_name_in_its_torrent(nas: Nas) -> None:
    """Nothing else about the torrent changes then, so the list of files must be asked for again."""
    for season, name in ((1, "one"), (2, "two")):
        nas.file(f"shows/Some Show/Season 0{season}/{name}.S0{season}E01.mkv", GB)
    hash_ = nas.torrent("shows/Some Show")
    nas.scan()
    folder = nas.share / "shows/Some Show/Season 02"
    (folder / "two.S02E01.mkv").rename(folder / "new.S02E01.mkv")
    nas.transmission.torrents[hash_]["files"][1]["name"] = "Some Show/Season 02/new.S02E01.mkv"
    assert nas.plan(("shows/Some Show", [2]))["files"] == []


@pytest.mark.parametrize("known", ["never", "before a restart"])
def test_the_library_waits_for_a_first_answer_from_transmission(nas: Nas, known: str) -> None:
    """Nobody knows if a torrent seeds from it. An old answer, also a saved one, says enough."""
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.transmission.down = known == "never"
    nas.scan()
    nas.transmission.down = True
    nas._state = None
    nas.state.load_cache()
    blockers = nas.plan("movies/Heat (1995)")["blockers"]
    assert any("never had an answer" in blocker for blocker in blockers) == (known == "never")
    assert bool(blockers) == (known == "never")


@pytest.mark.parametrize(
    ("folder", "files"),
    [
        ("/data/movies", ["Heat (1995)/x.mkv"]),
        ("/data/movies/Heat (1995)", ["Heat (1995) Bluray-1080p.mkv"]),
        ("/data/DL/radarr/Heat.1995.1080p.BluRay.x264-GRP", ["heat.mkv"]),
        ("/data/DL", ["radarr/Heat.1995.1080p.BluRay.x264-GRP/release.nfo"]),
    ],
)
def test_a_torrent_in_an_unknown_folder_with_a_name_of_ours_blocks(nas: Nas, folder: str, files: list[str]) -> None:
    title, _ = nas.film()
    nas.transmission.add(folder, files, GB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert any("path_map" in blocker for blocker in plan["blockers"])


@pytest.mark.parametrize("name", ["Heat (1995)/01.flac", "Another/heat.mkv"])
def test_a_torrent_elsewhere_on_our_disk_with_a_name_of_ours(nas: Nas, name: str) -> None:
    """Music has the names of films, and there are many films called movie.mkv. Its files are where Transmission says,
    so the path is right."""
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    path = nas.file(f"music/{name}", MB)
    nas.transmission.add(nas.share / "music", [name], MB)
    nas.scan()
    assert nas.plan("movies/Heat (1995)")["blockers"] == []
    path.unlink()
    assert any("path_map" in blocker for blocker in nas.plan("movies/Heat (1995)")["blockers"])


def test_a_torrent_elsewhere_that_has_the_same_file_as_ours(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """The library is mounted in a second place too, and there Transmission's path is right. But the file is ours."""
    mine = nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.transmission.add(nas.share / "mounted again", ["Heat (1995)/heat.mkv"], GB)
    nas.scan()
    real = os.stat

    def stat(path: Any, **more: Any) -> os.stat_result:
        return real(str(path).replace("/mounted again/", "/movies/"), **more)

    monkeypatch.setattr(planner.os, "stat", stat)
    assert os.path.samestat(os.stat(nas.share / "mounted again/Heat (1995)/heat.mkv"), real(mine))
    assert any("path_map" in blocker for blocker in nas.plan("movies/Heat (1995)")["blockers"])


@pytest.mark.parametrize("link", ["links/Heat", "DL/Heat", "links/there/../Heat"])
def test_a_torrent_whose_own_folder_is_a_symlink(nas: Nas, link: str) -> None:
    """Its path is a symlink that leads to the library, perhaps from a folder that Cleanout doesn't look in."""
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    (nas.share / "links/there").mkdir(parents=True)
    folder, _, name = link.rpartition("/")
    nas.symlink("movies/Heat (1995)", f"{folder.replace('/there/..', '')}/{name}")
    hash_ = nas.transmission.add(nas.share, [f"{link}/heat.mkv"], GB)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    assert plan["blockers"] or [torrent["hash"] for torrent in plan["torrents"]] == [hash_]
    assert link == "DL/Heat" or plan["blockers"] == []


def test_a_poster_in_an_unknown_folder_says_nothing(nas: Nas) -> None:
    title, _ = nas.film()
    nas.transmission.add("/data/music/Album", ["01.flac", "poster.jpg"], GB)
    nas.scan()
    assert nas.plan(title, places=["library", "downloads"])["blockers"] == []


def test_all_the_torrents_disappeared(nas: Nas) -> None:
    """As after a start with an empty configuration folder."""
    title, entry = nas.film()
    nas.torrent(entry)
    nas.torrent(entry)
    nas.scan()
    nas.transmission.torrents.clear()
    for _ in range(2):  # It is still odd after a refresh and a restart
        assert "it had 2 before" in said(nas.plan(title), "torrents_disappeared")
        nas.state.refresh_torrents()
        nas.state.save_cache()
        nas._state = None
        nas.state.load_cache()


def test_the_last_torrent_that_we_removed_didnt_disappear(nas: Nas) -> None:
    title, entry = nas.film()
    other, _ = nas.film("Ronin", 1998)
    nas.torrent(entry)
    nas.scan()
    nas.delete(title, places=["library", "downloads"])
    nas.state.refresh_torrents()
    assert "torrents_disappeared" not in codes(nas.plan(other))


def test_radarr_has_one_of_two_folders_that_look_the_same(nas: Nas) -> None:
    decomposed, composed = (f"movies/{unicodedata.normalize(form, 'Blå (2000)')}" for form in ("NFD", "NFC"))
    nas.file(f"{decomposed}/film.mkv", GB)
    nas.file(f"{composed}/film.mkv", GB + 1)
    nas.radarr.add("Blå", nas.share / composed)
    nas.scan()
    assert nas.plan(decomposed, places=["library", "arr"])["arr"] == []
    assert len(nas.plan(composed, places=["library", "arr"])["arr"]) == 1


def test_warnings_about_torrents(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry, ratio=0.2, secondsSeeding=2 * 86400)
    nas.scan()
    message = said(nas.plan(title, places=["library", "downloads"]), "goal_not_met")
    assert "ratio 0.20 after 2 days" in message
    assert "a ratio of 1 or 14 days" in message
    assert nas.plan(title, places=["library"])["torrents"] == []


def test_a_ratio_just_below_the_goal_doesnt_look_like_it(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry, ratio=0.999, secondsSeeding=2 * 86400)
    nas.scan()
    assert "ratio 0.99 after" in said(nas.plan(title, places=["downloads"]), "goal_not_met")


def test_still_downloading(nas: Nas) -> None:
    nas.file("DL/Heat.1995.1080p/heat.mkv", GB)
    nas.torrent("DL/Heat.1995.1080p", percentDone=0.42, status=4)
    nas.scan()
    plan = nas.plan("DL/Heat.1995.1080p", places=["downloads"])
    assert "42 %" in said(plan, "still_downloading")


def test_radarr(nas: Nas) -> None:
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.scan()
    without = nas.plan(title, places=["library"])
    assert "Radarr" in said(without, "still_monitored")
    assert without["arr"] == []  # Only what will be done
    arr = without["places"]["arr"]
    assert (arr["available"], arr["selected"], arr["count"]) == (True, False, 1)
    plan = nas.plan(title, places=["library", "arr"])
    assert plan["arr"] == [{"app": "radarr", "title": "Heat", "year": 1995, "action": "remove", "seasons": None}]
    assert "still_monitored" not in codes(plan)
    assert plan["places"]["arr"]["selected"] is True


def test_sonarr_with_seasons(nas: Nas) -> None:
    series(nas)
    monitored = [{"seasonNumber": 1, "monitored": True}, {"seasonNumber": 2, "monitored": False}]
    nas.sonarr.add("Some Show", nas.share / "shows/Some Show", seasons=monitored)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1, 2]), places=["library", "arr"])
    assert plan["arr"] == [
        {"app": "sonarr", "title": "Some Show", "year": 2000, "action": "unmonitor", "seasons": [1, 2]}
    ]
    assert "still_monitored" in codes(nas.plan(("shows/Some Show", [1, 2]), places=["library"]))
    assert "still_monitored" not in codes(nas.plan(("shows/Some Show", [2]), places=["library"]))


def test_unmonitored_titles_get_no_warning(nas: Nas) -> None:
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995, monitored=False)
    nas.scan()
    assert "still_monitored" not in codes(nas.plan(title, places=["library"]))


def test_many_of_the_same_warning_become_one(nas: Nas) -> None:
    titles = [nas.film(f"Film {letter}", size=GB)[0] for letter in "ABCDEFG"]
    nas.scan()
    plan = nas.plan(*titles, places=["library"])
    message = said(plan, "linked_download_stays")
    assert "7 GB" in message
    assert plan["title_count"] == 7


# ---- When something is away ----


def test_transmission_is_down(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    nas.transmission.down = True
    for places in (["downloads"], ["torrents"], ["library", "downloads"]):
        plan = nas.plan(title, places=places)
        assert any("Transmission" in blocker for blocker in plan["blockers"])
        assert plan["places"]["downloads"]["available"] is False
        assert plan["places"]["downloads"]["reason"]
    assert nas.plan(title, places=["library"])["blockers"] == []


def test_transmission_is_off(nas: Nas) -> None:
    title, entry = nas.film()
    nas.without("transmission")
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    assert plan["blockers"] == []
    assert paths(nas, plan) == files_in(nas, title, entry)
    assert plan["places"]["torrents"]["available"] is False


def test_a_torrent_that_was_added_after_the_scan(nas: Nas) -> None:
    title, entry = nas.film()
    nas.scan()
    hash_ = nas.torrent(entry)
    plan = nas.plan(title, places=["downloads"])
    assert [torrent["hash"] for torrent in plan["torrents"]] == [hash_]


@pytest.mark.parametrize("folder", ["DL", "old"])
def test_a_wrong_path_map_to_a_folder_that_is_there(nas: Nas, folder: str) -> None:
    """One of our own folders, or one with a leftover of the same name."""
    title, entry = nas.film()
    name = os.path.basename(entry)
    nas.file(f"old/{name}/release.nfo", 500)
    path_map = {"/data": str(nas.share / folder)}
    nas.config = nas.make_config(transmission={"url": "http://transmission:9091", "path_map": path_map})
    nas.transmission.add("/data", [f"{name}/heat.mkv", f"{name}/release.nfo"], 10 * GB)
    nas.scan()
    assert any("path_map" in blocker for blocker in nas.plan(title, places=["library", "downloads"])["blockers"])


def test_a_wrong_path_map_blocks_deleting_downloads(nas: Nas) -> None:
    title, entry = nas.film()
    name = entry.rpartition("/")[2]
    nas.transmission.add("/somewhere/else", [f"{name}/heat.mkv"], GB)
    nas.scan()
    assert any("path_map" in blocker for blocker in nas.plan(title, places=["downloads"])["blockers"])
    assert nas.plan(title, places=["library"])["blockers"] == []


def test_radarr_is_down(nas: Nas) -> None:
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.scan()
    nas.radarr.down = True
    nas.state.refresh_services()
    assert nas.plan(title, places=["library"])["blockers"] == []
    plan = nas.plan(title, places=["library", "arr"])
    assert any("Radarr" in blocker for blocker in plan["blockers"])


def test_a_folder_that_fails_while_planning(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """The mount is soft, so a single call can fail. What can't be read is unknown, and not gone."""
    title, _ = nas.film()
    nas.file(f"{title}/Extras/making-of.mkv", GB)
    other, _ = nas.film("Ronin", 1998)
    nas.scan()
    real = os.scandir

    def scandir(path: str) -> Any:
        if path.endswith("/Extras"):
            raise OSError(110, "Connection timed out")
        return real(path)

    monkeypatch.setattr(scanner.os, "scandir", scandir)
    plan = nas.plan(title, places=["library", "downloads"])
    assert any("Connection timed out" in blocker for blocker in plan["blockers"])
    assert nas.plan(other, places=["library", "downloads"])["blockers"] == []


def test_another_name_that_fails_while_planning(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """If it counted as gone, the plan would say that the space is freed."""
    title, entry = nas.film()
    other = nas.link(f"{entry}/heat.mkv", "courses/Acting/heat.mkv")
    nas.scan()
    real = os.lstat

    def lstat(path: Any, **more: Any) -> os.stat_result:
        if path == str(other):
            raise OSError(5, "Input/output error")
        return real(path, **more)

    monkeypatch.setattr(scanner.os, "lstat", lstat)
    assert nas.plan(title, places=["library"])["blockers"]


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_the_share_is_away(nas: Nas, how: str) -> None:
    title, _ = nas.film()
    nas.scan()
    nas.share.rename(nas.folder / "elsewhere")
    if how == "empty":
        for folder in ("movies", "kids", "shows", "courses", "DL"):
            (nas.share / folder).mkdir(parents=True)
    plan = nas.plan(title, places=["library", "downloads"])
    assert plan["blockers"]
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert nas.title(title)["location"] == "linked"  # The old result is still there


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_one_library_is_away(nas: Nas, how: str) -> None:
    """Another mount than the rest. The names there are needed to know what is freed."""
    title, _ = nas.film()
    nas.film("Ronin", 1998, folder="kids")
    nas.scan()
    nas.was_on_another_device("kids")
    shutil.move(nas.share / "kids", nas.folder / "kids")
    if how == "empty":
        (nas.share / "kids").mkdir()
    assert nas.plan(title, places=["library"])["blockers"]


# ---- The disk is read again ----


def test_what_changed_since_the_scan(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.scan()
    nas.file(f"{title}/extra.srt", 100)
    (nas.share / title / "poster.jpg").unlink()
    nas.file("DL/Heat.1995.720p.mkv", GB)  # Not linked to it, and so not its business
    plan = nas.plan(title, places=["library", "downloads"])
    assert paths(nas, plan) == files_in(nas, title, entry)
    assert f"{title}/extra.srt" in paths(nas, plan)


def test_another_name_disappeared_since_the_scan(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    other = nas.link(f"{entry}/heat.mkv", "courses/Acting/heat.mkv")
    nas.scan()
    other.unlink()
    plan = nas.plan(title, places=["library", "downloads"])
    assert (plan["freed_bytes"], plan["shared"]) == (5 * GB + 2500, [])


def test_a_download_that_belongs_to_the_title_since_the_scan(nas: Nas) -> None:
    """It wasn't the title's when the scan was done, so it has to be read again too."""
    title, entry = nas.film(size=5 * GB)
    nas.file("DL/extras/making-of.mkv", GB)
    nas.scan()
    nas.link("DL/extras/making-of.mkv", f"{title}/making-of.mkv")
    nas.file("DL/extras/new.nfo", 100)
    plan = nas.plan(title, places=["library", "downloads"])
    assert paths(nas, plan) == files_in(nas, title, entry, "DL/extras")


def test_link_counts_are_asked_for_again_after_a_pause(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """Over SMB, a file that was just listed often has one link, whatever is true. One pause is for the whole plan."""
    titles = []
    for number in range(20):
        title, entry = nas.film(f"Film {number}", size=GB)
        nas.link(f"{entry}/film {number}.mkv", f"backup/{number}.mkv")
        titles.append(title)
    nas.scan()
    nas.state.settle_seconds = 0.2
    real = scanner.make_record
    listed_at: dict[str, float] = {}

    def make_record(path: str, root: str, status: os.stat_result) -> Any:
        record = real(path, root, status)
        is_cached = time.monotonic() - listed_at.setdefault(path, time.monotonic()) < 0.2
        return record._replace(nlink=1) if record and is_cached else record

    monkeypatch.setattr(scanner, "make_record", make_record)
    start = time.monotonic()
    plan = nas.plan(*titles, places=["library", "downloads"])
    assert time.monotonic() - start < 1
    assert plan["freed_bytes"] == 20 * 2500  # The films have a third name, in backup
    assert codes(plan) == ["linked_outside"]


def test_one_name_knows_more_about_the_links_than_another(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.link(f"{entry}/heat.mkv", "backup/heat.mkv")
    real = scanner.make_record

    def make_record(path: str, root: str, status: os.stat_result) -> Any:
        record = real(path, root, status)
        return record._replace(nlink=1) if record and "/movies/" in path else record

    monkeypatch.setattr(scanner, "make_record", make_record)
    nas.scan()
    assert nas.plan(title, places=["library", "downloads"])["freed_bytes"] == 2500


def test_a_title_that_is_gone(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("movies/Ronin (1998)/ronin.mkv", GB)
    nas.scan()
    shutil.rmtree(nas.share / "movies/Heat (1995)")
    plan = nas.plan("movies/Heat (1995)", "movies/Ronin (1998)", places=["library"])
    assert any("has changed on the disk" in blocker for blocker in plan["blockers"])


def test_ignored_folders_go_with_a_whole_title(nas: Nas) -> None:
    title, entry = nas.film()
    nas.file(f"{title}/.@__thumb/poster.jpg", 300)
    nas.file(f"{entry}/.@__thumb/small/heat.jpg", 30)
    nas.file("movies/@Recycle/Old (2000)/old.mkv", GB)
    nas.scan()
    assert nas.title(title)["file_count"] == 3  # Still ignored in the list
    assert nas.title(title)["size"] == 10 * GB + 2500
    plan = nas.plan(title, places=["library"])
    assert paths(nas, plan) == files_in(nas, title)
    assert f"{title}/.@__thumb/poster.jpg" in paths(nas, plan)
    assert plan["places"]["library"]["count"] == 3
    everywhere = nas.plan(title, places=["library", "downloads"])
    assert paths(nas, everywhere) == files_in(nas, title, entry)
    assert everywhere["freed_bytes"] == 10 * GB + 2830


def test_a_name_in_an_ignored_folder_is_a_name_too(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.link(f"{entry}/heat.mkv", f"{title}/.@__thumb/heat.mkv")
    nas.scan()
    assert nas.plan(title, places=["library", "downloads"])["freed_bytes"] == 5 * GB + 2500
    nas.link(f"{entry}/heat.mkv", "movies/@Recycle/heat.mkv")
    plan = nas.plan(title, places=["library", "downloads"])
    assert (plan["freed_bytes"], codes(plan)) == (2500, ["linked_outside"])


def test_an_ignored_folder_that_fails_only_matters_if_it_goes(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    series(nas)
    nas.file("shows/Some Show/Season 01/.@__thumb/a.jpg", 100)
    nas.scan()
    real = os.scandir

    def scandir(path: str) -> Any:
        if path.endswith(".@__thumb"):
            raise OSError(5, "Input/output error")
        return real(path)

    monkeypatch.setattr(scanner.os, "scandir", scandir)
    assert nas.plan(("shows/Some Show", [1]), places=["library"])["blockers"] == []
    assert nas.plan("shows/Some Show", places=["library"])["blockers"]


def test_a_download_goes_with_its_ignored_folders_also_for_one_season(nas: Nas) -> None:
    """The folder of a title that is only in the downloads is that of a download, and those go as a whole."""
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01/.@__thumb/a.jpg", 100)
    nas.scan()
    [path] = nas.titles()
    assert nas.plan(path, places=["library"])["files"] == []  # It has nothing there, also not the ignored folder
    plan = nas.delete((path, [1]), places=["downloads"])
    assert plan["places"]["library"]["forced"] is False
    assert not nas.exists("DL/sonarr/Some.Show.S01")


def test_ignored_folders_stay_when_only_some_seasons_go(nas: Nas) -> None:
    series(nas)
    nas.file("shows/Some Show/Season 01/.@__thumb/a.jpg", 100)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["library"])
    assert not any("@__thumb" in path for path in paths(nas, plan))
    assert "Season 01/.@__thumb" in said(plan, "ignored_folders")


# ---- Torrents that seed straight from the library ----


def test_library_forces_the_torrents_that_seed_from_it(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("movies/Heat (1995)/poster.jpg", 100)
    hashes = {nas.torrent("movies/Heat (1995)"), nas.torrent("movies/Heat (1995)")}
    nas.scan()
    title = nas.title("movies/Heat (1995)")
    assert title["location"] == "library"
    assert {torrent["hash"] for torrent in title["torrents"]} == hashes
    plan = nas.plan("movies/Heat (1995)", places=["library"])
    assert {torrent["hash"] for torrent in plan["torrents"]} == hashes
    torrents = plan["places"]["torrents"]
    assert (torrents["selected"], torrents["forced"], torrents["count"]) == (True, True, 2)
    assert "straight from the library" in torrents["reason"]


def test_a_season_forces_only_its_own_torrent(nas: Nas) -> None:
    hashes = []
    for season in (1, 2):
        nas.file(f"shows/Some Show/Season {season}/Some Show - S0{season}E01.mkv", GB)
        hashes.append(nas.torrent(f"shows/Some Show/Season {season}"))
    nas.scan()
    plan = nas.plan(("shows/Some Show", [2]), places=["library"])
    assert [torrent["hash"] for torrent in plan["torrents"]] == [hashes[1]]
    assert (plan["shared"], plan["freed_bytes"]) == ([], GB)


def test_a_torrent_for_several_seasons_in_the_library_is_shared(nas: Nas) -> None:
    for season in (1, 2, 3):
        nas.file(f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv", GB)
    nas.file("shows/Some Show/Season 01/Some Show - S01E02.mkv", GB)  # Not in the torrent
    both = nas.transmission.add(
        nas.share / "shows",
        [f"Some Show/Season 0{season}/Some Show - S0{season}E01.mkv" for season in (1, 2)],
        2 * GB,
    )
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["library", "torrents"])
    assert paths(nas, plan) == {"shows/Some Show/Season 01/Some Show - S01E02.mkv"}
    assert plan["torrents"] == []
    [shared] = plan["shared"]
    assert (shared["titles"], shared["size"], shared["included"]) == (["Some Show, season 2"], GB, False)
    assert "straight from the library" in said(plan, "shared_kept")

    included = nas.plan(("shows/Some Show", [1]), places=["library"], shared=True)
    assert paths(nas, included) == files_in(nas, "shows/Some Show/Season 01")
    assert [torrent["hash"] for torrent in included["torrents"]] == [both]
    assert [m["level"] for m in included["messages"] if m["code"] == "shared_included"] == ["danger"]

    for wanted in (("shows/Some Show", [1, 2]), "shows/Some Show"):
        plan = nas.plan(wanted, places=["library"])
        assert (plan["shared"], len(plan["torrents"])) == ([], 1)


def test_a_torrent_for_several_films_in_the_library_is_shared(nas: Nas) -> None:
    for name in ("Alpha (2001)", "Beta (2002)"):
        nas.file(f"movies/{name}/film.mkv", GB)
    nas.transmission.add(nas.share / "movies", ["Alpha (2001)/film.mkv", "Beta (2002)/film.mkv"], 2 * GB)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", places=["library"])
    assert (plan["files"], plan["torrents"]) == ([], [])
    assert plan["blockers"]  # There is nothing left to do
    assert plan["places"]["library"]["available"] is False
    assert "shared" in plan["places"]["library"]["reason"]
    both = nas.plan("movies/Alpha (2001)", "movies/Beta (2002)", places=["library"])
    assert (both["shared"], both["freed_bytes"], both["blockers"]) == ([], 2 * GB, [])


def test_a_library_torrent_while_transmission_is_down(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.torrent("movies/Heat (1995)")
    nas.scan()
    nas.transmission.down = True
    assert any("straight from the library" in b for b in nas.plan("movies/Heat (1995)")["blockers"])


# ---- Cross-seeds ----


def test_a_cross_seed_that_also_has_something_else_is_shared(nas: Nas) -> None:
    """Two torrents use the download of the film. One of them has another film too, in a folder of its own."""
    for name in ("alpha", "beta"):
        nas.file(f"DL/{name}/{name}.mkv", GB)
        nas.link(f"DL/{name}/{name}.mkv", f"movies/{name.title()} (2001)/film.mkv")
    single = nas.torrent("DL/alpha")
    bundle = nas.transmission.add(nas.dl, ["alpha/alpha.mkv", "beta/beta.mkv"], 2 * GB)
    nas.scan()
    plan = nas.plan("movies/Alpha (2001)", places=["library", "downloads", "torrents"])
    assert paths(nas, plan) == {"movies/Alpha (2001)/film.mkv"}
    assert plan["torrents"] == []
    [shared] = plan["shared"]
    assert {torrent["hash"] for torrent in shared["torrents"]} == {single, bundle}
    plan = nas.plan("movies/Alpha (2001)", places=["downloads"], shared=True)
    assert paths(nas, plan) == {"DL/alpha/alpha.mkv"}
    assert {torrent["hash"] for torrent in plan["torrents"]} == {single, bundle}


def test_a_season_pack_that_is_cross_seeded_as_singles(nas: Nas) -> None:
    hashes = []
    for number in (1, 2):
        file = f"DL/sonarr/Some.Show.S01/s01e0{number}.mkv"
        nas.file(file, GB)
        nas.link(file, f"shows/Some Show/Season 01/Some Show - S01E0{number}.mkv")
        nas.link(file, f"DL/cross/Some.Show.S01E0{number}/s01e0{number}.mkv")
        hashes.append(nas.torrent(f"DL/cross/Some.Show.S01E0{number}"))
    hashes += [nas.torrent("DL/sonarr/Some.Show.S01"), nas.torrent("DL/sonarr/Some.Show.S01")]
    nas.file("shows/Some Show/Season 02/Some Show - S02E01.mkv", GB)
    nas.scan()
    plan = nas.plan(("shows/Some Show", [1]), places=["library", "downloads"])
    assert {torrent["hash"] for torrent in plan["torrents"]} == set(hashes)
    assert (plan["freed_bytes"], plan["shared"], codes(plan)) == (2 * GB, [], [])
    assert len(plan["files"]) == 6


def test_folders_that_cant_be_read_block(nas: Nas) -> None:
    if os.geteuid() == 0:
        pytest.skip("Root can read everything")
    title, _ = nas.film()
    secret = nas.file(f"{title}/Extras/secret.mkv", GB).parent
    nas.scan()
    secret.chmod(0)
    try:
        assert any("no permission" in blocker for blocker in nas.plan(title, places=["library"])["blockers"])
    finally:
        secret.chmod(0o755)


# ---- Requests ----


def test_nothing_to_do(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.scan()
    assert nas.plan("movies/Heat (1995)", places=["downloads"])["blockers"]
    assert nas.plan("movies/Heat (1995)", places=[])["blockers"]


def test_requests_that_make_no_sense(nas: Nas) -> None:
    from cleanout.state import Problem

    title, _ = nas.film()
    nas.scan()
    id_ = nas.title(title)["id"]
    for wanted, status in (
        ([("no-such-id", None)], 404),
        ([(id_, frozenset({1}))], 400),
        ([(id_, frozenset())], 400),
        ([], 400),
    ):
        with pytest.raises(Problem) as problem:
            nas.state.plan(wanted, ["library"], False)
        assert problem.value.status == status
        # The page gets a new list by itself
        assert status != 404 or str(problem.value) == "One of the titles isn't there any more."


def test_a_plan_changes_nothing(nas: Nas) -> None:
    series(nas)
    nas.film()
    nas.scan()
    before = nas.tree()
    for title in nas.titles():
        nas.plan(title, places=ALL, shared=True)
    assert nas.tree() == before
    assert not {method for method, _ in nas.transmission.calls} & {"torrent-remove"}


def test_invalid_utf8_gets_through_as_json(nas: Nas) -> None:
    folder = os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)"
    os.mkdir(folder)
    Path(os.fsdecode(folder + b"/Bj\xf8rn.mkv")).write_bytes(b"x" * 100)
    nas.scan()
    [path] = nas.titles()
    from cleanout.text import to_json

    plan = json.loads(to_json(nas.plan(path, places=["library"])))
    assert plan["files"][0]["path"].endswith("/Bj\ufffdrn.mkv")
    assert plan["freed_bytes"] == 100


def test_sizes_are_written_for_people(nas: Nas) -> None:
    title, _ = nas.film(size=1_234 * MB)
    nas.scan()
    [message] = [m["message"] for m in nas.plan(title)["messages"]]
    assert "1.23\u00a0GB" in message or "1.2\u00a0GB" in message
