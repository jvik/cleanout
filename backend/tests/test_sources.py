"""The clients: logging in, paging, and what they say when something is wrong."""

import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from cleanout.config import PathMap, Service
from cleanout.models import ArrData, ArrTitle
from cleanout.sources import SourceError
from cleanout.sources.arr import Arr
from cleanout.sources.plex import Plex
from cleanout.sources.transmission import Transmission

from .conftest import GB, FakeArr, FakePlex, FakeTransmission, Nas


def service(secret: str, username: str = "") -> Service:
    return Service("http://service/rpc", secret, PathMap({}), username)


def transmission(fake: FakeTransmission) -> Transmission:
    return Transmission(service("secret", "user"), httpx.MockTransport(fake.handle))


def plex(fake: FakePlex) -> Plex:
    return Plex(Service("http://plex", "token", PathMap({})), httpx.MockTransport(fake.handle))


def sonarr(fake: FakeArr) -> Arr:
    return Arr("sonarr", Service("http://sonarr", "key", PathMap({})), httpx.MockTransport(fake.handle))


# ---- Transmission ----


def test_transmission_gives_a_new_session_id() -> None:
    fake = FakeTransmission()
    fake.add("/dl", ["a.mkv"], GB)
    client = transmission(fake)
    assert len(client.fetch().torrents) == 1
    fake.session = "second"
    assert len(client.fetch().torrents) == 1


def test_lists_of_files_are_asked_for_once() -> None:
    fake = FakeTransmission()
    hash_ = fake.add("/dl", ["a/1.mkv"], GB)
    client = transmission(fake)

    def asked_for_files() -> int:
        fake.calls.clear()
        [torrent] = client.fetch().torrents
        assert torrent.files == [file["name"] for file in fake.torrents[hash_]["files"]]
        return sum("files" in arguments.get("fields", []) for _, arguments in fake.calls)

    assert asked_for_files() == 1
    assert asked_for_files() == 0
    fake.torrents[hash_] |= {"name": "b", "files": [{"name": "b/1.mkv"}]}  # Renamed
    assert asked_for_files() == 1


def test_a_magnet_gets_its_files_later() -> None:
    fake = FakeTransmission()
    hash_ = fake.add("/dl", [], 0, percentDone=0, status=4)
    client = transmission(fake)
    assert client.fetch().torrents[0].files == []
    fake.torrents[hash_]["files"] = [{"name": "a.mkv"}]
    assert client.fetch().torrents[0].files == ["a.mkv"]


def test_a_finished_torrent_without_a_list_of_files() -> None:
    """It would seem to use nothing of ours."""
    fake = FakeTransmission()
    fake.add("/dl", ["a.mkv"], GB)
    hash_ = fake.add("/dl", [], GB, name="odd")
    client = transmission(fake)
    with pytest.raises(SourceError, match="which files “odd” has"):
        client.fetch()
    fake.torrents[hash_]["files"] = [{"name": "odd.mkv"}]
    assert len(client.fetch().torrents) == 2


@pytest.mark.parametrize("where", ["its folder", "a folder in it"])
def test_a_folder_of_a_torrent_that_cant_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    """Following symlinks without an answer gives a path, but maybe the wrong one. Then it seems to be elsewhere."""
    (tmp_path / "dl/Pack").mkdir(parents=True)
    fake = FakeTransmission()
    fake.add(tmp_path / "dl", ["Pack/a.mkv"], GB)
    fake.add(tmp_path / "gone/with/this", ["b.mkv"], GB)  # Which is an answer
    client = transmission(fake)
    bad = tmp_path / ("dl" if where == "its folder" else "dl/Pack")
    real = os.lstat

    def lstat(path: Any, **more: Any) -> os.stat_result:
        if str(path) == str(bad):
            raise OSError(errno.EIO, "Input/output error")
        return real(path, **more)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", lstat)
        with pytest.raises(SourceError, match="can't be read"):
            client.fetch()
    assert len(client.fetch().torrents) == 2


@pytest.mark.parametrize("hashes", [[], [""]])
def test_removing_no_torrents_never_means_all_of_them(hashes: list[str]) -> None:
    fake = FakeTransmission()
    fake.add("/dl", ["a.mkv"], GB)
    with pytest.raises(ValueError, match="without saying which"):
        transmission(fake).remove(hashes)
    assert len(fake.torrents) == 1


