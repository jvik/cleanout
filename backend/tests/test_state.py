"""Scanning, keeping results, and telling the page when something has changed."""

import json
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cleanout import config, scanner, state
from cleanout.config import parse
from cleanout.scanner import Listing, ScanError
from cleanout.state import Clients, State

from .conftest import GB, Nas


def restarted(nas: Nas) -> State:
    """A new process with the same data folder, before it has read anything."""
    fresh = State(nas.config, str(nas.data), nas.clients)
    fresh.load_cache()
    return fresh


def wait_until(check: Any) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline, "It took too long"
        time.sleep(0.01)


# ---- Scanning ----


def test_folders_on_several_mounts(tmp_path: Path) -> None:
    """Nothing is on a share, and the folders have nothing in common."""
    for folder in ("a/films/Heat (1995)", "b/series", "c/dl", "data"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "a/films/Heat (1995)/heat.mkv").write_bytes(b"x")
    libraries = [
        {"name": "Films", "kind": "movie", "path": str(tmp_path / "a/films")},
        {"name": "Series", "kind": "tv", "path": str(tmp_path / "b/series")},
    ]
    config = parse({"libraries": libraries, "downloads": [{"path": str(tmp_path / "c/dl")}]}, {})
    app = State(config, str(tmp_path / "data"), Clients())
    app.refresh_files()
    titles = json.loads(app.titles_json())
    assert titles["libraries"] == [
        {"id": "films", "name": "Films", "kind": "movie"},
        {"id": "series", "name": "Series", "kind": "tv"},
    ]
    assert [title["name"] for title in titles["titles"]] == ["Heat"]
    status = app.status_view()
    assert {source["state"] for source in status["sources"].values()} == {"off"}
    assert sum(disk["total"] for disk in status["disks"]) > 0


def test_symlinked_folders_arent_followed(nas: Nas) -> None:
    nas.file("elsewhere/secret.mkv", GB)
    nas.symlink("elsewhere", "movies/link")
    nas.symlink("movies", "movies/loop")
    records = scanner.scan(nas.config, Listing(), lambda count: None).files
    assert {Path(record.path).name for record in records} == {"link", "loop"}


def test_an_empty_folder_is_fine_the_first_time(nas: Nas) -> None:
    nas.scan()
    assert nas.titles() == {}


@pytest.mark.parametrize("how", ["missing", "empty", "only ignored", "a file"])
def test_the_share_goes_away(nas: Nas, how: str) -> None:
    title = "movies/Heat (1995)"  # Nothing else has files, so nothing else can tell if the share is there
    nas.file(f"{title}/heat.mkv", GB)
    nas.scan()
    finished_at = nas.state.scan.finished_at
    shutil.rmtree(nas.share / "movies")
    if how == "a file":
        (nas.share / "movies").write_text("")
    elif how != "missing":
        (nas.share / "movies").mkdir()
    if how == "only ignored":
        nas.file("movies/@Recycle/old.mkv")
    nas.state.refresh_files()
    assert "Movies" in nas.state.status_view()["scan"]["error"]
    assert nas.state.scan.finished_at == finished_at
    assert title in nas.titles()

    # It is the same after a restart
    again = restarted(nas)
    again.refresh_files()
    assert again.scan.error
    assert len(json.loads(again.titles_json())["titles"]) == 1


@pytest.mark.parametrize("left", ["nothing", "an ignored folder", "empty folders"])
@pytest.mark.parametrize("is_mounted_again", [False, True])
def test_a_library_that_somebody_emptied(nas: Nas, left: str, is_mounted_again: bool) -> None:
    """The downloads are on the same device and have files, so the share is there."""
    _, entry = nas.film()
    nas.scan()
    if is_mounted_again:  # All of it had another number before
        nas.was_on_another_device("movies", "DL")
    shutil.rmtree(nas.share / "movies/Heat (1995)")
    if left == "an ignored folder":
        nas.file("movies/@Recycle/old.mkv")
    elif left == "empty folders":
        (nas.share / "movies/Heat (1995)").mkdir()
    nas.state.refresh_files()
    assert nas.state.scan.error is None
    assert list(nas.titles()) == [entry]
    nas.delete(entry, places=["downloads"])


