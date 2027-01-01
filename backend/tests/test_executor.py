"""What really happens on the disk.

`Nas.delete` compares the whole tree before and after with the plan, also outside the share. The other tests change
something between the plan and the delete, and look at what is left.
"""

import json
import os
import shutil
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from cleanout import executor
from cleanout.executor import Refused, RootAway, delete_file, delete_folder, open_folder
from cleanout.models import FileRecord
from cleanout.planner import PlannedFile
from cleanout.state import Problem

from .conftest import GB, Nas
from .test_planner import ALL, series, trilogy


def gone(before: dict[str, Any], nas: Nas) -> set[str]:
    """What is no longer there, and a check that nothing else was touched."""
    after = nas.tree()
    assert {path: entry for path, entry in before.items() if path in after} == after
    return {os.path.relpath(path, nas.share) for path in before if path not in after}


def steps(job: dict[str, Any]) -> dict[str, str]:
    return {step["name"]: step["state"] for step in job["steps"]}


# ---- Everything goes as planned ----


@pytest.mark.parametrize("places", [["library"], ["downloads"], ["torrents"], ["library", "downloads"], ALL])
def test_a_linked_film(nas: Nas, places: list[str]) -> None:
    title, entry = nas.film()
    nas.film("Ronin", 1998)
    mine, other = nas.torrent(entry), nas.torrent("DL/radarr/Ronin.1998.1080p.BluRay.x264-GRP")
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.radarr.add("Ronin", nas.share / "movies/Ronin (1998)", 1998)
    nas.scan()
    nas.delete(title, places=places)
    assert nas.exists(title) == ("library" not in places)
    assert nas.exists(entry) == ("downloads" not in places)
    assert nas.exists("DL/radarr")
    assert set(nas.transmission.torrents) == ({mine, other} if places == ["library"] else {other})
    assert len(nas.radarr.titles) == (1 if "arr" in places else 2)


def test_the_list_is_right_after_a_delete(nas: Nas) -> None:
    """Without another scan."""
    title, entry = nas.film(size=5 * GB)
    nas.torrent(entry)
    nas.scan()
    revision = nas.state.revision
    nas.delete(title, places=["library"])
    assert nas.state.revision > revision
    [(path, film)] = nas.titles().items()
    assert (path, film["location"], film["size"]) == (entry, "downloads", 5 * GB + 500)
    assert {file["links"] for file in nas.detail(path)["files"]} == {1}
    assert nas.plan(path, places=["downloads"])["freed_bytes"] == 5 * GB + 500


def test_everything_at_once_leaves_the_folders_themselves(nas: Nas) -> None:
    series(nas)
    trilogy(nas)
    nas.film()
    nas.film("Ronin", 1998, folder="kids")
    nas.scan()
    nas.delete(*nas.titles(), places=ALL)
    left = {os.path.relpath(path, nas.share) for path in nas.tree()}
    assert left == {".", "movies", "kids", "shows", "courses", "DL", "DL/radarr", "DL/sonarr"}
    assert nas.transmission.torrents == {}


@pytest.mark.parametrize("season", [1, 2, 3])
def test_one_season_of_a_mixed_series(nas: Nas, season: int) -> None:
    series(nas)
    nas.scan()
    nas.delete(("shows/Some Show", [season]), places=["library", "downloads"])
    assert not nas.exists(f"shows/Some Show/Season 0{season}")
    assert nas.exists("shows/Some Show/poster.jpg")
    for other in {1, 2, 3} - {season}:
        assert nas.exists(f"shows/Some Show/Season 0{other}/Some Show - S0{other}E01.mkv")
    # The list is right without another scan
    show = nas.detail("shows/Some Show")
    assert [s["number"] for s in show["seasons"]] == sorted({1, 2, 3} - {season})
    assert show["location"] == "linked"
    nas.delete("shows/Some Show", places=ALL)
    assert not nas.exists("shows/Some Show")


def test_a_shared_download(nas: Nas) -> None:
    trilogy(nas)
    nas.scan()
    nas.delete("movies/Alpha (2001)", places=["library", "downloads"])
    assert nas.exists("DL/radarr/Trilogy/part1.mkv")
    nas.delete("movies/Beta (2002)", places=["library", "downloads"])
    assert not nas.exists("DL/radarr/Trilogy")


def test_a_shared_download_that_is_included(nas: Nas) -> None:
    trilogy(nas)
    nas.scan()
    nas.delete("movies/Alpha (2001)", places=["library", "downloads"], shared=True)
    assert nas.exists("movies/Beta (2002)/b.mkv")
    assert nas.title("movies/Beta (2002)")["location"] == "library"


def test_cross_seeds(nas: Nas) -> None:
    title, entry = nas.film()
    nas.link(f"{entry}/heat.mkv", "DL/cross/Heat.Other/heat.mkv")
    for path in (entry, "DL/cross/Heat.Other", entry):
        nas.torrent(path)
    nas.scan()
    nas.delete(title, places=["library", "downloads"])
    assert nas.transmission.torrents == {}
    assert nas.exists("DL/cross")  # Torrents are downloaded to it
    assert nas.titles() == {}


@pytest.mark.parametrize("to_folder", [False, True])
def test_symlinks_are_deleted_and_never_followed(nas: Nas, to_folder: bool) -> None:
    nas.file("precious/film.mkv", GB)
    if to_folder:
        nas.symlink("precious", "movies/Heat (1995)")
    else:
        nas.symlink("precious/film.mkv", "movies/Heat (1995)/film.mkv")
        nas.symlink("precious", "movies/Heat (1995)/extras")
    nas.scan()
    nas.delete("movies/Heat (1995)", places=["library"])
    assert nas.exists("precious/film.mkv")
    assert not nas.exists("movies/Heat (1995)")


