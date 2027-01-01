"""The app through HTTP, as the page and other web pages see it."""

import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cleanout.api import create_app

from .conftest import GB, Nas

POST = {"X-Cleanout": "1", "Content-Type": "application/json"}
TYPES = Path(__file__).parents[2] / "frontend/src/api/types.ts"


@pytest.fixture
def client(nas: Nas) -> Iterator[TestClient]:
    title, entry = nas.film()
    nas.torrent(entry)
    nas.radarr.add("Heat", nas.share / title, 1995)
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E01.mkv", GB)
    nas.file("DL/sonarr/Some.Show.S01/Some.Show.S01E02.mkv", GB)
    page = nas.folder / "static"
    (page / "assets").mkdir(parents=True)
    (page / "index.html").write_text("<!doctype html><title>Cleanout</title>")
    (page / "assets/app-abc123.js").write_text("// " + "x" * 5000)
    (page / "favicon.svg").write_text("<svg/>")
    with TestClient(create_app(nas.state, str(page)), raise_server_exceptions=False) as client:
        deadline = time.monotonic() + 10
        while client.get("/api/status").json()["scan"]["state"] != "idle":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        yield client


def title_id(client: TestClient, name: str = "Heat") -> str:
    titles = client.get("/api/titles").json()["titles"]
    return next(title["id"] for title in titles if title["name"] == name)


def request(id_: str, **changes: Any) -> dict[str, Any]:
    return {"items": [{"id": id_, "seasons": None}], "places": ["library"], "include_shared": False} | changes


def test_from_the_list_to_the_history(client: TestClient) -> None:
    id_ = title_id(client)
    assert client.get(f"/api/titles/{id_}").json()["files"]
    plan = client.post("/api/plan", headers=POST, json=request(id_, places=["library", "downloads", "arr"]))
    assert plan.status_code == 200
    answer = client.post("/api/delete", headers=POST, json={"plan_id": plan.json()["id"]})
    assert answer.status_code == 202
    job = answer.json()
    deadline = time.monotonic() + 10
    while job["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
        job = client.get(f"/api/jobs/{job['id']}").json()
    assert (job["state"], job["errors"]) == ("done", [])
    assert client.get("/api/history").json()["jobs"] == [job]
    assert client.get(f"/api/titles/{id_}").status_code == 404
    again = client.post("/api/delete", headers=POST, json={"plan_id": plan.json()["id"]})
    assert again.status_code == 409
    assert again.json()["error"]


def test_scan(client: TestClient) -> None:
    answer = client.post("/api/scan", headers=POST, content="{}")
    assert answer.status_code == 202
    assert answer.json()["scan"]["state"] == "scanning"


# ---- Other web pages ----


@pytest.mark.parametrize("path", ["/api/scan", "/api/plan", "/api/delete"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Type": "application/json"},
        {"X-Cleanout": "1"},
        {"X-Cleanout": "1", "Content-Type": "text/plain"},
        {"X-Cleanout": "1", "Content-Type": "application/x-www-form-urlencoded"},
        {**POST, "Sec-Fetch-Site": "cross-site"},
        {**POST, "Sec-Fetch-Site": "same-site"},
        {**POST, "Sec-Fetch-Site": "none"},
    ],
)
def test_posts_from_other_pages_are_refused(client: TestClient, path: str, headers: dict[str, str]) -> None:
    answer = client.post(path, headers=headers, content="{}")
    assert answer.status_code == 403
    assert answer.json()["error"]


def test_reading_from_other_pages_is_refused(client: TestClient) -> None:
    for site, status in (("cross-site", 403), ("same-site", 403), ("same-origin", 200), ("none", 200)):
        assert client.get("/api/titles", headers={"Sec-Fetch-Site": site}).status_code == status
    # A link to the page from somewhere else is fine
    assert client.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


@pytest.mark.parametrize("path", ["/", "/api/status", "/api/nothing", "/assets/app-abc123.js", "/assets/nothing.js"])
def test_security_headers_are_on_everything(client: TestClient, path: str) -> None:
    headers = client.get(path).headers
    assert headers["content-security-policy"].startswith("default-src 'self'")
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in headers


def test_a_preflight_gets_no_permission(client: TestClient) -> None:
    headers = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    assert "access-control-allow-origin" not in client.options("/api/delete", headers=headers).headers


def test_secrets_are_never_sent(client: TestClient) -> None:
    for path in ("/api/status", "/api/titles", f"/api/titles/{title_id(client)}"):
        body = client.get(path).text
        assert "transmission-password" not in body
        assert "secret-passkey" not in body  # In the address of the tracker


# ---- Errors ----


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"items": [], "places": ["library"], "include_shared": False},
        {"items": [{"id": "x"}], "places": ["library"], "include_shared": False},
        {"items": [{"id": "x", "seasons": None}], "places": ["everywhere"], "include_shared": False},
        {"items": [{"id": "x", "seasons": None}], "places": ["library"], "include_shared": False, "more": 1},
        {
            "items": [{"id": "x", "seasons": None}],
            "places": ["library"],
            "include_shared": False,
            "only_duplicates": None,
        },
    ],
)
def test_requests_that_arent_valid(client: TestClient, body: dict[str, Any]) -> None:
    answer = client.post("/api/plan", headers=POST, json=body)
    assert answer.status_code == 400
    assert isinstance(answer.json()["error"], str)