@pytest.mark.parametrize("before", ["same device", "another device"])
@pytest.mark.parametrize("now", ["same device", "another device"])
def test_an_empty_folder_is_only_believed_on_the_same_device(
    nas: Nas, monkeypatch: pytest.MonkeyPatch, before: str, now: str
) -> None:
    """A mount below the share was on another device, and is on that of the share when it is away."""
    title, _ = nas.film()
    nas.scan()
    if before == "another device":
        nas.was_on_another_device("movies")
    shutil.rmtree(nas.share / title)
    real, movies = os.lstat, str(nas.share / "movies")

    def lstat(path: Any, **more: Any) -> Any:
        status = real(path, **more)
        if path != movies or now == "same device":
            return status
        return SimpleNamespace(st_mode=status.st_mode, st_dev=status.st_dev + 1, st_ino=status.st_ino)

    monkeypatch.setattr(scanner.os, "lstat", lstat)
    nas.state.refresh_files()
    is_believed = before == now == "same device"
    assert (nas.state.scan.error is None) == is_believed
    assert (title in nas.titles()) != is_believed


def test_an_empty_folder_that_had_files_on_two_devices_isnt_believed(nas: Nas) -> None:
    """One of them can be a mount in the library that is away."""
    title, _ = nas.film()
    nas.scan()
    nas.was_on_another_device(f"{title}/poster.jpg")
    shutil.rmtree(nas.share / title)
    nas.state.refresh_files()
    assert nas.state.scan.error


@pytest.mark.parametrize("is_restarted", [False, True])
def test_another_empty_folder_on_the_same_device_isnt_believed(nas: Nas, is_restarted: bool) -> None:
    """A volume on the NAS that is locked leaves an empty folder behind, on the device that the others are on."""
    title, _ = nas.film()
    nas.scan()
    os.rename(nas.share / "movies", nas.folder / "locked")
    os.mkdir(nas.share / "movies")
    if is_restarted:
        nas._state = None
        nas.state.load_cache()
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert title in nas.titles()


def test_a_cache_that_doesnt_say_which_folders_it_was(nas: Nas) -> None:
    """From before that was written down. It is used as before, but an empty folder isn't believed."""
    title, _ = nas.film()
    nas.scan()
    cache = nas.data / "cache.json"
    old = json.loads(cache.read_text())
    del old["roots"]
    cache.write_text(json.dumps(old))
    nas._state = None
    nas.state.load_cache()
    assert title in nas.titles()
    shutil.rmtree(nas.share / title)
    nas.state.refresh_files()
    assert nas.state.scan.error
    nas.film("Ronin", 1998)
    nas.state.refresh_files()
    assert nas.state.scan.error is None


@pytest.mark.parametrize("what", ["another download", "the same one again"])
def test_new_files_on_the_local_disk_dont_prove_that_the_share_is_there(nas: Nas, what: str) -> None:
    """A download client goes on while the share is away, and writes to the folders below its mount point."""
    title, _ = nas.film()
    nas.scan()
    files = {file["path"]: file["size"] for file in nas.detail(title)["files"] if "/DL/" in file["path"]}
    nas.share.rename(nas.folder / "away")
    for folder in ("movies", "kids", "shows", "courses", "DL"):
        (nas.share / folder).mkdir(parents=True)
    if what == "another download":
        nas.file("DL/radarr/Ronin.1998.1080p/ronin.mkv", GB)
    else:
        for path, size in files.items():
            nas.file(os.path.relpath(path, nas.share), size)
    assert nas.exists("DL/radarr")
    assert nas.plan(title, places=["library", "downloads"])["blockers"]
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert nas.title(title)["location"] == "linked"


def test_folders_that_are_all_empty_arent_believed(nas: Nas) -> None:
    title, entry = nas.film()
    nas.scan()
    shutil.rmtree(nas.share / title)
    shutil.rmtree(nas.share / entry)  # The folder around it is still there
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert title in nas.titles()


def test_the_share_comes_back(nas: Nas) -> None:
    nas.film()
    nas.scan()
    nas.share.rename(nas.folder / "away")
    nas.state.refresh_files()
    (nas.folder / "away").rename(nas.share)
    nas.state.refresh_files()
    assert nas.state.scan.error is None