def test_an_empty_torrent_has_a_ratio() -> None:
    fake = FakeTransmission()
    fake.add("/dl", ["a.mkv"], 0, uploadedEver=5)
    assert transmission(fake).fetch().torrents[0].ratio == 0


# ---- Plex ----


def test_plex_has_more_than_one_page() -> None:
    fake = FakePlex()
    fake.section("1", "movie", "/movies")
    for number in range(2500):
        fake.viewed(fake.add("1", 1, f"/movies/{number}.mkv"), 2, 1000 + number)
    data = plex(fake).fetch(["/movies"])
    assert len(data.items) == 2500
    assert {item.plays for item in data.items} == {1}


def test_plex_sections_that_arent_ours_are_left_out() -> None:
    fake = FakePlex()
    fake.section("1", "movie", "/movies")
    fake.section("2", "movie", "/elsewhere")
    fake.add("2", 1, "/elsewhere/a.mkv")
    data = plex(fake).fetch(["/movies"])
    assert ([section.key for section in data.sections], data.items) == (["1"], [])


def test_plex_with_several_versions_of_a_film(nas: Nas) -> None:
    for path in ("movies/Heat (1995)/heat.mkv", "kids/Heat (1995)/heat.mkv"):
        nas.file(path, GB)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", 1, "/plex/movies/Heat (1995)/heat.mkv", "/plex/kids/Heat (1995)/heat.mkv", viewCount=1)
    nas.scan()
    assert {title["watch"]["state"] for title in nas.titles().values()} == {"watched"}


@pytest.mark.parametrize(
    ("name", "query"),
    [
        (b"Caf\xe9 (1999)", b"path=/movies/Caf%E9%20%281999%29"),
        ("Blåbær & 100% #1?".encode(), b"path=/movies/Bl%C3%A5b%C3%A6r%20%26%20100%25%20%231%3F"),
    ],
)
def test_plex_gets_the_bytes_of_the_name(name: bytes, query: bytes) -> None:
    asked = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.query)
        return httpx.Response(200)

    client = Plex(Service("http://plex", "token", PathMap({})), httpx.MockTransport(handle))
    client.rescan("1", "/movies/" + os.fsdecode(name))
    assert asked == [query]


# ---- Radarr and Sonarr ----


def series(path: str = "/shows/A", id_: int = 1) -> ArrTitle:
    return ArrTitle("sonarr", id_, "A", None, path, True, None, False, [1])


def test_only_new_history_is_read() -> None:
    fake = FakeArr("sonarr")
    show = fake.add("A", "/shows/A")
    for number in range(2300):
        fake.imported(show, f"{number:040x}")
    client = sonarr(fake)
    first = client.fetch()
    assert len(first.history) == 2300

    fake.requests.clear()
    fake.imported(show, "f" * 40)
    second = client.fetch(first)
    pages = [request for request in fake.requests if request.url.path.endswith("/history")]
    assert len(pages) == 1
    assert len(second.history) == 2301
    assert len(first.history) == 2300  # The old answer isn't changed, since somebody may be reading it


def test_history_starts_again_with_another_database() -> None:
    fake = FakeArr("sonarr")
    fake.imported(1, "a" * 40)
    known = ArrData("sonarr", history={"b" * 40: {1: True}}, last_history_date="2030-01-01T00:00:00")
    assert set(sonarr(fake).fetch(known).history) == {"a" * 40}


def test_other_kinds_of_history_are_ignored() -> None:
    fake = FakeArr("sonarr")
    fake.imported(1, "a" * 40, "episodeFileDeleted")
    fake.imported(1, "SABnzbd_nzo_abc")
    assert sonarr(fake).fetch().history == {}


def test_quality_is_only_asked_for_when_the_files_change() -> None:
    fake = FakeArr("sonarr")
    show = fake.add("A", "/shows/A", statistics={"episodeFileCount": 1, "sizeOnDisk": 5})
    fake.episode_files = [{"id": 1, "seriesId": show, "quality": {"quality": {"name": "HDTV-720p"}}}]
    client = sonarr(fake)
    assert client.fetch().titles[0].quality == "HDTV-720p"
    fake.requests.clear()
    assert client.fetch().titles[0].quality == "HDTV-720p"
    assert not [request for request in fake.requests if "episodefile" in request.url.path]
    fake.titles[show]["statistics"] = {"episodeFileCount": 2, "sizeOnDisk": 9}
    fake.episode_files[0]["quality"]["quality"]["name"] = "WEBDL-1080p"
    assert client.fetch().titles[0].quality == "WEBDL-1080p"