def test_a_symlink_goes_with_its_download(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995/heat.mkv", GB)
    nas.symlink("DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/Heat.mkv")
    nas.scan()
    nas.delete("movies/Heat (1995)", places=["downloads"])
    assert nas.titles() == {}


def test_loose_files(nas: Nas) -> None:
    nas.file("DL/Heat.1995.mkv", GB)
    nas.link("DL/Heat.1995.mkv", "movies/Heat (1995).mkv")
    nas.file("DL/Heat.1995.srt", 100)  # A download of its own
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    nas.delete("movies/Heat (1995).mkv", places=["library", "downloads"])
    assert nas.exists("DL/Heat.1995.srt")
    assert nas.plex.rescans == [("1", "/plex/movies")]


def test_difficult_names(nas: Nas) -> None:
    names = ["Blå & Ærlig", 'It\'s "Quoted"', "100% #1?", "千と千尋", unicodedata.normalize("NFD", "Blå")]
    for name in names:
        nas.film(name, 2001)
    os.mkdir(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)")
    Path(os.fsdecode(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)/film.mkv")).write_bytes(b"x")
    nas.scan()
    titles = list(nas.titles())
    assert len(titles) == 6
    for title in titles:
        nas.plan(title, places=["library", "downloads"])
    wanted = [(title["id"], None) for title in nas.titles().values()]
    plan = nas.state.plan(wanted, ["library", "downloads"], False)
    job = nas.carry_out(plan)
    assert (job["state"], job["errors"]) == ("done", [])
    assert os.listdir(nas.share / "movies") == []
    assert os.listdir(nas.dl / "radarr") == []
    json.dumps(nas.state.history_view())


def test_two_names_of_which_only_one_is_ours(nas: Nas) -> None:
    """The same name written in two ways are two folders. Only the one in the plan goes."""
    nfc, nfd = (unicodedata.normalize(form, "movies/Blå (2001)") for form in ("NFC", "NFD"))
    nas.file(f"{nfc}/film.mkv", GB)
    nas.file(f"{nfd}/film.mkv", GB)
    nas.scan()
    assert len(nas.titles()) == 2
    nas.delete(nfc, places=["library"])
    assert nas.exists(nfd)


def test_the_share_has_a_name_outside_our_folders(nas: Nas) -> None:
    title, entry = nas.film()
    nas.link(f"{entry}/heat.mkv", "backup/heat.mkv")
    nas.scan()
    plan = nas.delete(title, places=["library", "downloads"])
    assert plan["freed_bytes"] == 2500
    assert nas.exists("backup/heat.mkv")


def test_ignored_folders_go_with_what_they_are_in(nas: Nas) -> None:
    title, entry = nas.film()
    nas.file(f"{title}/.@__thumb/poster.jpg", 300)
    nas.file(f"{title}/Extras/.@__thumb/deep/er.jpg", 30)
    nas.file(f"{entry}/.@__thumb/heat.jpg", 3)
    nas.scan()
    nas.delete(title, places=["library", "downloads"])
    assert not nas.exists(title)
    assert not nas.exists(entry)


def test_other_ignored_folders_are_never_touched(nas: Nas) -> None:
    title, _ = nas.film()
    for folder in ("", "movies/", "DL/", "DL/radarr/", "movies-old/"):
        nas.file(f"{folder}@Recycle/Heat (1995)/heat.mkv", GB)
        nas.file(f"{folder}.@__thumb/default.jpg", 100)
    nas.scan()
    nas.delete(title, places=ALL)  # Compares everything before and after with the plan
    for folder in ("", "movies/", "DL/", "DL/radarr/", "movies-old/"):
        assert nas.exists(f"{folder}@Recycle/Heat (1995)/heat.mkv")
        assert nas.exists(f"{folder}.@__thumb/default.jpg")


def test_ignored_folders_stay_when_only_some_seasons_go(nas: Nas) -> None:
    series(nas)
    nas.file("shows/Some Show/Season 01/.@__thumb/a.jpg", 100)
    nas.file("shows/Some Show/.@__thumb/b.jpg", 100)
    nas.scan()
    nas.delete(("shows/Some Show", [1]), places=["library"])
    assert nas.exists("shows/Some Show/Season 01/.@__thumb/a.jpg")
    nas.delete("shows/Some Show", places=["library"])
    assert not nas.exists("shows/Some Show")


def test_excluded_folders_stay_also_inside_a_download(nas: Nas) -> None:
    nas.config = nas.make_config(downloads=[{"path": "DL", "exclude": ["Heat.1995/private"]}])
    nas.file("DL/Heat.1995/heat.mkv", GB)
    nas.file("DL/Heat.1995/private/notes.txt", 100)
    nas.scan()
    nas.delete("DL/Heat.1995", places=["downloads"])
    assert nas.exists("DL/Heat.1995/private/notes.txt")


def test_plex_is_asked_to_look_again(nas: Nas) -> None:
    title, _ = nas.film()
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    nas.delete(title, places=["library"])
    assert nas.plex.rescans == [("1", "/plex/movies/Heat (1995)")]


def test_one_failed_rescan_doesnt_stop_the_next(nas: Nas) -> None:
    for name in ("Alpha", "Beta", "Gamma"):
        nas.file(f"movies/{name} (2000)/film.mkv", GB)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    plan = nas.plan(*nas.titles(), places=["library"])
    nas.plex.refuses = {"/plex/movies/Alpha (2000)"}
    job = nas.carry_out(plan)
    assert nas.plex.rescans == [("1", "/plex/movies/Beta (2000)"), ("1", "/plex/movies/Gamma (2000)")]
    assert (job["state"], job["deleted_files"], steps(job)["plex"]) == ("done", 3, "failed")
    assert len(job["errors"]) == 1


def test_an_odd_name_doesnt_stop_the_rest_of_the_rescans(nas: Nas) -> None:
    os.mkdir(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)")
    Path(os.fsdecode(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)/film.mkv")).write_bytes(b"x")
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    wanted = [(title["id"], None) for title in nas.titles().values()]
    job = nas.carry_out(nas.state.plan(wanted, ["library"], False))
    assert (job["state"], job["deleted_files"]) == ("done", 2)
    assert ("1", "/plex/movies/Heat (1995)") in nas.plex.rescans


def test_plex_isnt_asked_forever_when_it_is_down(nas: Nas) -> None:
    for number in range(10):
        nas.file(f"movies/Film {number}/film.mkv", GB)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    plan = nas.plan(*nas.titles(), places=["library"])
    nas.plex.down = True
    nas.plex.asked = 0
    job = nas.carry_out(plan)
    assert nas.plex.asked == 3
    assert (job["state"], len(job["errors"])) == ("done", 1)


def test_radarr_gets_an_exclusion_and_never_deletes_files(nas: Nas) -> None:
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.scan()
    nas.delete(title, places=["library", "arr"])
    [request] = [r for r in nas.radarr.requests if r.method == "DELETE"]
    assert dict(request.url.params) == {"deleteFiles": "false", "addImportExclusion": "true"}


def test_sonarr_unmonitors_only_the_season(nas: Nas) -> None:
    series(nas)
    monitored = [{"seasonNumber": n, "monitored": True} for n in (1, 2, 3)]
    nas.sonarr.add("Some Show", nas.share / "shows/Some Show", seasons=monitored, tags=[7])
    nas.scan()
    nas.delete(("shows/Some Show", [2]), places=["library", "arr"])
    show = nas.sonarr.titles[1]
    assert {s["seasonNumber"]: s["monitored"] for s in show["seasons"]} == {1: True, 2: False, 3: True}
    assert (show["monitored"], show["tags"]) == (True, [7])


# ---- Something changed between the plan and the job ----


CHANGES: dict[str, Callable[[Nas, str, str], Any]] = {
    "another file with the same name and size": lambda nas, title, entry: swap(nas.share / title / "poster.jpg", 2000),
    "a file that was written to": lambda nas, title, entry: os.utime(nas.share / title / "poster.jpg", (5, 5)),
    "a file that grew": lambda nas, title, entry: os.truncate(nas.share / title / "poster.jpg", 2001),
    "a file that is gone": lambda nas, title, entry: (nas.share / title / "poster.jpg").unlink(),
    "a new file": lambda nas, title, entry: nas.file(f"{title}/notes.txt"),
    "an empty folder": lambda nas, title, entry: (nas.share / title / "Extras").mkdir(),
    "a folder that is a symlink now": lambda nas, title, entry: move_away(nas, title),
    "the whole library is a symlink now": lambda nas, title, entry: move_away(nas, "movies"),
    "the share is away": lambda nas, title, entry: nas.share.rename(nas.folder / "away"),
    "a new name outside": lambda nas, title, entry: nas.link(f"{entry}/heat.mkv", "backup/heat.mkv"),
    "a new name in another library": lambda nas, title, entry: nas.link(f"{entry}/heat.mkv", "kids/Heat/heat.mkv"),
    "a new symlink in another library": lambda nas, title, entry: nas.symlink(f"{entry}/heat.mkv", "kids/Heat/h.mkv"),
    "a new torrent": lambda nas, title, entry: nas.torrent(entry),
    "a new torrent for only one of the files": lambda nas, title, entry: nas.transmission.add(
        nas.share / entry, ["heat.mkv"], GB
    ),
    "the torrent is gone": lambda nas, title, entry: nas.transmission.torrents.clear(),
    # Changes neither the name, the folder nor the size of the torrent, so only asking for all the files tells
    "the torrent has a file of another film": lambda nas, title, entry: next(iter(nas.transmission.torrents.values()))[
        "files"
    ].append({"name": "../../kids/Ronin (1998)/ronin.mkv"}),
    "Transmission is down": lambda nas, title, entry: setattr(nas.transmission, "down", True),
}


def move_away(nas: Nas, path: str) -> None:
    """The same files, with the same inodes, but behind a symlink."""
    shutil.move(nas.share / path, nas.folder / "moved")
    (nas.share / path).symlink_to(nas.folder / "moved")


@pytest.mark.parametrize("change", CHANGES)
def test_nothing_is_deleted_if_something_has_changed(nas: Nas, change: str) -> None:
    title, entry = nas.film()
    nas.file("kids/Ronin (1998)/ronin.mkv", GB)
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    other = nas.plan(title)
    CHANGES[change](nas, title, entry)
    before, torrents = nas.tree(), set(nas.transmission.torrents)
    job = nas.carry_out(plan)
    assert gone(before, nas) == set()
    assert set(nas.transmission.torrents) == torrents
    assert job["state"] == "refused"
    assert "Nothing was deleted" in job["errors"][0]
    assert refused(nas, plan["id"]).status == refused(nas, other["id"]).status == 409
    assert nas.state.history_view()["jobs"] == []


def test_what_a_torrent_does_by_itself_is_no_change(nas: Nas) -> None:
    title, entry = nas.film()
    hash_ = nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    nas.transmission.torrents[hash_].update(uploadedEver=10**12, rateUpload=10**6, secondsSeeding=10**7, status=0)
    assert nas.carry_out(plan)["state"] == "done"


def test_a_download_that_grows_must_be_paused_first(nas: Nas) -> None:
    path = nas.file("DL/radarr/Heat.1995/heat.mkv.part", GB)
    nas.transmission.add(nas.dl / "radarr", ["Heat.1995/heat.mkv"], 2 * GB, percentDone=0.5, status=4)
    nas.scan()
    plan = nas.plan("DL/radarr/Heat.1995", places=["downloads"])
    os.truncate(path, GB + 5)
    job = nas.carry_out(plan)
    assert path.exists()
    assert "Pause its torrent" in job["errors"][0]
    assert nas.carry_out(nas.plan("DL/radarr/Heat.1995", places=["downloads"]))["state"] == "done"


def copied_film(nas: Nas) -> tuple[Path, Path]:
    """In the library and the downloads, as two files."""
    return nas.file("movies/Heat (1995)/heat.mkv", GB), nas.file("DL/radarr/Heat.1995.1080p/heat.mkv", GB)


@pytest.mark.parametrize("place", ["library", "downloads"])
@pytest.mark.parametrize("when", ["before the job", "during the job"])
@pytest.mark.parametrize("change", ["gone", "another file"])
def test_the_copy_that_was_to_stay(nas: Nas, place: str, when: str, change: str) -> None:
    """Deleting the other one frees as much as before, so the space says nothing."""
    mine, other = copied_film(nas) if place == "library" else copied_film(nas)[::-1]
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=[place])

    def lose() -> None:
        if change == "gone":
            other.unlink()
        else:
            swap(other, 5)

    if when == "before the job":
        lose()
    job = nas.carry_out(plan, lose if when == "during the job" else None)
    assert mine.exists()
    assert job["state"] == ("refused" if when == "before the job" else "failed")
    if when == "during the job":
        assert str(other) in job["errors"][0]


def test_a_copy_goes_when_the_other_one_stays(nas: Nas) -> None:
    library, _ = copied_film(nas)
    nas.scan()
    nas.delete("movies/Heat (1995)", places=["downloads"])
    assert library.exists()


@pytest.mark.parametrize("when", ["before the job", "during the job"])
def test_a_name_outside_doesnt_replace_the_one_in_the_library(nas: Nas, when: str) -> None:
    """The file isn't lost, and nothing is freed either time. But the library was to keep it."""
    title, entry = nas.film()
    nas.link(f"{entry}/heat.mkv", "backup/heat.mkv")
    nas.scan()
    plan = nas.plan(title, places=["downloads"])
    lose = (nas.share / title / "Heat (1995) Bluray-1080p.mkv").unlink
    if when == "before the job":
        lose()
    job = nas.carry_out(plan, lose if when == "during the job" else None)
    assert nas.exists(f"{entry}/heat.mkv")
    assert job["state"] == ("refused" if when == "before the job" else "partial")


def test_a_new_warning_is_a_change(nas: Nas) -> None:
    """The same files go, and the same torrent. But now it is missing something that it had when the plan was made."""
    title, entry = nas.film()
    hash_ = nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    nas.transmission.torrents[hash_].update(percentDone=0.5, status=4)
    job = nas.carry_out(plan)
    assert job["state"] == "refused"
    assert "is still downloading" in job["errors"][0]


def test_a_warning_with_new_numbers_is_no_change(nas: Nas) -> None:
    title, entry = nas.film()
    hash_ = nas.torrent(entry, ratio=0.1, secondsSeeding=86400)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    nas.transmission.torrents[hash_].update(uploadedEver=3 * GB, secondsSeeding=5 * 86400)
    assert nas.carry_out(plan)["state"] == "done"


def test_a_new_thumbnail_is_a_change(nas: Nas) -> None:
    """It would go with the folder, and nobody has seen it in the plan."""
    title, _ = nas.film()
    nas.file(f"{title}/.@__thumb/old.jpg", 100)
    nas.scan()
    plan = nas.plan(title)
    assert f"{nas.share}/{title}/.@__thumb" in plan["folders"]
    nas.file(f"{title}/.@__thumb/new.jpg", 100)
    job = nas.carry_out(plan)
    assert job["state"] == "refused"
    assert "new.jpg" in job["errors"][0]
    assert nas.carry_out(nas.plan(title))["state"] == "done"


def test_only_what_was_shown_is_touched(nas: Nas) -> None:
    """The four lists of the API against what is gone afterwards. Nothing is left out, however many there are."""
    for number in range(60):
        title, entry = nas.film(f"Film{number}", 2001)
        nas.file(f"{title}/.@__thumb/deep/{number}.jpg", 10)
        (nas.share / title / "Empty").mkdir()
        nas.torrent(entry)
        nas.radarr.add(f"Film{number}", nas.share / title, 2001)
    series(nas)
    nas.sonarr.add("Some Show", nas.share / "shows/Some Show", seasons=[{"seasonNumber": 1, "monitored": True}])
    nas.symlink("DL/sonarr/Some.Show.S01/some.show.s01e01.mkv", "shows/Some Show/Season 01/also.s01e01.mkv")
    nas.scan()
    films = [title for title in nas.titles() if title.startswith("movies/")]
    plan = nas.plan(*films, ("shows/Some Show", [1]), places=ALL)
    before, torrents = nas.tree(), set(nas.transmission.torrents)
    job = nas.carry_out(plan)
    assert (job["state"], job["errors"]) == ("done", [])

    lost = before.keys() - nas.tree().keys()
    folders = {path for path in lost if before[path][2] is None}
    assert folders == set(plan["folders"])
    assert lost - folders == {file["path"] for file in plan["files"]}
    assert (len(folders), len(lost - folders)) == (60 * 5 + 2, 60 * 5 + 6)
    assert {file["path"] for file in plan["files"] if file["symlink"]} == {
        str(nas.share / "shows/Some Show/Season 01/also.s01e01.mkv")
    }
    assert torrents - set(nas.transmission.torrents) == {torrent["hash"] for torrent in plan["torrents"]}
    assert len(plan["torrents"]) == 61
    told = {(action["app"], action["title"], action["action"]) for action in plan["arr"]}
    assert told == {("sonarr", "Some Show", "unmonitor")} | {("radarr", f"Film{n}", "remove") for n in range(60)}
    assert nas.radarr.titles == {}


def test_the_other_plans_are_dropped_when_a_job_starts(nas: Nas) -> None:
    titles = [nas.film("Heat", 1995)[0], nas.film("Ronin", 1998)[0]]
    nas.scan()
    first, second = (nas.plan(title) for title in titles)
    assert nas.carry_out(first)["state"] == "done"
    assert refused(nas, second["id"]).status == 409


# ---- Something changed after that, and only the last look before each file can tell ----


def swap(path: Path, size: int) -> None:
    """Another file with the same name."""
    new = path.with_name("new")
    with open(new, "wb") as file:
        file.truncate(size)
    os.replace(new, path)


@pytest.mark.parametrize("size", [5 * GB, 6 * GB])
def test_a_file_that_was_replaced_is_kept(nas: Nas, size: int) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", 5 * GB)
    nas.file("movies/Heat (1995)/poster.jpg", 1000)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    before = nas.tree()
    job = nas.carry_out(plan, lambda: swap(nas.share / "movies/Heat (1995)/heat.mkv", size))
    before[str(nas.share / "movies/Heat (1995)/heat.mkv")] = nas.tree()[str(nas.share / "movies/Heat (1995)/heat.mkv")]
    assert gone(before, nas) == {"movies/Heat (1995)/poster.jpg"}
    assert (job["state"], job["deleted_files"], job["freed_bytes"]) == ("partial", 1, 1000)
    assert len(job["errors"]) == 1
    assert "has changed since the plan was made" in job["errors"][0]


@pytest.mark.parametrize("change", ["the size", "only the time"])
def test_a_file_that_was_written_to_is_kept(nas: Nas, change: str) -> None:
    path = nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.scan()

    def write() -> None:
        if change == "the size":
            os.truncate(path, 2 * GB)
        else:
            os.utime(path, (5, 5))

    job = nas.carry_out(nas.plan("movies/Heat (1995)"), write)
    assert path.exists()
    assert (job["state"], job["deleted_files"]) == ("failed", 0)


def test_a_new_file_is_kept_with_its_folder(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    job = nas.carry_out(nas.plan(title), lambda: nas.file(f"{title}/notes.txt", 10))
    assert os.listdir(nas.share / title) == ["notes.txt"]
    assert job["state"] == "partial"
    assert "notes.txt" in job["errors"][0]


def test_a_file_that_is_gone_already(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    job = nas.carry_out(nas.plan(title), (nas.share / title / "poster.jpg").unlink)
    assert (job["state"], job["deleted_files"]) == ("partial", 1)
    assert not nas.exists(title)
    assert title not in nas.titles()


@pytest.mark.parametrize("level", ["movies/Heat (1995)", "movies/Heat (1995)/Extras"])
def test_a_folder_that_became_a_symlink_isnt_followed(nas: Nas, level: str) -> None:
    """The same files, with the same inodes, but somewhere else. Only not following the symlink saves them."""
    nas.file("movies/Heat (1995)/Extras/heat.mkv", GB)
    nas.scan()
    job = nas.carry_out(nas.plan("movies/Heat (1995)"), lambda: move_away(nas, level))
    assert (nas.share / "movies/Heat (1995)/Extras/heat.mkv").exists()
    assert (job["state"], job["deleted_files"]) == ("failed", 0)


@pytest.mark.parametrize("level", ["movies", "."])
def test_a_library_or_share_that_became_a_symlink_isnt_followed(nas: Nas, level: str) -> None:
    title, _ = nas.film()
    nas.scan()
    files = set(os.listdir(nas.share / title))
    job = nas.carry_out(nas.plan(title), lambda: move_away(nas, level))
    assert set(os.listdir(nas.share / title)) == files
    assert job["state"] == "failed"
    assert len(job["errors"]) == 1  # Not one for each file


def test_a_symlink_that_became_a_file_is_kept(nas: Nas) -> None:
    nas.file("precious/film.mkv", GB)
    link = nas.symlink("precious/film.mkv", "movies/Heat (1995)/film.mkv")
    nas.scan()

    def become_a_file() -> None:
        link.unlink()
        nas.file("movies/Heat (1995)/film.mkv", GB)

    assert nas.carry_out(nas.plan("movies/Heat (1995)"), become_a_file)["state"] == "failed"
    assert nas.exists("movies/Heat (1995)/film.mkv")


def test_the_share_disappears(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    files = {path.relative_to(nas.share) for path in nas.share.rglob("*")}
    job = nas.carry_out(plan, lambda: nas.share.rename(nas.folder / "elsewhere"))
    assert {path.relative_to(nas.folder / "elsewhere") for path in (nas.folder / "elsewhere").rglob("*")} == files
    assert (job["state"], job["deleted_files"]) == ("partial", 0)  # The torrent is gone


def test_a_library_that_leaves_an_empty_folder_behind_isnt_deleted(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is on a mount of its own, which goes away in the middle. What was in it is still on that disk."""
    for number in range(5):
        nas.file(f"kids/Film {number} (2000)/film.mkv", GB)
    nas.scan()
    plan = nas.plan(*nas.titles())
    real = executor.delete_file

    def delete(config: Any, planned: PlannedFile) -> None:
        real(config, planned)
        os.rename(nas.share / "kids", nas.folder / "away")
        os.mkdir(nas.share / "kids")

    monkeypatch.setattr(executor, "delete_file", delete)
    job = nas.carry_out(plan)
    assert (job["state"], job["deleted_files"], len(job["errors"])) == ("partial", 1, 1)
    assert len(nas.titles()) == 4
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert len(nas.titles()) == 4


def test_a_name_that_was_moved_isnt_counted_as_freed(nas: Nas) -> None:
    """The file is still there under a name that we don't know."""
    title, entry = nas.film(size=5 * GB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    job = nas.carry_out(plan, lambda: (nas.share / entry / "heat.mkv").rename(nas.share / "DL/renamed.mkv"))
    assert job["freed_bytes"] == 2500
    assert job["state"] == "partial"


def test_a_file_is_freed_by_whoever_takes_its_last_name(nas: Nas) -> None:
    title, entry = nas.film(size=5 * GB)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    used = nas.used()
    job = nas.carry_out(plan, (nas.share / entry / "heat.mkv").unlink)
    assert job["freed_bytes"] == used - nas.used() == 5 * GB + 2500


@pytest.mark.parametrize("place", ["library", "downloads"])
def test_a_file_stays_if_the_name_that_was_to_be_left_is_gone(nas: Nas, place: str) -> None:
    """The plan said that the other one stays. It is the last one now, and nobody agreed to lose the film."""
    title, entry = nas.film()
    nas.scan()
    names = [nas.share / title / "Heat (1995) Bluray-1080p.mkv", nas.share / entry / "heat.mkv"]
    mine, other = names if place == "library" else names[::-1]
    job = nas.carry_out(nas.plan(title, places=[place]), other.unlink)
    assert mine.exists()
    assert job["state"] == "partial"
    assert "the other names of the file are gone" in job["errors"][0]


def test_what_a_download_that_stays_leads_to_stays_too(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("movies/Heat (1995)/poster.jpg", 1000)
    nas.symlink("movies/Heat (1995)/heat.mkv", "DL/radarr/Heat.1995/heat.mkv")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"])
    job = nas.carry_out(plan, lambda: nas.transmission.add(nas.dl / "radarr", ["Heat.1995/heat.mkv"], GB))
    assert os.path.exists(nas.dl / "radarr/Heat.1995/heat.mkv")
    assert os.listdir(nas.share / "movies/Heat (1995)") == ["heat.mkv"]
    assert job["state"] == "partial"


def test_all_that_a_torrent_that_stays_reaches_stays_too(nas: Nas) -> None:
    """Its download is a symlink to a season in the library, where an episode is a symlink to another download."""
    nas.file("DL/radarr/Some.Show.S02E01/one.S02E01.mkv", GB)
    nas.symlink("DL/radarr/Some.Show.S02E01/one.S02E01.mkv", "shows/Some Show/Season 02/Some Show - S02E01.mkv")
    nas.file("shows/Some Show/Season 02/Some Show - S02E02.mkv", GB)
    nas.symlink("shows/Some Show/Season 02", "DL/sonarr/Back.To.It")
    files = [f"Back.To.It/Some Show - S02E0{number}.mkv" for number in (1, 2)]
    nas.transmission.keeps = {nas.transmission.add(nas.dl / "sonarr", files, 2 * GB)}
    nas.scan()
    plan = nas.plan("shows/Some Show", places=["library", "downloads"])
    job = run_without_waiting(nas, plan)
    assert all(os.path.exists(nas.dl / "sonarr" / file) for file in files)
    assert (job["state"], job["deleted_files"]) == ("failed", 0)


def test_no_symlink_is_left_dangling_when_it_is_stopped(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.file("DL/radarr/Heat.1995/heat.mkv", GB)
    nas.symlink("DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/heat.mkv")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"])
    real = executor.delete_file

    def delete(config: Any, planned: PlannedFile) -> None:
        real(config, planned)
        nas.state._stop.set()

    monkeypatch.setattr(executor, "delete_file", delete)
    nas.carry_out(plan)
    assert nas.exists("DL/radarr/Heat.1995/heat.mkv")
    assert not nas.exists("movies/Heat (1995)/heat.mkv")


@pytest.mark.parametrize("name", ["DL/Pack.2001", "movies/Pack (2001)"])
def test_symlinks_that_lead_to_each_other(nas: Nas, name: str) -> None:
    """Each leads to a folder with the next one in it. None of them can wait for all of the others."""
    place = "downloads" if name.startswith("DL") else "library"
    for part, leads_to in (("a", "b"), ("b", "c"), ("c", "a"), ("a", ".")):
        nas.file(f"{name}/{part}/{part}{leads_to}.mkv", GB)
        nas.symlink(f"{name}/{leads_to}", f"{name}/{part}/to {leads_to}")
    for number in (1, 2):
        nas.symlink(name, f"{name}/{number}")
    nas.scan()
    nas.delete(name, places=[place])
    assert not nas.exists(name)


def test_a_file_stays_if_the_symlink_to_it_couldnt_be_deleted(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.file("DL/radarr/Heat.1995/heat.mkv", GB)
    nas.symlink("DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/symlink.mkv")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["library", "downloads"])
    real: Callable[..., None] = os.unlink

    def unlink(path: Any, **more: Any) -> None:
        if path == "symlink.mkv":
            raise PermissionError(13, "Permission denied")
        real(path, **more)

    monkeypatch.setattr(executor.os, "unlink", unlink)
    nas.carry_out(plan)
    assert os.path.exists(nas.share / "movies/Heat (1995)/symlink.mkv")


# ---- Transmission ----


def test_transmission_goes_down_before_the_job(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    before = nas.tree()
    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "down", True))
    assert gone(before, nas) == {title, f"{title}/Heat (1995) Bluray-1080p.mkv", f"{title}/poster.jpg"}
    assert job["state"] == "partial"
    assert steps(job) == {"torrents": "failed", "downloads": "skipped", "library": "done"}
    assert job["freed_bytes"] == 2000


def test_a_download_without_a_torrent_stays_if_transmission_cant_be_asked(nas: Nas) -> None:
    """It had no torrent when the plan was made, but it may have got one."""
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title, places=["downloads"])
    before = nas.tree()
    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "down", True))
    assert gone(before, nas) == set()
    assert (job["state"], steps(job)) == ("failed", {"downloads": "skipped"})


def test_the_library_alone_doesnt_need_transmission(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    nas.transmission.down = True
    nas.delete(title, places=["library"])


@pytest.mark.parametrize("after", ["torrent-remove", "torrent-get"])
def test_transmission_goes_down_in_the_middle(nas: Nas, after: str) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["downloads"])

    def fail(method: str) -> None:
        nas.transmission.down = method == after

    before = nas.tree()
    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "before", fail))
    assert gone(before, nas) == set()
    assert job["errors"]
    assert job["deleted_files"] == 0


@pytest.mark.parametrize("when", ["before the first torrent", "right after it is told to remove them"])
def test_transmission_is_restarted_during_the_job(nas: Nas, when: str) -> None:
    """Right after a start it answers, but hasn't loaded its torrents. Then those that it kept seem to be removed."""
    title, entry = nas.film()
    _, other = nas.film("Ronin", 1998)
    hash_ = nas.torrent(entry)
    nas.torrent(other)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    had = dict(nas.transmission.torrents)

    def restart(method: str) -> None:
        if method == ("torrent-remove" if when.startswith("right after") else "torrent-get"):
            nas.transmission.torrents = {}

    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "before", restart))
    nas.transmission.torrents = had
    assert hash_ in had
    assert nas.exists(f"{entry}/heat.mkv")
    assert nas.exists(f"{entry}/release.nfo")
    assert steps(job)["torrents"] == "failed"
    assert (job["state"], job["removed_torrents"]) == ("partial", 0)
    assert "none of the torrents that it had" in job["errors"][0]


def test_transmission_is_restarted_between_two_downloads(nas: Nas) -> None:
    """Somebody has added the second one to it in the meantime, but it doesn't say so yet."""
    for number in range(2):
        nas.file(f"DL/radarr/Film{number}.2001.1080p/film.mkv", GB)
    _, other = nas.film()
    nas.torrent(other)
    nas.scan()
    plan = nas.plan(*[path for path in nas.titles() if "Film" in path], places=["downloads"])
    asked = 0

    def restart(method: str) -> None:
        nonlocal asked
        asked += method == "session-get"
        if asked == 2:
            nas.transmission.torrents = {}

    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "before", restart))
    assert (job["state"], job["deleted_files"]) == ("partial", 1)