@pytest.mark.parametrize(
    "error",
    [OSError(5, "Input/output error"), OSError(110, "Connection timed out"), PermissionError(13, "Permission denied")],
)
@pytest.mark.parametrize("call", ["scandir", "stat of a symlink's target"])
def test_one_call_that_fails_gives_no_half_result(
    nas: Nas, monkeypatch: pytest.MonkeyPatch, call: str, error: OSError
) -> None:
    title, _ = nas.film()
    nas.file("elsewhere/extra.mkv")
    nas.symlink("elsewhere/extra.mkv", "movies/Ronin (1998)/extra.mkv")
    nas.scan()
    (nas.share / title / "poster.jpg").unlink()
    name, victim = ("scandir", "/Ronin (1998)") if call == "scandir" else ("stat", "/elsewhere/extra.mkv")
    real = getattr(os, name)

    def fail(path: Any, **more: Any) -> Any:
        if str(path).endswith(victim):
            raise error
        return real(path, **more)

    monkeypatch.setattr(scanner.os, name, fail)
    if call != "scandir" and isinstance(error, PermissionError):
        # Somewhere that isn't ours to look at, which is no reason to stop
        [record] = [r for r in scanner.scan(nas.config, Listing(), lambda count: None).files if r.target]
        assert record.broken is False
        return
    with pytest.raises(ScanError, match=str(error.strerror) if error.errno != 13 else "no permission"):
        scanner.scan(nas.config, Listing(), lambda count: None)
    before = nas.titles()
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert nas.titles() == before
    assert len(before) == 2


