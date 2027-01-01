"""Who asked for what in Seerr, and whether they have watched it."""

import json
import os
import time
from typing import Any

import httpx
import pytest

from cleanout.config import PathMap, Service, parse
from cleanout.library import build
from cleanout.models import ArrData, ArrTitle, FileRecord, PlexData, PlexItem, SeerrData, SeerrRequest
from cleanout.sources import SourceError
from cleanout.sources.seerr import Seerr
from cleanout.views import titles_view

from .conftest import GB, FakeSeerr, Nas, codes, said

FILM, SHOW, EPISODE = 1, 2, 4


def client(handle: Any) -> Seerr:
    return Seerr(Service("http://seerr", "seerr-key", PathMap({})), httpx.MockTransport(handle))


def titles(nas: Nas, seerr: SeerrData | None) -> dict[str, dict[str, Any]]:
    state = nas.state
    catalog = build(nas.config, state.files or [], state.torrents, state.plex, list(state.arr.values()), seerr)
    view = titles_view(nas.config, catalog, 1)["titles"]
    return {os.path.relpath(title["path"], nas.share): title for title in view}


def requests(nas: Nas, seerr: FakeSeerr) -> dict[str, list[tuple[Any, ...]]]:
    """(by, seasons, viewed) for each title that somebody asked for."""
    nas.scan()
    found = titles(nas, client(seerr.handle).fetch())
    return {
        path: [(r["by"], r["seasons"], r["viewed"]) for r in title["requests"]]
        for path, title in found.items()
        if title["requests"]
    }


@pytest.fixture
def seerr() -> FakeSeerr:
    return FakeSeerr()


@pytest.fixture
def heat(nas: Nas) -> str:
    """A film that both Radarr and Plex know."""
    title, _ = nas.film()
    nas.radarr.add("Heat", nas.share / title, 1995, tmdbId=949)
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", FILM, f"/plex/{title}/Heat (1995) Bluray-1080p.mkv")
    return title


def series(nas: Nas) -> dict[int, str]:
    """A series with two seasons of one episode each. Gives their keys in Plex."""
    nas.plex.section("2", "show", "/plex/shows")
    show = nas.plex.add("2", SHOW, Guid=[{"id": "imdb://tt1"}, {"id": "tmdb://55"}, {"id": "tvdb://66"}])
    keys = {}
    for season in (1, 2):
        path = f"shows/Some Show/Season 0{season}/Some Show - S0{season}E01.mkv"
        nas.file(path, GB)
        more = {"parentIndex": season, "index": 1, "grandparentRatingKey": show}
        # The IDs of an episode are its own, and mean something else as the ID of a series
        keys[season] = nas.plex.add("2", EPISODE, f"/plex/{path}", Guid=[{"id": "tmdb://77"}], **more)
    return keys


# ---- Which title ----