def test_a_plan_with_every_torrent_there_is(nas: Nas) -> None:
    """Nothing is left that could tell a restart from torrents that are gone."""
    title, entry = nas.film()
    nas.torrent(entry)
    nas.scan()
    nas.delete(title, places=["library", "downloads"])
    assert nas.transmission.torrents == {}


def test_a_torrent_that_stays_keeps_its_files(nas: Nas) -> None:
    title, entry = nas.film()
    _, other = nas.film("Ronin", 1998)
    stays, goes = nas.torrent(entry), nas.torrent(other)
    nas.transmission.keeps = {stays}
    nas.scan()
    plan = nas.plan(title, "movies/Ronin (1998)", places=["downloads"])
    nas.state.refresh_torrents()
    job = run_without_waiting(nas, plan)
    assert nas.exists(f"{entry}/heat.mkv")
    assert not nas.exists(other)
    assert goes not in nas.transmission.torrents
    assert (job["state"], job["removed_torrents"]) == ("partial", 1)


def run_without_waiting(nas: Nas, plan: dict[str, Any], before_job: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Transmission gets fifteen seconds to let go of its torrents. That is too long for a test."""
    real = executor.time.monotonic
    calls = iter(range(0, 10_000, 100))
    executor.time.monotonic = lambda: float(next(calls))
    try:
        return nas.carry_out(plan, before_job)
    finally:
        executor.time.monotonic = real


def test_a_torrent_through_a_symlink_that_was_added_after_the_plan(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.symlink("movies", "DL/library")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    job = nas.carry_out(plan, lambda: nas.transmission.add(nas.dl, ["library/Heat (1995)/heat.mkv"], GB))
    assert nas.exists("movies/Heat (1995)/heat.mkv")
    assert job["state"] == "failed"


ODD_FOLDERS = ["DL/radarr", "DL//radarr", "DL/./radarr", "DL/sonarr/../radarr", "DL/radarr/", "DL/films"]


@pytest.mark.parametrize("folder", ODD_FOLDERS)
def test_a_torrent_that_was_added_after_the_plan(nas: Nas, folder: str) -> None:
    """Somebody cross-seeds the same files. They must not disappear under it."""
    title, entry = nas.film()
    nas.symlink("DL/radarr", "DL/films")
    nas.torrent(entry)
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    job = nas.carry_out(plan, lambda: nas.torrent(entry, downloadDir=f"{nas.share}/{folder}"))
    assert nas.exists(f"{entry}/heat.mkv")
    assert not nas.exists(title)
    assert job["state"] == "partial"
    assert len(nas.transmission.torrents) == 1


@pytest.mark.parametrize("theirs", ["film.mkv", "film.mkv.part"])
def test_a_torrent_with_a_part_file_that_was_added_after_the_plan(nas: Nas, theirs: str) -> None:
    """The name can be the real one. But Transmission adds it to a file that it hasn't finished, and doesn't say so."""
    nas.file("DL/radarr/film.mkv.part", GB)
    nas.scan()
    plan = nas.plan("DL/radarr/film.mkv.part", places=["downloads"])
    nas.carry_out(plan, lambda: nas.transmission.add(nas.dl / "radarr", [theirs], GB, percentDone=0.5))
    assert nas.exists("DL/radarr/film.mkv.part")


def test_a_torrent_that_is_added_during_the_job(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """Transmission is asked before each download, and not only once."""
    for number in range(3):
        nas.file(f"DL/radarr/Film{number}.2001.1080p/film.mkv", GB)
    nas.scan()
    plan = nas.plan(*nas.titles(), places=["downloads"])
    real = executor.delete_file

    def delete(config: Any, planned: PlannedFile) -> None:
        real(config, planned)
        if "Film0" in planned.record.path:
            nas.torrent("DL/radarr/Film2.2001.1080p")

    monkeypatch.setattr(executor, "delete_file", delete)
    job = nas.carry_out(plan)
    assert nas.exists("DL/radarr/Film2.2001.1080p/film.mkv")
    assert (job["state"], job["deleted_files"]) == ("partial", 2)


def test_a_forced_symlink_stays_if_the_download_stays(nas: Nas) -> None:
    nas.file("DL/radarr/Heat.1995/heat.mkv", GB)
    nas.symlink("DL/radarr/Heat.1995/heat.mkv", "movies/Heat (1995)/Heat.mkv")
    nas.torrent("DL/radarr/Heat.1995")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", places=["downloads"])
    before = nas.tree()
    job = nas.carry_out(plan, lambda: setattr(nas.transmission, "down", True))
    assert gone(before, nas) == set()
    assert job["state"] == "failed"


def test_torrents_that_seed_from_the_library_go_first(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    for _ in range(2):  # Cross-seeded
        nas.torrent("movies/Heat (1995)")
    nas.scan()
    nas.delete("movies/Heat (1995)", places=["library"])
    assert nas.transmission.torrents == {}


@pytest.mark.parametrize("how", ["down", "one stays", "a new one"])
def test_files_under_a_live_torrent_in_the_library_stay(nas: Nas, how: str) -> None:
    nas.file("movies/Heat (1995)/heat.mkv", GB)
    nas.file("movies/Ronin (1998)/ronin.mkv", GB)
    first = nas.torrent("movies/Heat (1995)")
    nas.torrent("movies/Heat (1995)")
    nas.scan()
    plan = nas.plan("movies/Heat (1995)", "movies/Ronin (1998)")

    def change() -> None:
        if how == "down":
            nas.transmission.down = True
        elif how == "one stays":
            nas.transmission.keeps = {first}
        else:
            nas.torrent("movies/Heat (1995)")

    job = run_without_waiting(nas, plan, change)
    assert nas.exists("movies/Heat (1995)/heat.mkv")
    assert not nas.exists("movies/Ronin (1998)")  # Nothing seeds this one
    assert job["state"] == "partial"


def test_a_shared_torrent_in_the_library(nas: Nas) -> None:
    for season in (1, 2):
        nas.file(f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv", GB)
    nas.torrent("shows/Some Show")
    nas.scan()
    nas.delete(("shows/Some Show", [1]), places=["library"], shared=True)
    assert nas.exists("shows/Some Show/Season 02/Some Show - S02E01.mkv")
    assert nas.transmission.torrents == {}


@pytest.mark.parametrize("stays", [0, 1, 2])
def test_one_of_several_cross_seeds_that_stays_keeps_the_download(nas: Nas, stays: int) -> None:
    title, entry = nas.film()
    nas.link(f"{entry}/heat.mkv", "DL/cross/Heat.Other/heat.mkv")
    hashes = [nas.torrent(entry), nas.torrent(entry), nas.torrent("DL/cross/Heat.Other")]
    nas.transmission.keeps = {hashes[stays]}
    nas.scan()
    run_without_waiting(nas, nas.plan(title, places=["library", "downloads"]))
    assert not nas.exists(title)
    assert nas.exists(f"{entry}/heat.mkv") == (stays != 2)
    assert nas.exists("DL/cross/Heat.Other/heat.mkv") == (stays == 2)


# ---- Radarr, Sonarr and Plex ----


def test_nothing_is_deleted_if_radarr_fails(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.scan()
    plan = nas.plan(title, places=ALL)
    nas.radarr.down = True
    before = nas.tree()
    job = nas.carry_out(plan)
    assert gone(before, nas) == set()
    assert len(nas.transmission.torrents) == 1
    assert job["state"] == "failed"
    assert steps(job) == {"arr": "failed", "torrents": "skipped", "downloads": "skipped", "library": "skipped"}


@pytest.mark.parametrize("done", [0, 1])
def test_a_stop_between_two_titles_in_radarr(nas: Nas, done: int) -> None:
    """An exclusion in Radarr is for good, so what hasn't been done yet isn't."""
    titles = [nas.film("Heat", 1995)[0], nas.film("Ronin", 1998)[0]]
    for title in titles:
        nas.radarr.add(title, nas.share / title)
    real = nas.radarr.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            nas.state._stop.set()
        return real(request)

    nas.radarr.handle = handle  # type: ignore[method-assign]
    nas.scan()
    plan = nas.plan(*titles, places=ALL)
    before = nas.tree()
    job = nas.carry_out(plan, nas.state._stop.set if done == 0 else None)
    assert len(nas.radarr.titles) == 2 - done
    assert gone(before, nas) == set()
    assert (job["state"], steps(job)["arr"]) == ("partial" if done else "failed", "failed")
    assert "was stopped" in job["errors"][0]


def test_radarr_has_given_the_id_to_another_film(nas: Nas) -> None:
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.scan()
    plan = nas.plan(title, places=["library", "arr"])
    nas.radarr.titles[1]["path"] = "/movies/Another"
    job = nas.carry_out(plan)
    assert (job["state"], len(nas.radarr.titles)) == ("failed", 1)
    assert nas.exists(title)


def test_plex_fails_at_the_end(nas: Nas) -> None:
    title, _ = nas.film()
    nas.plex.section("1", "movie", "/plex/movies")
    nas.scan()
    plan = nas.plan(title)
    nas.plex.down = True
    job = nas.carry_out(plan)
    assert not nas.exists(title)
    assert steps(job) == {"library": "done", "plex": "failed"}
    assert job["state"] == "done"
    assert "The files are deleted" in job["errors"][0]


# ---- Plans are used once ----


def refused(nas: Nas, plan_id: str) -> Problem:
    before = nas.tree()
    with pytest.raises(Problem) as problem:
        nas.state.start_delete(plan_id)
    assert nas.tree() == before
    return problem.value


def test_deleting_is_off_by_default(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.configure(allow_delete=False)
    nas.scan()
    assert refused(nas, nas.plan(title, places=ALL)["id"]).status == 403
    assert len(nas.transmission.torrents) == 1


def test_a_plan_works_once(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title)
    nas.carry_out(plan)
    problem = refused(nas, plan["id"])
    # The page makes a new one by itself, so it only says what happened
    assert (problem.status, str(problem)) == (409, "This plan has been used or is too old.")
    assert refused(nas, "unknown").status == 409


def test_a_plan_expires(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    from cleanout import state

    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title)
    later = state.time.time() + 601
    monkeypatch.setattr(state.time, "time", lambda: later)
    assert refused(nas, plan["id"]).status == 409


def test_a_plan_with_blockers_cant_be_used(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    nas.transmission.down = True
    plan = nas.plan(title, places=["library", "downloads"])
    nas.transmission.down = False
    assert refused(nas, plan["id"]).status == 409


def test_one_job_at_a_time(nas: Nas) -> None:
    titles = [nas.film("Heat", 1995)[0], nas.film("Ronin", 1998)[0]]
    nas.torrent("DL/radarr/Heat.1995.1080p.BluRay.x264-GRP")
    nas.scan()
    first = nas.plan(titles[0], places=["downloads"])
    problems: dict[str, str] = {}

    def meanwhile(method: str) -> None:
        """Both while the plan is made again and while the job runs."""
        if method not in ("session-get", "torrent-remove"):
            return
        nas.transmission.before = lambda method: None
        second = nas.plan(titles[1], places=["downloads"])
        with pytest.raises(Problem) as problem:
            nas.state.start_delete(second["id"])
        problems[method] = str(problem.value)
        nas.transmission.before = meanwhile

    nas.transmission.before = meanwhile
    assert nas.carry_out(first)["state"] == "done"
    nas.transmission.before = lambda method: None
    assert problems.keys() == {"session-get", "torrent-remove"}
    assert all("Another delete is still running" in problem for problem in problems.values())
    assert nas.carry_out(nas.plan(titles[1], places=["downloads"]))["state"] == "done"


def test_nothing_is_deleted_without_a_history(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title)
    (nas.data / "history.jsonl").mkdir()
    assert refused(nas, plan["id"]).status == 500


def test_the_history(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    nas.delete(title)
    lines = [json.loads(line) for line in (nas.data / "history.jsonl").read_text().splitlines()]
    assert [line["state"] for line in lines] == ["running", "done"]
    assert sorted(lines[1]["deleted_paths"]) == [
        str(nas.share / title / "Heat (1995) Bluray-1080p.mkv"),
        str(nas.share / title / "poster.jpg"),
    ]
    [job] = nas.state.history_view()["jobs"]
    assert (job["titles"], job["places"], job["state"]) == (["Heat (1995)"], ["library"], "done")


def test_stopping_in_the_middle(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(5):
        nas.file(f"movies/Heat (1995)/{number}.mkv", GB)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    real = executor.delete_file

    def stop_after_two(config: Any, planned: PlannedFile) -> None:
        real(config, planned)
        if planned.record.path.endswith("1.mkv"):
            nas.state._stop.set()

    monkeypatch.setattr(executor, "delete_file", stop_after_two)
    job = nas.carry_out(plan)
    assert sorted(os.listdir(nas.share / "movies/Heat (1995)")) == ["2.mkv", "3.mkv", "4.mkv"]
    assert (job["state"], job["deleted_files"], job["freed_bytes"]) == ("partial", 2, 2 * GB)
    assert nas.title("movies/Heat (1995)")["size"] == 3 * GB


def test_one_file_that_fails_doesnt_stop_the_rest(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(4):
        nas.file(f"movies/Heat (1995)/{number}.mkv", GB)
    nas.scan()
    plan = nas.plan("movies/Heat (1995)")
    real: Callable[..., None] = os.unlink

    def unlink(path: Any, **more: Any) -> None:
        if path == "1.mkv":
            raise PermissionError(13, "Permission denied")
        real(path, **more)

    monkeypatch.setattr(executor.os, "unlink", unlink)
    job = nas.carry_out(plan)
    assert os.listdir(nas.share / "movies/Heat (1995)") == ["1.mkv"]
    assert (job["state"], job["deleted_files"], job["freed_bytes"]) == ("partial", 3, 3 * GB)
    assert len(job["errors"]) == 1


# ---- The last line of defence ----


def planned(path: Path) -> PlannedFile:
    status = path.lstat()
    target = os.path.realpath(path) if path.is_symlink() else None
    numbers = (status.st_dev, status.st_ino, status.st_size, status.st_nlink, status.st_mtime)
    return PlannedFile(FileRecord(str(path), "", *numbers, target), "library", True, frozenset(), None)


def test_files_outside_the_folders_cant_be_deleted(nas: Nas) -> None:
    """Even if a plan is wrong."""
    outside = nas.file("backup/film.mkv", GB)
    excluded = nas.file("DL/excluded/Book/book.epub", 100)
    nas.symlink("backup", "movies/link")
    nas.file("movies-old/film.mkv", GB)  # Begins like one of them
    for path in (
        outside,
        excluded,
        nas.share / "movies/link/film.mkv",
        nas.share / "movies/../backup/film.mkv",
        nas.share / "movies/./../backup/film.mkv",
        nas.share / "movies-old/film.mkv",
    ):
        with pytest.raises((Refused, NotADirectoryError)):
            delete_file(nas.config, planned(path))
        assert path.exists()


def test_folders_outside_the_folders_cant_be_deleted(nas: Nas) -> None:
    (nas.share / "backup/empty").mkdir(parents=True)
    (nas.share / "DL/excluded/empty").mkdir(parents=True)
    nas.symlink("backup", "movies/link")
    tricks = ("movies/link/empty", "movies/../backup/empty", "DL/excluded/empty")
    for path in ("backup/empty", "movies", "DL", ".", *tricks):
        with pytest.raises((Refused, NotADirectoryError)):
            delete_folder(nas.config, f"{nas.share}/{path}")
    assert nas.exists("backup/empty")
    assert nas.exists("movies")
    assert nas.exists("DL/excluded/empty")


def test_folders_with_something_in_them_cant_be_deleted(nas: Nas) -> None:
    nas.file("movies/Heat (1995)/heat.mkv")
    with pytest.raises(OSError, match="not empty"):
        delete_folder(nas.config, str(nas.share / "movies/Heat (1995)"))


def test_a_symlink_isnt_deleted_as_a_folder(nas: Nas) -> None:
    (nas.share / "backup").mkdir()
    nas.symlink("backup", "movies/link")
    with pytest.raises(NotADirectoryError):
        delete_folder(nas.config, str(nas.share / "movies/link"))


def test_a_folder_that_isnt_there(nas: Nas) -> None:
    shutil.rmtree(nas.share / "movies")
    with pytest.raises(RootAway), open_folder(nas.config, str(nas.share / "movies/Heat (1995)")):
        pass


def test_handles_are_closed(nas: Nas) -> None:
    nas.file("movies/a/b/c.mkv")
    before = len(os.listdir("/proc/self/fd"))
    for folder in ("movies/a/b", "movies/a/missing"):
        for _ in range(5):
            try:
                with open_folder(nas.config, str(nas.share / folder)):
                    pass
            except FileNotFoundError:
                pass
    assert len(os.listdir("/proc/self/fd")) == before