def test_a_folder_that_vanishes_during_the_scan_is_no_problem(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.film()
    gone = nas.file("movies/Ronin (1998)/ronin.mkv").parent
    real = os.scandir

    def scandir(path: str) -> Any:
        if path == str(gone) and gone.exists():
            shutil.rmtree(gone)
        return real(path)

    monkeypatch.setattr(scanner.os, "scandir", scandir)
    records = scanner.scan(nas.config, Listing(), lambda count: None).files
    assert len(records) == 4


@pytest.mark.parametrize("what", ["the whole share", "one library", "another one in its place"])
def test_a_share_that_goes_away_in_the_middle_gives_no_half_result(
    nas: Nas, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    """Its mount point stays as a folder that is often empty, and all that is left to read seems to be gone."""
    for number in range(5):
        nas.file(f"movies/Film {number} (2000)/film.mkv", GB)
        nas.file(f"kids/Film {number} (2000)/film.mkv", GB)
    nas.file("movies/Loose (2001).mkv", GB)  # Seen before it happens, so the library doesn't look empty
    nas.scan()
    real = scanner._walk
    folders = [root.path for root in nas.config.roots] if what == "the whole share" else [str(nas.share / "movies")]

    def walk(config: Any, tops: Any, progress: Any = lambda count: None, also_ignored: bool = False) -> Any:
        calls = 0

        def look(count: int) -> None:
            nonlocal calls
            calls += 1
            if calls == len(tops):  # The first level has been read
                for number, folder in enumerate(folders):
                    os.rename(folder, nas.folder / f"away{number}")
                    os.mkdir(folder)
                    if what == "another one in its place":
                        Path(folder, "something.mkv").touch()
            progress(count)

        return real(config, tops, look, also_ignored)

    monkeypatch.setattr(scanner, "_walk", walk)
    nas.state.refresh_files()
    assert nas.state.scan.error
    assert len(nas.titles()) == 11


def test_something_is_mounted_in_two_places_after_the_start(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.film()
    nas.scan()
    real = os.stat
    other = {str(nas.share / "kids"): str(nas.share / "movies")}
    monkeypatch.setattr(config.os, "stat", lambda path, **more: real(other.get(path, path), **more))
    nas.state.refresh_files()
    assert "are the same folder" in str(nas.state.scan.error)


def test_a_library_that_is_a_folder_inside_another_one(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """As a volume in Docker, it has a path that doesn't show it. Each file would seem to have two names."""
    nas.file("movies/Kids/Heat (1995)/heat.mkv", GB)
    real = os.lstat
    other = {str(nas.share / "kids"): str(nas.share / "movies/Kids")}
    monkeypatch.setattr(scanner.os, "lstat", lambda path, **more: real(other.get(path, path), **more))
    nas.state.refresh_files()
    assert "is the same folder as" in str(nas.state.scan.error)
    assert "movies/Kids" in str(nas.state.scan.error)
    assert nas.titles() == {}


def test_a_folder_inside_another_one_is_listed_once(nas: Nas) -> None:
    nas.file("DL/Pack/Inner/film.mkv", GB)
    nas.file("DL/Pack/other.mkv", GB)
    tops = [str(nas.dl / "Pack/Inner"), str(nas.dl / "Pack"), str(nas.dl / "Pack/other.mkv")]
    listing = scanner.list_again(nas.config, tops, set())
    assert sorted(Path(record.path).name for record in listing.files) == ["film.mkv", "other.mkv"]


def test_every_symlink_on_the_way_is_known(nas: Nas) -> None:
    nas.file("elsewhere/real/film.mkv", GB)
    first = nas.symlink("elsewhere/real", "kids/folder")
    second = nas.symlink("kids/folder/film.mkv", "movies/second.mkv")
    nas.symlink("movies/second.mkv", "courses/Course/third.mkv")
    found = {Path(r.path).name: r for r in scanner.scan(nas.config, Listing(), lambda count: None).files}
    assert set(found["third.mkv"].via) == {str(second), str(first)}
    assert found["second.mkv"].via == (str(first),)
    assert found["folder"].via == ()
    assert found["third.mkv"].target == str(nas.share / "elsewhere/real/film.mkv")


def test_a_failed_scan_is_tried_again_soon(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.film()
    nas.scan()
    monkeypatch.setattr(state, "RETRY_SCAN_SECONDS", 0.05)
    nas.share.rename(nas.folder / "away")
    nas.state.start()
    try:
        wait_until(lambda: nas.state.scan.error)
        (nas.folder / "away").rename(nas.share)
        wait_until(lambda: nas.state.scan.error is None)
    finally:
        nas.state.stop()


def test_progress(nas: Nas) -> None:
    nas.film()
    seen: list[int] = []
    scanner.scan(nas.config, Listing(), seen.append)
    assert seen[-1] == 4
    assert seen == sorted(seen)


# ---- Keeping it ----


def test_everything_is_there_after_a_restart(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", 1, f"/plex/{title}/Heat (1995) Bluray-1080p.mkv", viewCount=1, lastViewedAt=5)
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.radarr.imported(1, "a" * 40)
    os.mkdir(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)")
    Path(os.fsdecode(os.fsencode(nas.share / "movies") + b"/Bj\xf8rn (1999)/film.mkv")).write_bytes(b"x")
    nas.symlink(f"{entry}/heat.mkv", f"{title}/symlink.mkv")
    nas.scan()
    again = restarted(nas)
    assert json.loads(again.titles_json())["titles"] == json.loads(nas.state.titles_json())["titles"]
    id_ = nas.title(title)["id"]
    assert again.detail(id_) == nas.state.detail(id_)
    assert again.arr["radarr"] == nas.state.arr["radarr"]
    assert again.status_view()["scan"]["finished_at"]
    assert again.status_view()["sources"]["plex"]["updated_at"]


def test_another_configuration_doesnt_use_the_old_result(nas: Nas) -> None:
    nas.film()
    nas.scan()
    nas.config = nas.make_config(downloads=[])
    assert json.loads(restarted(nas).titles_json())["titles"] == []


def test_an_older_cache_leads_to_the_whole_history_being_read_again(nas: Nas) -> None:
    """Version 2 had no indexers, and only new history is read after the first time."""
    title, entry = nas.film()
    nas.radarr.grabbed(nas.radarr.add("Heat", nas.share / title), nas.torrent(entry), "Some Indexer (Prowlarr)")
    nas.scan()
    cache = nas.data / "cache.json"
    old = json.loads(cache.read_text())
    assert (old["version"], old["arr"]["radarr"]["last_history_date"][:4]) == (3, "2026")
    old["version"] = 2
    for app in old["arr"].values():
        del app["indexers"]
    cache.write_text(json.dumps(old))
    nas._state = None
    nas.state.load_cache()
    nas.scan()
    assert nas.title(title)["torrents"][0]["indexer"] == "Some Indexer"


def test_a_cache_from_before_something_was_linked(nas: Nas) -> None:
    """After a restart, a plan can be made before the first scan is done. Another film uses the download since then."""
    nas.file("DL/radarr/Two.Films/one.mkv", GB)
    nas.file("DL/radarr/Two.Films/two.mkv", GB)
    nas.link("DL/radarr/Two.Films/one.mkv", "movies/One (2001)/one.mkv")
    nas.scan()
    nas.link("DL/radarr/Two.Films/two.mkv", "movies/Two (2002)/two.mkv")
    nas._state = None
    nas.state.load_cache()
    before = nas.tree()
    job = nas.carry_out(nas.plan("movies/One (2001)", places=["library", "downloads"]))
    assert job["state"] == "refused"
    assert nas.tree() == before
    assert nas.plan("movies/One (2001)", places=["library", "downloads"])["shared"]


@pytest.mark.parametrize("content", ["", "{}", "[]", '{"version": 1}', "not json"])
def test_a_broken_cache_is_ignored(nas: Nas, content: str) -> None:
    (nas.data / "cache.json").write_text(content)
    assert json.loads(restarted(nas).titles_json())["titles"] == []


def test_a_job_that_was_cut_off_is_shown_as_partial(nas: Nas) -> None:
    title, _ = nas.film()
    nas.scan()
    nas.delete(title)
    history = nas.data / "history.jsonl"
    lines = history.read_text().splitlines()
    history.write_text(lines[0] + "\nnot json\n" + '"text"\n')
    [job] = restarted(nas).history_view()["jobs"]
    assert job["state"] == "partial"
    assert job["errors"]
    assert "deleted_paths" not in job


# ---- The revision ----


def test_the_revision_only_goes_up_when_somebody_would_notice(nas: Nas) -> None:
    title, entry = nas.film()
    hash_ = nas.torrent(entry, ratio=0.5, secondsSeeding=86400)
    nas.scan()
    torrent = nas.transmission.torrents[hash_]

    def is_new(**changes: Any) -> bool:
        torrent.update(changes)
        before = nas.state.revision
        nas.state.refresh_torrents()
        return nas.state.revision > before

    assert not is_new()
    assert not is_new(rateUpload=123_456, activityDate=1_770_000_000, secondsSeeding=86460)
    assert nas.title(title)["torrents"][0]["upload_rate"] == 123_456  # But whoever asks gets it
    assert not is_new(uploadedEver=torrent["uploadedEver"] + 1000)
    assert is_new(uploadedEver=int(torrent["sizeWhenDone"] * 0.8))
    size = torrent["sizeWhenDone"]
    assert is_new(uploadedEver=int(size * 0.8861))
    assert is_new(uploadedEver=int(size * 0.8901))  # Both are 0.89 if they are rounded, but the page cuts them off
    assert is_new(status=0)
    assert is_new(secondsSeeding=15 * 86400)  # The goal is met
    nas.state.refresh_files()
    revision = nas.state.revision
    nas.file(f"{title}/extra.srt", 1)
    nas.state.refresh_files()
    assert nas.state.revision > revision
    assert json.loads(nas.state.titles_json())["revision"] == nas.state.revision


def test_the_revision_goes_up_over_a_restart(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    nas.film()
    nas.scan()
    before = nas.state.revision
    later = time.time() + 60
    monkeypatch.setattr(state.time, "time", lambda: later)
    assert restarted(nas).revision > before


# ---- Deleting while it scans ----


def test_a_scan_that_started_before_a_delete(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scan has seen the files, and then they are deleted. They mustn't come back in the list."""
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title, places=["library", "downloads"])
    real = scanner.scan

    def scan(*args: Any) -> Any:
        records = real(*args)
        monkeypatch.setattr(scanner, "scan", real)  # The job scans too
        assert nas.carry_out(plan)["state"] == "done"
        return records

    monkeypatch.setattr(scanner, "scan", scan)
    nas.state.refresh_files()
    assert nas.titles() == {}


def test_a_scan_that_started_before_the_one_of_a_confirm(nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    """It ends last, but what it saw is older."""
    title, _ = nas.film()
    nas.scan()
    plan = nas.plan(title)
    real = scanner.scan

    def scan(*args: Any) -> Any:
        listing = real(*args)
        monkeypatch.setattr(scanner, "scan", real)
        nas.film("Ronin", 1998)
        nas.file(f"{title}/new.srt")
        assert nas.carry_out(plan)["state"] == "refused"  # After a scan that has seen them
        assert "movies/Ronin (1998)" in nas.titles()
        return listing

    monkeypatch.setattr(scanner, "scan", scan)
    nas.state.refresh_files()
    assert nas.state.scan.error is None
    assert "movies/Ronin (1998)" in nas.titles()
    assert any(file["path"].endswith("new.srt") for file in nas.detail(title)["files"])


# ---- With its threads ----


def test_it_runs_by_itself(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.state.start()
    try:
        wait_until(lambda: nas.state.status_view()["scan"]["state"] == "idle")
        assert nas.title(title)["torrents"]
        nas.plex.down = True
        nas.file("movies/New (2000)/new.mkv")
        nas.state.request_scan()
        assert nas.state.status_view()["scan"]["state"] == "scanning"
        wait_until(lambda: nas.state.status_view()["scan"]["state"] == "idle")
        # When the scan is done, everything about it is
        assert "movies/New (2000)" in nas.titles()
        assert nas.state.status_view()["sources"]["plex"]["state"] == "error"
    finally:
        nas.state.stop()
    for thread in nas.state._threads:
        thread.join(5)
        assert not thread.is_alive()


def test_it_doesnt_start_without_a_place_to_write(nas: Nas) -> None:
    nas.data.rmdir()
    with pytest.raises(OSError, match="No such file"):
        nas.state.start()