def test_a_title_that_is_gone_from_the_app_is_fine() -> None:
    fake = FakeArr("sonarr")
    assert sonarr(fake).remove(series()) is False
    sonarr(fake).unmonitor(series(), [1])


def test_another_title_with_the_same_id_is_left_alone() -> None:
    fake = FakeArr("sonarr")
    fake.add("B", "/shows/B", seasons=[{"seasonNumber": 1, "monitored": True}])
    with pytest.raises(SourceError, match="has changed"):
        sonarr(fake).remove(series())
    with pytest.raises(SourceError, match="has changed"):
        sonarr(fake).unmonitor(series(), [1])
    assert fake.titles[1]["seasons"][0]["monitored"] is True


# ---- When something is wrong ----


def answer(response: httpx.Response) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: response)


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("[Errno 111] Connection refused")


def too_slow(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out")


CLIENTS: list[Callable[[httpx.BaseTransport], Callable[[], object]]] = [
    lambda transport: Transmission(service("secret-word", "user"), transport).fetch,
    lambda transport: lambda: Plex(service("secret-word"), transport).fetch(["/movies"]),
    lambda transport: Arr("radarr", service("secret-word"), transport).fetch,
]


@pytest.mark.parametrize("make", CLIENTS, ids=["transmission", "plex", "radarr"])
@pytest.mark.parametrize(
    ("transport", "says"),
    [
        (httpx.MockTransport(refuse), "Can't connect"),
        (httpx.MockTransport(too_slow), "didn't answer in time"),
        (answer(httpx.Response(401)), "refused the login"),
        (answer(httpx.Response(403)), "refused the login"),
        (answer(httpx.Response(500)), "HTTP 500"),
        (answer(httpx.Response(302, headers={"Location": "http://login"})), "HTTP 302"),
        (answer(httpx.Response(200, text="<html>Welcome</html>")), "didn't answer with JSON"),
        (answer(httpx.Response(200, json=["what?"])), ""),
        (answer(httpx.Response(200, json={"error": "no"})), ""),
    ],
    ids=["refused", "slow", "401", "403", "500", "redirect", "html", "list", "other"],
)
def test_every_problem_is_a_source_error(
    make: Callable[[httpx.BaseTransport], Callable[[], object]], transport: httpx.BaseTransport, says: str
) -> None:
    with pytest.raises(SourceError) as error:
        make(transport)()
    assert says in str(error.value)
    assert "secret-word" not in str(error.value)


def test_a_real_connection_that_is_refused() -> None:
    client = Transmission(Service("http://127.0.0.1:1/rpc", "secret-word", PathMap({}), "user"))
    with pytest.raises(SourceError, match=r"Can't connect to Transmission at http://127\.0\.0\.1:1"):
        client.fetch()


def test_a_source_that_fails_keeps_its_old_answer(nas: Nas) -> None:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", 1, f"/plex/{title}/Heat (1995) Bluray-1080p.mkv", viewCount=1, lastViewedAt=5)
    nas.radarr.add("Heat!", nas.share / title, 1995)
    nas.scan()
    before = nas.title(title)
    nas.transmission.down = nas.plex.down = nas.radarr.down = nas.seerr.down = True
    nas.state.refresh_torrents()
    nas.state.refresh_services()
    assert nas.title(title) == before
    sources = nas.state.status_view()["sources"]
    assert {name: source["state"] for name, source in sources.items()} == {
        "transmission": "error",
        "plex": "error",
        "radarr": "error",
        "sonarr": "ok",
        "seerr": "error",
    }
    for name in ("transmission", "plex", "radarr", "seerr"):
        assert sources[name]["message"]
        assert sources[name]["updated_at"]  # When the old answer is from
    nas.transmission.down = False
    nas.state.refresh_torrents()
    assert nas.state.status_view()["sources"]["transmission"]["message"] is None