def test_the_film_that_was_asked_for(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    nas.film("Ronin", 1998)
    seerr.ask("Anna", "movie", tmdb=949)
    assert requests(nas, seerr) == {heat: [("Anna", None, None)]}


def test_ids_are_only_the_same_within_a_kind(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    series(nas)
    seerr.ask("Anna", "tv", tmdb=949)
    seerr.ask("Berit", "movie", tmdb=55)
    seerr.ask("Carl", "movie", tvdb=66)
    assert requests(nas, seerr) == {}


@pytest.mark.parametrize("ids", [{"tmdb": 55}, {"tvdb": 66}, {"tmdb": 1, "tvdb": 66}])
def test_plex_has_the_ids_of_what_sonarr_doesnt(nas: Nas, seerr: FakeSeerr, ids: dict[str, int]) -> None:
    series(nas)
    seerr.ask("Anna", "tv", **ids)
    seerr.ask("Of an episode", "tv", tmdb=77)
    assert requests(nas, seerr) == {"shows/Some Show": [("Anna", None, None)]}


def test_radarr_knows_better_than_plex(nas: Nas, seerr: FakeSeerr) -> None:
    title, _ = nas.film()
    nas.plex.section("1", "movie", "/plex/movies")
    nas.plex.add("1", FILM, f"/plex/{title}/Heat (1995) Bluray-1080p.mkv", Guid=[{"id": "tmdb://1"}])
    nas.radarr.add("Heat", nas.share / title, 1995, tmdbId=949)
    seerr.ask("Anna", "movie", tmdb=949)
    seerr.ask("Of another film", "movie", tmdb=1)
    assert requests(nas, seerr) == {title: [("Anna", None, None)]}


def test_a_film_in_two_libraries(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    kids, _ = nas.film(folder="kids", dl="DL")
    nas.plex.add("1", FILM, f"/plex/{kids}/Heat (1995) Bluray-1080p.mkv", Guid=[{"id": "tmdb://949"}])
    seerr.ask("Anna", "movie", tmdb=949)
    assert set(requests(nas, seerr)) == {heat, kids}


def test_something_that_is_only_in_the_downloads(nas: Nas, seerr: FakeSeerr) -> None:
    """Its IDs are in Radarr, which still has the film. It is found through the history."""
    nas.file("DL/radarr/xyz-1/abc.mkv", GB)
    film = nas.radarr.add("Heat", nas.share / "movies/Heat (1995)", 1995, tmdbId=949)
    nas.radarr.imported(film, nas.torrent("DL/radarr/xyz-1"))
    seerr.ask("Anna", "movie", tmdb=949)
    assert requests(nas, seerr) == {"DL/radarr/xyz-1": [("Anna", None, None)]}


def test_an_old_version_isnt_what_they_asked_for(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    nas.file("DL/radarr/xyz-1/abc.mkv", GB)
    nas.radarr.imported(1, nas.torrent("DL/radarr/xyz-1"))
    seerr.ask("Anna", "movie", tmdb=949)
    assert set(requests(nas, seerr)) == {heat}
    assert nas.title("DL/radarr/xyz-1")["related_id"]


def test_several_people_newest_first(nas: Nas, seerr: FakeSeerr) -> None:
    series(nas)
    seerr.ask("Anna", "tv", tvdb=66, seasons=[1])
    seerr.ask("Berit", "tv", tvdb=66, seasons=[3, 2])
    seerr.ask("Carl", "tv", tvdb=66)
    seerr.ask("Not here", "tv", tvdb=67)
    found = requests(nas, seerr)
    assert found == {"shows/Some Show": [("Carl", None, None), ("Berit", [2, 3], None), ("Anna", [1], None)]}
    [carl, *_] = titles(nas, client(seerr.handle).fetch())["shows/Some Show"]["requests"]
    assert carl == {"by": "Carl", "at": "2026-01-01T00:03:00Z", "seasons": None, "viewed": None}


# ---- Whether they have watched it ----


def test_who_has_watched_it(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    nas.plex.accounts += [{"id": 31, "name": "anna"}, {"id": 32, "name": "berit"}]
    nas.plex.viewed("100", 31, 1_760_000_000)
    seerr.ask("Anna", "movie", tmdb=949, plex_id=31, plex_name="whatever")
    seerr.ask("Berit", "movie", tmdb=949, plex_id=32, plex_name="berit")
    seerr.ask("Never on this server", "movie", tmdb=949, plex_id=33, plex_name="carl")
    seerr.ask("Not in Plex", "movie", tmdb=949)
    assert {by: viewed for by, _, viewed in requests(nas, seerr)[heat]} == {
        "Anna": True,
        "Berit": False,
        "Never on this server": None,
        "Not in Plex": None,
    }


def test_only_the_seasons_that_they_asked_for(nas: Nas, seerr: FakeSeerr) -> None:
    keys = series(nas)
    nas.plex.accounts.append({"id": 31, "name": "anna"})
    nas.plex.viewed(keys[1], 31, 1_760_000_000)
    for seasons in ([1], [2], [1, 2], [], [9]):
        seerr.ask("Anna", "tv", tvdb=66, seasons=seasons, plex_id=31)
    found = [(seasons, viewed) for _, seasons, viewed in requests(nas, seerr)["shows/Some Show"]]
    assert found == [([9], None), (None, True), ([1, 2], True), ([2], False), ([1], True)]


@pytest.mark.parametrize("how", ["played", "marked as watched", "not"])
def test_the_owner_has_another_number(nas: Nas, heat: str, seerr: FakeSeerr, how: str) -> None:
    """Account 1 on the server, and something else at plex.tv and so in Seerr."""
    if how == "played":
        nas.plex.viewed("100", 1, 1_760_000_000)
    elif how == "marked as watched":
        nas.plex.items["1"][FILM][0]["viewCount"] = 1
    seerr.ask("The boss", "movie", tmdb=949, plex_id=5551234, plex_name="Owner")
    assert requests(nas, seerr) == {heat: [("The boss", None, how != "not")]}


@pytest.mark.parametrize("why", ["another name", "no name", "two in Seerr", "two in Plex", "number 1", "name only"])
def test_when_it_isnt_certain_who_the_owner_is(nas: Nas, heat: str, seerr: FakeSeerr, why: str) -> None:
    nas.plex.viewed("100", 1, 1_760_000_000)
    plex_id: int | None = 5551234
    plex_name: str | None = "owner"
    if why == "another name":
        plex_name = "somebody"
    elif why == "no name":
        plex_name = None
    elif why == "two in Seerr":
        seerr.ask("Another", "movie", tmdb=1, plex_id=777, plex_name="OWNER")
    elif why == "two in Plex":
        nas.plex.accounts.append({"id": 31, "name": "Owner"})
    elif why == "number 1":  # The first user of plex.tv, and not our owner
        plex_id, plex_name = 1, "elan"
    else:
        plex_id = None
    seerr.ask("Who", "movie", tmdb=949, plex_id=plex_id, plex_name=plex_name)
    assert requests(nas, seerr) == {heat: [("Who", None, None)]}


def test_someone_with_the_owners_name_and_an_account_of_their_own(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    nas.plex.accounts.append({"id": 31, "name": "renamed since"})
    nas.plex.viewed("100", 1, 1_760_000_000)
    seerr.ask("Anna", "movie", tmdb=949, plex_id=31, plex_name="owner")
    assert requests(nas, seerr) == {heat: [("Anna", None, False)]}


def test_without_plex_nobody_knows(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    nas.without("plex")
    seerr.ask("Anna", "movie", tmdb=949, plex_id=2, plex_name="mathilde")
    assert requests(nas, seerr) == {heat: [("Anna", None, None)]}


# ---- The client ----


def test_declined_requests_are_left_out(seerr: FakeSeerr) -> None:
    for status in (1, 2, 3, 4, 5):
        seerr.ask(str(status), "movie", tmdb=1, status=status)
    seerr.ask("Partly", "tv", tvdb=1)
    seerr.rows[-1]["seasons"] = [{"seasonNumber": 1, "status": 3}, {"seasonNumber": 0, "status": 2}]
    seerr.ask("No seasons left", "tv", tvdb=1)
    seerr.rows[-1]["seasons"] = [{"seasonNumber": 1, "status": 3}]
    found = {request.by: request.seasons for request in client(seerr.handle).fetch().requests}
    assert found == {"1": None, "2": None, "4": None, "5": None, "Partly": [0]}


def test_all_pages_are_read(seerr: FakeSeerr) -> None:
    for number in range(250):
        seerr.ask(f"Person {number}", "movie", tmdb=number + 1)

    def answer(request: httpx.Request) -> httpx.Response:
        response = seerr.handle(request)
        if seerr.asked == 1:  # Moves all the others, so that one is on two pages
            seerr.ask("Late", "movie", tmdb=999, createdAt="2027-01-01T00:00:00.000Z")
        return response

    found = [request.by for request in client(answer).fetch().requests]
    assert sorted(found) == sorted(f"Person {number}" for number in range(250))
    assert seerr.asked == 3


def test_email_addresses_go_nowhere(nas: Nas, heat: str, seerr: FakeSeerr, caplog: pytest.LogCaptureFixture) -> None:
    """Seerr uses them as names for those who have none."""
    seerr.ask(None, "movie", tmdb=949, plex_id=2)
    seerr.ask(None, "movie", tmdb=949, plex_id=2, plex_name="secret@example.org")
    seerr.ask("secret@example.org", "movie", tmdb=949, plex_id=2, plex_name="mathilde")
    seerr.ask("@lars", "movie", tmdb=949)
    with caplog.at_level("DEBUG"):
        data = client(seerr.handle).fetch()
    assert [request.by for request in data.requests] == ["@lars", "mathilde", "Someone", "Someone"]
    nas.scan()
    for text in (json.dumps(data.to_json()), json.dumps(titles(nas, data)), caplog.text):
        assert "example.org" not in text


def test_it_can_be_kept(seerr: FakeSeerr) -> None:
    seerr.ask("Anna", "tv", tmdb=1, tvdb=2, seasons=[1, 2], plex_id=3, plex_name="anna")
    data = client(seerr.handle).fetch()
    assert data.requests == [SeerrRequest("tv", 1, 2, "Anna", 3, "anna", 1767225660, [1, 2])]
    assert SeerrData.from_json(json.loads(json.dumps(data.to_json()))) == data


def test_plex_can_be_kept_and_an_older_one_read(nas: Nas, heat: str) -> None:
    nas.scan()
    assert nas.state.plex
    kept = json.loads(json.dumps(nas.state.plex.to_json()))
    assert PlexData.from_json(kept) == nas.state.plex
    for key in ("accounts", "owner_name"):
        del kept[key]
    for key in ("title", "episode", "tmdb_id", "tvdb_id", "viewers"):
        del kept["items"][0][key]
    assert PlexData.from_json(kept).accounts == []


@pytest.mark.parametrize(
    "media",
    [
        None,
        {"mediaType": "movie"},
        {"mediaType": "music", "tmdbId": 949},
        {"mediaType": "movie", "tmdbId": "949"},
        {"mediaType": "movie", "tmdbId": True},
        ["what?"],
    ],
)
def test_requests_that_say_nothing_are_skipped(seerr: FakeSeerr, media: Any) -> None:
    seerr.ask("Odd", "movie", media=media)
    seerr.ask("Anna", "movie", tmdb=949)
    assert [request.by for request in client(seerr.handle).fetch().requests] == ["Anna"]


@pytest.mark.parametrize("value", [None, "yesterday", -5, ["a"], {}])
def test_odd_values_dont_stop_the_rest(seerr: FakeSeerr, value: Any) -> None:
    seerr.ask("Anna", "tv", tmdb=949)
    seerr.rows[0]["seasons"] = [value, {"seasonNumber": value}, {"seasonNumber": 2}]
    seerr.ask("Nobody", "tv", tmdb=949, requestedBy=value)
    seerr.rows[1]["seasons"] = value
    nobody, anna = client(seerr.handle).fetch().requests
    assert (anna.by, anna.seasons) == ("Anna", [2])
    assert (nobody.by, nobody.seasons) == ("Someone", None)


@pytest.mark.parametrize("value", [None, "yesterday", 5, ["a"]])
def test_odd_dates(seerr: FakeSeerr, value: Any) -> None:
    seerr.ask("Anna", "movie", tmdb=949)
    row = seerr.rows[0] | {"createdAt": value}
    answer = httpx.Response(200, json={"pageInfo": {"results": 1}, "results": [row]})
    [request] = client(lambda _: answer).fetch().requests
    assert request.at == 0


@pytest.mark.parametrize(
    ("response", "says"),
    [
        (httpx.Response(403), "refused the login"),
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(200, text="<html>Setup</html>"), "didn't answer with JSON"),
        (httpx.Response(200, json=[]), "doesn't understand"),
        (httpx.Response(200, json={"results": []}), "doesn't understand"),
        (httpx.Response(200, json={"pageInfo": {}, "results": {}}), "doesn't understand"),
        (httpx.Response(200, json={"pageInfo": {}, "results": ["a"]}), "doesn't understand"),
    ],
)
def test_wrong_answers(response: httpx.Response, says: str) -> None:
    with pytest.raises(SourceError) as error:
        client(lambda request: response).fetch()
    assert says in str(error.value)
    assert "Seerr" in str(error.value)
    assert "seerr-key" not in str(error.value)


def test_a_total_that_is_never_reached(seerr: FakeSeerr) -> None:
    seerr.ask("Anna", "movie", tmdb=1)
    answers = iter([[seerr.rows[0]], []])

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"pageInfo": {"results": 10**9}, "results": next(answers)})

    assert len(client(answer).fetch().requests) == 1


def test_seerr_is_down(seerr: FakeSeerr) -> None:
    seerr.down = True
    with pytest.raises(SourceError, match="Can't connect to Seerr"):
        client(seerr.handle).fetch()


# ---- In the app ----


def test_it_is_read_and_kept_like_the_others(nas: Nas, heat: str) -> None:
    nas.seerr.ask("Anna", "movie", tmdb=949)
    nas.scan()
    assert [request["by"] for request in nas.title(heat)["requests"]] == ["Anna"]
    assert nas.state.status_view()["sources"]["seerr"]["state"] == "ok"
    nas.seerr.down = True
    nas.state.refresh_services()
    assert nas.state.status_view()["sources"]["seerr"]["state"] == "error"
    nas._state = None
    nas.state.load_cache()
    assert [request["by"] for request in nas.title(heat)["requests"]] == ["Anna"]
    nas.without("seerr")
    nas.state.load_cache()
    assert nas.title(heat)["requests"] == []
    assert nas.state.status_view()["sources"]["seerr"]["state"] == "off"


def test_the_plan_says_who_asked_for_it(nas: Nas, heat: str) -> None:
    nas.plex.accounts.append({"id": 31, "name": "berit"})
    nas.seerr.ask("Anna", "movie", tmdb=949, createdAt="2023-03-03T12:00:00.000Z")
    nas.seerr.ask("Berit {0}", "movie", tmdb=949, plex_id=31, createdAt=None)
    nas.seerr.ask("Somebody else", "movie", tmdb=1)
    nas.seerr.rows[1]["createdAt"] = "no date"
    nas.scan()
    told = [m for m in nas.plan(heat)["messages"] if m["code"] == "requested"]
    assert [(m["level"], m["title_id"]) for m in told] == [("info", nas.title(heat)["id"])] * 2
    assert [m["message"].replace("\u00a0", " ") for m in told] == [
        "“Anna” asked for “Heat (1995)” on 3 March 2023.",
        "“Berit {0}” asked for “Heat (1995)”, and hasn't watched it.",
    ]
    # It can still be watched
    assert "requested" not in codes(nas.plan(heat, places=["downloads"]))


def test_the_plan_only_names_those_who_asked_for_these_seasons(nas: Nas) -> None:
    series(nas)
    nas.seerr.ask("Anna", "tv", tvdb=66, seasons=[1])
    nas.seerr.ask("Berit", "tv", tvdb=66, seasons=[2])
    nas.seerr.ask("Carl", "tv", tvdb=66)
    nas.scan()
    messages = [m["message"] for m in nas.plan(("shows/Some Show", [1]))["messages"] if m["code"] == "requested"]
    assert len(messages) == 2
    assert "“Carl” asked for “Some Show”" in messages[0]
    assert "“Anna” asked for “Some Show, season 1”" in messages[1]


def test_many_requests_become_one_message(nas: Nas, heat: str) -> None:
    for number in range(6):
        nas.seerr.ask(f"Person {{{number}}}", "movie", tmdb=949)
    nas.scan()
    message = said(nas.plan(heat), "requested")
    assert message.endswith("asked for “Heat (1995)”.")
    assert all(f"Person {{{number}}}" in message for number in range(6))


# ---- What it mustn't do ----


def test_requests_never_decide_anything(nas: Nas, heat: str, seerr: FakeSeerr) -> None:
    """Off or wrong, everything but the requests is the same."""
    series(nas)
    nas.file("DL/Heat.1995.720p/old.mkv", GB)
    nas.file("DL/Some.Show.S02.1080p-GRP/e1.mkv", GB)
    for kind in ("movie", "tv"):
        for id_ in (949, 55, 66, 77):
            seerr.ask("Everybody", kind, tmdb=id_, tvdb=id_, seasons=[1, 2])
    nas.scan()
    without, with_ = titles(nas, None), titles(nas, client(seerr.handle).fetch())
    assert sum(len(title["requests"]) for title in with_.values()) > 2
    for title in with_.values():
        title["requests"] = []
    assert with_ == without


def test_speed() -> None:
    """3,000 films and 400 series, all asked for twice. The list is built again every minute."""
    libraries = [{"name": kind, "kind": kind, "path": f"/nas/{kind}"} for kind in ("movie", "tv")]
    config = parse({"libraries": libraries}, {})
    records: list[FileRecord] = []
    items: list[PlexItem] = []
    films: list[ArrTitle] = []
    shows: list[ArrTitle] = []
    asked: list[SeerrRequest] = []
    for number in range(1, 3401):
        is_film = number <= 3000
        root = "/nas/movie" if is_film else "/nas/tv"
        path = f"{root}/Title {number} (2000)"
        app, known = ("radarr", films) if is_film else ("sonarr", shows)
        known.append(ArrTitle(app, number, f"Title {number}", 2000, path, True, None, None, [], number, number))  # type: ignore[arg-type]
        for episode in range(1 if is_film else 90):
            file = f"{path}/S{episode // 10:02}E{episode % 10:02}.mkv"
            records.append(FileRecord(file, root, 1, len(records) + 1, GB, 1, 0))
            items.append(PlexItem([file], episode // 10, 0, 0, None, 1, False, viewers=[2, 31]))
        for person in (31, 32):
            name = f"person{person}"
            asked.append(SeerrRequest("movie" if is_film else "tv", number, number, name, person, name, 5, [1, 2]))
    plex = PlexData(items, accounts=[1, 2, 31, 32], owner_name="owner")
    arr = [ArrData("radarr", films), ArrData("sonarr", shows)]

    def took(data: SeerrData | None) -> tuple[float, int]:
        start = time.perf_counter()
        view = titles_view(config, build(config, records, None, plex, arr, data), 1)
        return time.perf_counter() - start, sum(len(title["requests"]) for title in view["titles"])

    without, none = min(took(None) for _ in range(3))
    with_, all_ = min(took(SeerrData(asked)) for _ in range(3))
    print(f"{len(records)} files: {without:.2f} s without requests, {with_:.2f} s with")
    assert (none, all_) == (0, 6800)
    assert with_ < 2
    assert with_ - without < 0.5