def test_errors_have_one_shape(client: TestClient, nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
    for path in ("/api/nothing", "/api/titles/nothing", "/api/jobs/nothing"):
        answer = client.get(path)
        assert (answer.status_code, list(answer.json())) == (404, ["error"])
    assert client.post("/api/plan", headers=POST, content="{").status_code == 400
    monkeypatch.setattr(nas.state, "status_view", lambda: 1 / 0)
    answer = client.get("/api/status")
    assert (answer.status_code, list(answer.json())) == (500, ["error"])
    assert "division" not in answer.text


# ---- The page ----


def test_the_page(client: TestClient) -> None:
    for path in ("/", "/series", "/movies/abc?x=1", "/index.html"):
        answer = client.get(path)
        assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-cache")
        assert "<title>Cleanout</title>" in answer.text
    asset = client.get("/assets/app-abc123.js")
    assert "immutable" in asset.headers["cache-control"]
    assert client.get("/assets/old-def456.js").status_code == 404
    assert client.get("/favicon.svg").headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    "path", ["/../data/cache.json", "/%2e%2e/data/cache.json", "/assets/..%2f..%2fdata/cache.json"]
)
def test_files_outside_the_page_arent_served(client: TestClient, nas: Nas, path: str) -> None:
    assert (nas.data / "cache.json").exists()
    assert "layout" not in client.get(path).text


def test_health_and_compression(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/titles", headers={"Accept-Encoding": "gzip"}).headers["content-encoding"] == "gzip"
    assert client.get("/api/titles").headers["cache-control"] == "no-store"


# ---- The contract ----


def fields(name: str) -> set[str]:
    """The fields of an interface in types.ts."""
    match = re.search(rf"export interface {name}( extends (\w+))? \{{\n(.*?)\n\}}", TYPES.read_text(), re.DOTALL)
    assert match, name
    own = {found[1] for found in re.finditer(r"^  (\w+)\??:", match[3], re.MULTILINE)}
    return own | (fields(match[2]) if match[2] else set())


@pytest.mark.skipif(not TYPES.exists(), reason="The page isn't there")
def test_the_answers_have_exactly_the_fields_of_the_contract(client: TestClient) -> None:
    def same(answer: dict[str, Any], name: str) -> None:
        assert set(answer) == fields(name), name

    status = client.get("/api/status").json()
    same(status, "Status")
    same(status["disks"][0], "Disk")
    film = next(title for title in client.get("/api/titles").json()["titles"] if title["name"] == "Heat")
    same(film, "Title")
    same(film["watch"], "Watch")
    same(film["torrents"][0], "Torrent")
    film = client.get(f"/api/titles/{film['id']}").json()
    same(film, "TitleDetail")
    same(film["files"][0], "TitleFile")
    same(film["downloads"][0], "Download")
    series = client.get(f"/api/titles/{title_id(client, 'Some Show')}").json()
    same(series["seasons"][0], "Season")
    same(series["episodes"][0], "Episode")
    same(series["episodes"][0]["watch"], "Watch")
    assert fields("TitleRequest") == {"by", "at", "seasons", "viewed"}  # test_requests.py has the answer
    plan = client.post("/api/plan", headers=POST, json=request(film["id"], places=["library", "downloads"])).json()
    same(plan, "Plan")
    same(plan["places"]["library"], "PlanPlace")
    same(plan["torrents"][0], "PlanTorrent")
    plan = client.post("/api/plan", headers=POST, json=request(film["id"])).json()
    same(plan["messages"][0], "PlanMessage")
    job = client.post("/api/delete", headers=POST, json={"plan_id": plan["id"]}).json()
    same(job, "Job")
    same(job["steps"][0], "JobStep")
