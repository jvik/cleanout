#!/usr/bin/env python3
"""Compares the running app with what dev/seed.py says it should find.

  verify.py            everything the app shows, also while Plex, Radarr, Sonarr and Seerr fail
  verify.py --delete   deletes things in many ways, and checks that nothing else was touched
                       Or only some of them, e.g. `--delete films series`: each group works alone
  verify.py --stack    only that Transmission and the fakes are as seeded, without the app

--delete needs freshly seeded data, and leaves it changed: run `just reset` afterwards.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
# Python is run with -I, which leaves the script's own folder out of the path
sys.path.insert(0, HERE)

from nas import bencode, zero_pieces  # noqa: E402

COMPOSE = ["docker", "compose", "-f", os.path.join(os.path.dirname(HERE), "compose.yml")]
APP = "http://127.0.0.1:8484"
TRANSMISSION = "http://127.0.0.1:19091/transmission/rpc"
PORTS = {"plex": 32400, "radarr": 7878, "sonarr": 8989, "seerr": 5055}
SHARE, ARCHIVE = "/mnt/share", "/mnt/archive"
EVERYWHERE = ["library", "downloads", "torrents", "arr"]


class Failure(Exception):
    pass


class Report:
    def __init__(self):
        self.problems = 0
        self.checks = 0

    def check(self, good, where, text):
        self.checks += 1
        if not good:
            self.problems += 1
            print(f"  FAIL  {where}: {text}")
        return good

    def same(self, got, wanted, where, what):
        return self.check(got == wanted, where, f"{what} is {got!r}, expected {wanted!r}")

    def near(self, got, wanted, within, where, what):
        good = got == wanted if got is None or wanted is None else abs(got - wanted) <= within
        return self.check(good, where, f"{what} is {got!r}, expected {wanted!r}")


# ---- Talking to everything ----


def request(url, body=None, headers=None, method=None, timeout=30):
    """Returns (status, JSON or text). A refusal is an answer too, and not an exception."""
    data = None if body is None else json.dumps(body).encode()
    call = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            status, raw, headers = answer.status, answer.read(), answer.headers
    except urllib.error.HTTPError as error:
        status, raw, headers = error.code, error.read(), error.headers
    try:
        content = json.loads(raw)
    except ValueError:
        content = raw.decode("utf-8", "replace")
    request.session = headers.get("X-Transmission-Session-Id")
    if url.startswith(APP):
        text = f"{headers}{raw.decode('utf-8', 'replace')}"
        request.leaks |= {(secret, url) for secret in request.secrets if secret in text}
        request.answers += 1
    return status, content


request.secrets, request.leaks, request.answers = (), set(), 0


def check_leaks(report):
    """Everything the app has answered so far may have the host name of a tracker, but not the rest of its
    address: the passkey in it is as good as a password."""
    get("/api/history")
    for secret, url in sorted(request.leaks):
        report.check(False, "secrets", f"{url} answered with {secret}, from the address of a tracker")
    report.check(request.answers and request.secrets, "secrets", "nothing was looked through")


def get(path):
    status, content = request(APP + path)
    if status != 200:
        raise Failure(f"GET {path} answered {status}: {str(content)[:300]}")
    return content


def post(path, body=None, headers=None):
    return request(
        APP + path, body or {}, {"Content-Type": "application/json", "X-Cleanout": "1", **(headers or {})}
    )


def rpc(method, **arguments):
    headers = {"Authorization": "Basic " + b64encode(b"dev:dev").decode(), "Content-Type": "application/json"}
    for _ in range(2):
        headers["X-Transmission-Session-Id"] = rpc.session
        status, content = request(TRANSMISSION, {"method": method, "arguments": arguments}, headers)
        if status != 409:
            break
        rpc.session = request.session
    if status != 200 or content.get("result") != "success":
        raise Failure(f"Transmission answered {status}: {content}")
    return content["arguments"]


rpc.session = ""


def compose(*arguments):
    result = subprocess.run([*COMPOSE, *arguments], capture_output=True, text=True)
    if result.returncode:
        raise Failure(f"docker compose {' '.join(arguments)} failed: {result.stderr.strip()}")
    return result.stdout


def fake(service, path, body=None, headers=()):
    """The fakes aren't published on this machine, so ask from inside their container."""
    options = [] if body is None else ["--post-data", json.dumps(body)]
    for header in headers:
        options += ["--header", header]
    return json.loads(
        compose(
            "exec",
            "-T",
            "fakes",
            "wget",
            "-q",
            "-O",
            "-",
            *options,
            f"http://127.0.0.1:{PORTS[service]}{path}",
        )
    )


def until(what, test, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = test()
        if result:
            return result
        time.sleep(0.1)
    raise Failure(f"Gave up after {seconds} s waiting for {what}")


# ---- Reading the app ----


def clean_path(path):
    """Full, and with the same mark for bytes that aren't valid UTF-8 however they were replaced."""
    if path is None:
        return None
    return (path if path.startswith("/") else f"{SHARE}/{path}").replace("\ufffd", "?")


def epoch(text):
    return None if text is None else datetime.fromisoformat(text).timestamp()


def wait_ready():
    def ready():
        try:
            status = get("/api/status")
        except (OSError, Failure):
            return None
        pending = any(source["state"] == "pending" for source in status["sources"].values())
        return (
            status
            if status["scan"]["state"] == "idle" and status["scan"]["finished_at"] and not pending
            else None
        )

    return until("the first scan to finish", ready, 90)


def scan():
    status, content = post("/api/scan")
    if status != 202:
        raise Failure(f"POST /api/scan answered {status}: {content}")
    if content["scan"]["state"] != "scanning":
        raise Failure("POST /api/scan didn't answer that it is scanning, so nobody can wait for the result")

    def finished():
        status = get("/api/status")
        return status if status["scan"]["state"] == "idle" else None

    return until("the scan to finish", finished, 90)


def titles_by_path():
    return {clean_path(title["path"]): title for title in get("/api/titles")["titles"]}


def find(expected, found):
    """The app's title for an expected one. One with several downloads may be listed by any of them."""
    return next((found[clean_path(path)] for path in expected["paths"] if clean_path(path) in found), None)


# ---- Comparing ----


def check_stack(report, expected, removed=()):
    print("Transmission, as seeded")
    fields = [
        "hashString",
        "name",
        "status",
        "error",
        "errorString",
        "percentDone",
        "uploadedEver",
        "sizeWhenDone",
        "isPrivate",
        "trackers",
    ]

    def torrents():
        return {t["hashString"]: t for t in rpc("torrent-get", fields=fields)["torrents"]}

    def settled():
        # The tracker that doesn't know its torrents must have been asked first
        return not any(
            t["status"] in (1, 2) or t["hashString"] in failing and not t["error"]
            for t in torrents().values()
        )

    failing = {t["hash"] for t in expected["torrents"] if t["state"] == "error"} - set(removed)
    try:
        # It spreads out what it asks the trackers, so many torrents take longer
        until("Transmission to settle", settled, 30 + len(expected["torrents"]) / 20)
    except Failure as failure:
        report.check(False, "Transmission", str(failure))
    found = torrents()
    wanted = {t["hash"]: t for t in expected["torrents"] if t["hash"] not in removed}
    report.same(len(found), len(wanted), "Transmission", "the number of torrents")
    status = {"seeding": 6, "downloading": 4, "stopped": 0}
    for digest, torrent in wanted.items():
        got = found.get(digest)
        if not report.check(got is not None, torrent["name"], "isn't in Transmission"):
            continue
        if torrent["state"] == "error":
            report.check(got["error"] > 0, torrent["name"], "should be in an error state")
        else:
            report.same(got["status"], status[torrent["state"]], torrent["name"], "status")
            report.same((got["error"], got["errorString"]), (0, ""), torrent["name"], "the error")
        done = got["percentDone"] == 1
        report.same(
            done, torrent["state"] != "downloading", torrent["name"], f"complete ({got['percentDone']})"
        )
        report.near(got["uploadedEver"], torrent["uploaded"], 0, torrent["name"], "uploadedEver")
        report.same(got["sizeWhenDone"], torrent["size"], torrent["name"], "sizeWhenDone")
        addresses = [tracker["announce"] for tracker in got["trackers"]]
        hosts = [urlsplit(address).hostname for address in addresses]
        report.same(hosts, torrent["trackers"], torrent["name"], "the hosts of the trackers")
        report.check(
            all(any(key in address for key in expected["passkeys"]) for address in addresses),
            torrent["name"],
            "has an address without a passkey, so nothing would show if the app gave it away",
        )


def check_fakes(report):
    print("The fakes, as seeded")
    seeded = {}
    for name in PORTS:
        with open(os.path.join(HERE, "data", f"{name}.json"), encoding="utf-8") as file:
            seeded[name] = json.load(file)
    plex = [f"X-Plex-Token: {seeded['plex']['token']}", "Accept: application/json"]
    history = fake(
        "plex", "/status/sessions/history/all?X-Plex-Container-Start=0&X-Plex-Container-Size=5", headers=plex
    )["MediaContainer"]
    report.same(
        (history["size"], history["totalSize"]),
        (5, len(seeded["plex"]["history"])),
        "plex",
        "a page of the history, and its total",
    )
    for section in seeded["plex"]["sections"]:
        for kind, items in section["items"].items():
            found = fake("plex", f"/library/sections/{section['key']}/all?type={kind}", headers=plex)[
                "MediaContainer"
            ]
            report.same(
                found["size"], len(items), "plex", f"the number of items of type {kind} in {section['title']}"
            )
            with_ids = f"/library/sections/{section['key']}/all?type={kind}&includeGuids=1"
            for path, wanted in ((with_ids, sum("Guid" in item for item in items)), (with_ids[:-15], 0)):
                answer = fake("plex", path, headers=plex)["MediaContainer"].get("Metadata", [])
                report.same(
                    sum("Guid" in item for item in answer), wanted, "plex", f"items with IDs in {path}"
                )
    key = [f"X-Api-Key: {seeded['seerr']['api_key']}"]
    rows = []
    while len(rows) < len(seeded["seerr"]["requests"]):
        page = fake("seerr", f"/api/v1/request?take=7&skip={len(rows)}&sort=added", headers=key)
        if not page["results"]:
            break
        rows += page["results"]
    report.same(page["pageInfo"]["results"], len(seeded["seerr"]["requests"]), "seerr", "pageInfo.results")
    newest = sorted(seeded["seerr"]["requests"], key=lambda row: (row["createdAt"], row["id"]), reverse=True)
    report.check(rows == newest, "seerr", "the pages don't have every request once, newest first")
    try:
        fake("seerr", "/api/v1/request", headers=["X-Api-Key: wrong"])
        report.check(False, "seerr", "answered with a wrong key")
    except Failure as failure:
        report.check("403" in str(failure), "seerr", f"a wrong key should give 403: {failure}")
    for name, resource in (("radarr", "movie"), ("sonarr", "series")):
        key = [f"X-Api-Key: {seeded[name]['api_key']}"]
        report.same(
            len(fake(name, f"/api/v3/{resource}", headers=key)), len(seeded[name]["items"]), name, resource
        )
        imports = sum(1 for row in seeded[name]["history"] if row["eventType"] == "downloadFolderImported")
        page = fake(name, "/api/v3/history?page=2&pageSize=7&eventType=3", headers=key)
        report.same(
            (page["totalRecords"], len(page["records"])), (imports, 7), name, "imports in the history"
        )
        report.same(
            len(fake(name, "/api/v3/history/since?date=2000-01-01T00:00:00Z", headers=key)),
            len(seeded[name]["history"]),
            name,
            "the history since 2000",
        )
        report.same(
            len(fake(name, "/api/v3/rootfolder", headers=key)),
            len(seeded[name]["root_folders"]),
            name,
            "root folders",
        )


def check_watch(report, got, wanted, where):
    for key in ("state", "plays", "last_viewed_by", "episodes_watched", "episodes_total"):
        if key in wanted:
            report.same(got[key], wanted[key], where, f"watch.{key}")
    if "last_viewed_at" in wanted:
        report.near(epoch(got["last_viewed_at"]), wanted["last_viewed_at"], 2, where, "watch.last_viewed_at")


def check_title(report, got, wanted, where):
    skip = wanted.get("skip", [])
    for key in (
        "kind",
        "name",
        "year",
        "location",
        "size",
        "sizes",
        "file_count",
        "season_count",
        "resolution",
        "has_symlinks",
    ):
        if key in wanted and key not in skip:
            report.same(got[key], wanted[key], where, key)
    report.same((got["library"] or {}).get("name"), wanted["library"], where, "library")
    folders = [
        folder | {"path": clean_path(folder["path"]), "library": (folder["library"] or {}).get("name")}
        for folder in got["folders"]
    ]
    report.same(folders, wanted["folders"], where, "folders")
    report.same(got["cleanup_problem"] is None, wanted["cleanable"], where, "cleanup_problem is null")
    check_watch(report, got["watch"], wanted["watch"], where)
    if "added_at" in wanted:
        report.near(epoch(got["added_at"]), wanted["added_at"], 2, where, "added_at")
    for key in ("ratio", "ratio_min"):
        report.near(got[key], wanted[key], 0.005, where, key)
    if wanted["library"]:
        report.same(got["arr"] is None, wanted["arr"] is None, where, "arr is null")
        for key, value in (wanted["arr"] or {}).items() if got["arr"] else ():
            report.same(got["arr"][key], value, where, f"arr.{key}")
    fields = ("by", "seasons", "viewed")
    report.same(
        [{key: request[key] for key in fields} for request in got["requests"]],
        [{key: request[key] for key in fields} for request in wanted["requests"]],
        where,
        "requests",
    )
    for request, other in zip(got["requests"], wanted["requests"]):
        report.near(epoch(request["at"]), other["at"], 2, where, f"when {other['by']} asked for it")
    torrents = {torrent["hash"]: torrent for torrent in got["torrents"]}
    report.same(sorted(torrents), [torrent["hash"] for torrent in wanted["torrents"]], where, "the torrents")
    for torrent in wanted["torrents"]:
        if other := torrents.get(torrent["hash"]):
            about = f"{where}, torrent {torrent['name']}"
            for key in ("state", "goal_met", "trackers", "indexer", "size", "uploaded"):
                report.same(other.get(key, "missing"), torrent[key], about, key)
            report.near(other["ratio"], torrent["ratio"], 0.005, about, "ratio")
            report.same(bool(other["error"]), torrent["state"] == "error", about, "has an error")


def check_detail(report, got, wanted, where, ids):
    downloads = {clean_path(download["path"]): download for download in got["downloads"]}
    report.same(
        sorted(downloads), sorted(clean_path(d["path"]) for d in wanted["downloads"]), where, "the downloads"
    )
    for download in wanted["downloads"]:
        other = downloads.get(clean_path(download["path"]))
        if not other:
            continue
        about = f"{where}, download {os.path.basename(download['path'])}"
        report.same(other["size"], download["size"], about, "size")
        report.same(sorted(other["torrents"]), download["torrents"], about, "torrents")
        if download["linked_size"] is not None:
            report.same(other["linked_size"], download["linked_size"], about, "linked_size")
        shared = {ids.get(clean_path(path)) for path in download["shared_with"]} - {got["id"]}
        report.same({title["id"] for title in other["shared_with"]}, shared, about, "shared_with")
    check_episodes(report, got, wanted.get("episodes", []), where)
    seasons = {season["number"]: season for season in got["seasons"]}
    if "season_count" in wanted.get("skip", []):
        return
    report.same(
        sorted(seasons), [season["number"] for season in wanted.get("seasons", [])], where, "the seasons"
    )
    for season in wanted.get("seasons", []):
        other = seasons.get(season["number"])
        if not other:
            continue
        about = f"{where}, season {season['number']}"
        for key in ("location", "episode_count", "torrent_count"):
            report.same(other[key], season[key], about, key)
        # Whether a release.nfo belongs to a season isn't said anywhere
        report.near(other["size"], season["size"], 1_000_000, about, "size")
        report.near(other["ratio_min"], season["ratio_min"], 0.005, about, "ratio_min")
        check_watch(report, other["watch"], season["watch"], about)


def check_episodes(report, got, wanted, where):
    """`file_id` must lead to the right file, so each one is found by the path that the ID has."""
    ids = {clean_path(file["path"]): file["file_id"] for file in got["files"]}
    found = {episode["file_id"]: episode for episode in got["episodes"]}
    report.same(len(got["episodes"]), len(wanted), where, "the number of episodes")
    report.same(len(found), len(got["episodes"]), where, "the number of different file_id among the episodes")
    order = [(e["season"] is None, e["season"] or 0, e["episodes"]) for e in got["episodes"]]
    report.check(order == sorted(order), where, "the episodes aren't by season and episode")
    for episode in wanted:
        about = f"{where}, {episode['file_name']}"
        other = found.get(ids.get(clean_path(episode["path"])))
        if not report.check(other is not None, about, "no episode has its file_id"):
            continue
        for key in (
            "season",
            "episodes",
            "title",
            "file_name",
            "size",
            "location",
            "resolution",
        ):
            if key in episode:
                report.same(other[key], episode[key], about, key)
        report.same(sorted(other["torrents"]), episode["torrents"], about, "torrents")
        if "watch" in episode:
            check_watch(report, other["watch"], episode["watch"], about)


def check_file_ids(report, files, where):
    """Two names have the same file_id exactly when they are the same file on the disk."""
    pairs = set()
    for file in files:
        root = SHARE if file["path"].startswith(SHARE + "/") else ARCHIVE
        host = os.path.join(HERE, "data", os.path.basename(root), file["path"][len(root) + 1 :])
        # A name that isn't valid UTF-8 can't be found again from the app's answer
        if "symlink" not in file["state"] and os.path.exists(host):
            pairs.add((file["file_id"], os.stat(host).st_ino))
    ids, inodes = {pair[0] for pair in pairs}, {pair[1] for pair in pairs}
    report.same(
        (len(ids), len(inodes)), (len(pairs), len(pairs)), where, "the number of file_id and of files"
    )


def check_files(report, details):
    """What only the list of files can show, for the cases that are about it."""

    def files(case):
        return (
            [file | {"path": clean_path(file["path"])} for file in details[case]["files"]]
            if case in details
            else []
        )

    def count(case, test, wanted, what):
        report.same(sum(1 for file in files(case) if test(file)), wanted, case, what)

    count(
        "sample-and-subtitles",
        lambda f: f["main"] and "sample" in f["path"].lower(),
        0,
        "samples that count as main files",
    )
    count(
        "extras-in-library",
        lambda f: f["main"] and ("trailer" in f["path"] or "Behind" in f["path"]),
        0,
        "extras that count as main files",
    )
    count(
        "extras-in-library", lambda f: f["main"] and f["place"] == "library", 1, "main files in the library"
    )
    every = [file for detail in details.values() for file in detail["files"]]
    if report.check(all("file_id" in file for file in every), "files", "some have no file_id"):
        for where, detail in details.items():
            check_file_ids(report, detail["files"], where)
        targets = {file["file_id"] for file in files("symlinked") if file["main"]}
        report.same(len(targets), 1, "symlinked", "the number of file_id for the film and the link to it")
    count("symlinked", lambda f: f["state"] == "symlink", 1, "symlinks")
    count("broken-symlink", lambda f: f["state"] == "broken_symlink", 1, "broken symlinks")
    count("cross-seed", lambda f: f["main"] and f["links"] == 3, 3, "names of the film with three links")
    count("name-outside", lambda f: f["main"] and f["links"] == 3, 2, "names of the film with three links")
    count("copied", lambda f: f["state"] == "copy", 1, "copies")
    count(
        "linked-high-ratio",
        lambda f: f["main"] and f["state"] == "linked" and f["links"] == 2,
        2,
        "linked names",
    )
    count("specials-half-watched", lambda f: f["main"] and f["season"] == 0, 4, "files in season 0")
    # Its subtitles have no season in their own name, only in the folder's
    count("season-folder-names", lambda f: f["season"] == 3, 6, "files in season 3")
    count("library-seeding", lambda f: f["place"] == "downloads", 0, "files in the downloads")
    count(
        "mixed-delivery",
        lambda f: f["season"] == 3 and f["place"] == "downloads" and f["main"],
        11,
        "downloaded files in season 3",
    )


def check_status(report, status, expected):
    report.same(status["allow_delete"], True, "status", "allow_delete")
    report.same(status["scan"]["error"], None, "status", "scan.error")
    for name, source in status["sources"].items():
        report.check(source["state"] == "ok", "status", f"{name} is {source['state']}: {source['message']}")
    report.same(status["seeding_goal"], {"min_ratio": 1.0, "min_days": 14}, "status", "seeding_goal")
    report.check(
        status["disks"] and all(0 < d["free"] <= d["total"] and d["name"] for d in status["disks"]),
        "status",
        f"disks is {status['disks']}",
    )
    suggested = [
        {"path": s["path"].rstrip("/"), "kind": s["kind"], "app": s["app"]}
        for s in status["suggested_libraries"]
    ]
    report.same(suggested, expected["suggested_libraries"], "status", "suggested_libraries")


def check_app(report, expected):
    print("The app, compared with the seed")
    wait_ready()
    status = scan()  # The first one may have been before Transmission had settled
    check_status(report, status, expected)
    answer = get("/api/titles")
    report.same(
        [{"name": library["name"], "kind": library["kind"]} for library in answer["libraries"]],
        expected["libraries"],
        "titles",
        "libraries",
    )
    found = titles_by_path()
    report.same(len(found), len(answer["titles"]), "titles", "the number of different paths")
    matched, ids = [], {}
    for wanted in expected["titles"]:
        where = wanted["case"] or wanted["name"] or wanted["paths"][0]
        got = find(wanted, found)
        if report.check(got is not None, where, f"isn't in the app: {wanted['paths'][0]}"):
            matched.append((where, got, wanted))
            ids |= {clean_path(path): got["id"] for path in wanted["paths"]}
    extra = {title["id"] for title in found.values()} - {got["id"] for _, got, _ in matched}
    for path, title in found.items():
        report.check(
            title["id"] not in extra,
            "titles",
            f"{path} shouldn't be a title ({title['kind']}, {title['name']!r})",
        )
    for where, got, wanted in matched:
        check_title(report, got, wanted, where)
        related = wanted["related"] and ids.get(clean_path(wanted["related"]), "missing")
        report.same(got["related_id"], related, where, f"related_id, for {wanted['related']},")
    names = {where: got["sort_name"] for where, got, _ in matched}
    report.same(names.get("linked-low-ratio"), "general", "linked-low-ratio", "sort_name")

    # All the cases, but only some of the generated titles
    chosen = [match for match in matched if match[2]["case"]] + [
        match for match in matched if not match[2]["case"]
    ][:60]
    with ThreadPoolExecutor(8) as pool:
        details = list(pool.map(lambda match: get(f"/api/titles/{match[1]['id']}"), chosen))
    for (where, _, wanted), detail in zip(chosen, details):
        check_detail(report, detail, wanted, where, ids)
    check_files(report, {where: detail for (where, _, _), detail in zip(chosen, details)})


def check_failing_services(report, expected):
    print("The same titles while Plex, Radarr, Sonarr and Seerr fail")

    def summary():
        found = titles_by_path()
        special = {
            clean_path(path)
            for title in expected["titles"]
            if title.get("needs_arr")
            for path in title["paths"]
        }
        return {
            path: (t["location"], t["size"], t["sizes"]) for path, t in found.items() if path not in special
        }

    def asked():
        return {path: title["requests"] for path, title in titles_by_path().items()}

    before, asked_before = summary(), asked()
    try:
        for name in PORTS:
            fake(name, "/_test/fail", {"on": True})
        status = scan()
        report.same(status["scan"]["error"], None, "services failing", "scan.error")
        for name in PORTS:
            report.same(status["sources"][name]["state"], "error", "services failing", f"the state of {name}")
            report.check(status["sources"][name]["message"], "services failing", f"{name} has no message")
        after = summary()
        for path in sorted(before.keys() | after.keys()):
            report.same(after.get(path), before.get(path), "services failing", path)
    finally:
        for name in PORTS:
            fake(name, "/_test/fail", {"on": False})
    status = scan()
    for name in PORTS:
        report.same(status["sources"][name]["state"], "ok", "services back again", f"the state of {name}")
    report.same(summary(), before, "services back again", "the titles")
    report.check(asked() == asked_before, "services back again", "the requests aren't the same as before")


# ---- Deleting ----


class Lab:
    def __init__(self, report, expected):
        self.report = report
        self.expected = expected
        self.cases = {title["case"]: title for title in expected["titles"] if title["case"]}
        self.removed = set()
        self.last_plan = None

    def snapshot(self):
        found = {}

        def walk(folder, name):
            for entry in os.scandir(folder):
                path = f"{name}/{entry.name}"
                stat = entry.stat(follow_symlinks=False)
                if entry.is_dir(follow_symlinks=False):
                    found[path] = ("folder", stat.st_ino)
                    walk(entry.path, path)
                else:
                    target = os.readlink(entry.path) if entry.is_symlink() else None
                    found[path] = ("file", stat.st_ino, stat.st_size, stat.st_mtime_ns, target)

        walk(os.path.join(HERE, "data", "share"), SHARE)
        walk(os.path.join(HERE, "data", "archive"), ARCHIVE)
        return found

    def hashes(self):
        return {torrent["hashString"] for torrent in rpc("torrent-get", fields=["hashString"])["torrents"]}

    def download(self, case, *endings):
        """The seeded downloads of a case, all of them or the ones whose names contain something."""
        downloads = self.cases[case]["downloads"]
        return [
            d
            for d in downloads
            if not endings or any(e.lower() in os.path.basename(d["path"]).lower() for e in endings)
        ]

    def id(self, case):
        title = find(self.cases[case], titles_by_path())
        if title is None:
            raise Failure(f"{case} isn't in the app")
        return title["id"]

    def plan(self, items, places, include_shared=False, only_duplicates=False):
        """`items` has cases, or (case, seasons)."""
        items = [item if isinstance(item, tuple) else (item, None) for item in items]
        body = {
            "items": [{"id": self.id(case), "seasons": seasons} for case, seasons in items],
            "places": places,
            "include_shared": include_shared,
            "only_duplicates": only_duplicates,
        }
        status, plan = post("/api/plan", body)
        if status != 200:
            raise Failure(f"POST /api/plan answered {status}: {plan}")
        self.last_plan = plan
        return plan

    def carry_out(self, plan):
        status, job = post("/api/delete", {"plan_id": plan["id"]})
        if status != 202:
            raise Failure(f"POST /api/delete answered {status}: {job}")
        return self.finished(job)

    @staticmethod
    def finished(job):
        def done():
            current = get(f"/api/jobs/{job['id']}")
            return current if current["state"] != "running" else None

        return until("the job to finish", done, 30)

    def delete(
        self,
        where,
        items,
        places,
        *,
        removes,
        frees,
        torrents=(),
        include_shared=False,
        only_duplicates=False,
        gone=(),
        warns=False,
        shared=None,
        arr=None,
        plex_may_fail=False,
    ):
        """Plans and deletes, and checks that exactly `removes` and everything below it is gone."""
        report = self.report
        before, hashes = self.snapshot(), self.hashes()
        plan = self.plan(items, places, include_shared, only_duplicates)
        report.same(plan["blockers"], [], where, "blockers")
        report.same(plan["freed_bytes"], frees, where, "freed_bytes in the plan")
        report.same({t["hash"] for t in plan["torrents"]}, set(torrents), where, "the torrents in the plan")
        if "library" in places and not only_duplicates:
            self.names_who_asked(where, items, plan)
        if warns:
            levels = [message["level"] for message in plan["messages"]]
            report.check(
                "warning" in levels or "danger" in levels,
                where,
                f"expected a warning, got {plan['messages']}",
            )
        if shared is not None:
            report.same(
                [entry["included"] for entry in plan["shared"]],
                shared,
                where,
                "included for each shared download",
            )
        if arr is not None:
            report.same(
                [(a["app"], a["action"], a["seasons"]) for a in plan["arr"]],
                arr,
                where,
                "the plan for Radarr and Sonarr",
            )
        # Names that aren't valid UTF-8 can't be told apart from the app's answer, so compare them cleaned
        removes = [clean_path(path) for path in removes]
        files = {path for path, entry in before.items() if entry[0] == "file" and self.below(path, removes)}
        report.same(
            {clean_path(f["path"]) for f in plan["files"]},
            {self.printable(path) for path in files},
            where,
            "the files in the plan",
        )
        job = self.carry_out(plan)
        errors = [error for error in job["errors"] if not (plex_may_fail and "Plex" in error)]
        report.same((job["state"], errors), ("done", []), where, "the job")
        report.same(job["freed_bytes"], frees, where, "freed_bytes of the job")
        report.same(job["deleted_files"], len(files), where, "deleted_files")
        report.same(job["removed_torrents"], len(set(torrents)), where, "removed_torrents")
        self.unchanged(where, before, removes)
        report.same(hashes - self.hashes(), set(torrents), where, "the torrents that are gone")
        self.removed |= set(torrents)
        for case in gone:
            try:
                until("it", lambda: find(self.cases[case], titles_by_path()) is None, 5)
            except Failure:
                report.check(False, where, f"{case} is still listed after it was deleted")
        return plan

    def refused(self, where, plan):
        """The plan isn't what would happen any more, so nothing at all may be done, by any step."""
        report = self.report
        report.same(plan["blockers"], [], where, "blockers, before anything changed")
        before, hashes = self.snapshot(), self.hashes()
        written, jobs = self.written(), get("/api/history")["jobs"]
        for which in ("the plan", "the same plan again"):
            status, content = post("/api/delete", {"plan_id": plan["id"]})
            if report.same(status, 409, where, f"the answer to {which}"):
                report.check(content.get("error"), where, f"no error to show: {content}")
            elif status == 202:
                self.finished(content)  # Or it would still be deleting while we look for what is gone
        report.same(len(get("/api/history")["jobs"]), len(jobs), where, "the number of jobs in the history")
        self.unchanged(where, before)
        report.same(self.hashes(), hashes, where, "the torrents")
        report.same(self.written(), written, where, "what Radarr and Sonarr were told to change")

    @staticmethod
    def written():
        return {
            name: [entry for entry in fake(name, "/_test/requests") if entry["method"] != "GET"]
            for name in ("radarr", "sonarr")
        }

    @staticmethod
    def host(path):
        """Where a path in the share is on this machine."""
        return os.path.join(HERE, "data", "share", path[len(SHARE) + 1 :])

    def torrent(self, digest, **wanted):
        """Waits until Transmission is done checking a torrent, and sees that it is as the scenario needs it."""

        def settled():
            fields = ["status", "downloadDir", "percentDone", "files"]
            row = rpc("torrent-get", ids=[digest], fields=fields)["torrents"][0]
            return row if row["status"] not in (1, 2) else None

        row = until("Transmission to check a torrent", settled, 30)
        for key, value in wanted.items():
            if row[key] != value:
                raise Failure(f"{key} in Transmission is {row[key]!r}, and the scenario needs {value!r}")
        return row

    def names_who_asked(self, where, items, plan):
        told = " ".join(message["message"] for message in plan["messages"])
        for item in items:
            case, seasons = item if isinstance(item, tuple) else (item, None)
            for request in self.cases[case]["requests"]:
                if not seasons or not request["seasons"] or set(seasons) & set(request["seasons"]):
                    self.report.check(
                        request["by"] in told,
                        where,
                        f"the plan doesn't say that {request['by']} asked for it",
                    )

    def torrents_forced(self, where, plan):
        place = plan["places"]["torrents"]
        self.report.same(
            (place["selected"], place["forced"], bool(place["reason"])),
            (True, True, True),
            where,
            "torrents selected, forced, with a reason",
        )

    @staticmethod
    def printable(path):
        return clean_path(path.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))

    def below(self, path, folders):
        path = self.printable(path)
        return any(path == folder or path.startswith(folder + "/") for folder in folders)

    def unchanged(self, where, before, removes=()):
        """Everything but `removes` is as it was: path, size, inode, time and symlink target."""
        after = self.snapshot()
        for path, entry in before.items():
            if self.below(path, removes):
                self.report.check(path not in after, where, f"{self.printable(path)} should be gone")
            elif after.get(path) != entry:
                self.report.check(
                    False, where, f"{self.printable(path)} was {entry}, and is now {after.get(path)}"
                )
        for path in after.keys() - before.keys():
            self.report.check(False, where, f"{self.printable(path)} is new")
        self.report.checks += 1


def delete_films(lab):
    cases, sizes = lab.cases, lambda case: lab.cases[case]["sizes"]

    def library(*names):
        return [path for name in names for path in cases[name]["paths"]]

    def entries(*names):
        return [download["path"] for name in names for download in lab.download(name)]

    def torrents(*names):
        return {torrent["hash"] for name in names for torrent in cases[name]["torrents"]}

    yield (
        "library only, of a linked film",
        lambda where: lab.delete(
            where,
            ["linked-high-ratio"],
            ["library"],
            removes=library("linked-high-ratio"),
            frees=sizes("linked-high-ratio")["library_only"],
            warns=True,
        ),
    )
    yield "a linked film from everywhere", lambda where: lab.delete(
        where, ["linked-low-ratio"], EVERYWHERE, removes=library("linked-low-ratio") + entries("linked-low-ratio"), frees=cases["linked-low-ratio"]["size"],
        torrents=torrents("linked-low-ratio"), gone=["linked-low-ratio"], warns=True, arr=[("radarr", "remove", None)],
    )  # fmt: skip

    def downloads_only(where):
        plan = lab.delete(
            where, ["linked-stopped"], ["downloads"], removes=entries("linked-stopped"), frees=sizes("linked-stopped")["downloads_only"],
            torrents=torrents("linked-stopped"), warns=True,
        )  # fmt: skip
        lab.torrents_forced(where, plan)

    yield "downloads only, which takes the torrent too", downloads_only

    def library_seeding(where):
        case = "library-seeding"
        plan = lab.delete(
            where, [case], ["library"], removes=library(case), frees=cases[case]["size"], torrents=torrents(case), gone=[case],
        )  # fmt: skip
        lab.torrents_forced(where, plan)

    yield "library only, of a film that seeds from there", library_seeding
    yield "a film with a hidden folder from the NAS in it", lambda where: lab.delete(
        where, ["never-watched"], ["library"], removes=library("never-watched"), gone=["never-watched"],
        frees=cases["never-watched"]["size"] + cases["never-watched"]["ignored_size"],
    )  # fmt: skip
    yield "a film that Plex has at the same path as we do", lambda where: lab.delete(
        where, ["same-path-in-plex"], EVERYWHERE, removes=library("same-path-in-plex") + entries("same-path-in-plex"),
        frees=cases["same-path-in-plex"]["size"], torrents=torrents("same-path-in-plex"), gone=["same-path-in-plex"],
    )  # fmt: skip
    yield "a cross-seeded film that is only in the downloads", lambda where: lab.delete(
        where, ["downloads-cross-seed"], ["downloads"], removes=entries("downloads-cross-seed"),
        frees=cases["downloads-cross-seed"]["size"], torrents=torrents("downloads-cross-seed"), gone=["downloads-cross-seed"],
    )  # fmt: skip
    yield "a film that is only in the downloads", lambda where: lab.delete(
        where, ["downloads-seeding"], ["downloads", "torrents"], removes=entries("downloads-seeding"), frees=cases["downloads-seeding"]["size"],
        torrents=torrents("downloads-seeding"), gone=["downloads-seeding"],
    )  # fmt: skip
    yield (
        "torrents only, and the files stay",
        lambda where: lab.delete(
            where, ["loose-file"], ["torrents"], removes=[], frees=0, torrents=torrents("loose-file")
        ),
    )

    yield (
        "one film of a trilogy, whose download is kept",
        lambda where: lab.delete(
            where,
            ["trilogy-first"],
            EVERYWHERE,
            removes=library("trilogy-first"),
            frees=sizes("trilogy-first")["library_only"],
            shared=[False],
            warns=True,
        ),
    )
    yield "the other film, which now has the download alone", lambda where: lab.delete(
        where, ["trilogy-second"], EVERYWHERE, removes=library("trilogy-second") + entries("trilogy-second"),
        frees=cases["trilogy-second"]["size"] + sizes("trilogy-first")["linked"] + sizes("trilogy-first")["downloads_only"], torrents=torrents("trilogy-second"),
    )  # fmt: skip
    twice = "two-libraries-linked"
    yield "a film that is in two libraries, freed once", lambda where: lab.delete(
        where, [twice], EVERYWHERE, removes=library(twice) + entries(twice), frees=cases[twice]["size"],
        torrents=torrents(twice), gone=[twice],
    )  # fmt: skip

    def clean_up(case, **more):
        def scenario(where):
            stays, extra = library(case)
            before = titles_by_path()[clean_path(stays)]
            size = cases[case]["extra_size"]
            lab.delete(
                where, [case], ["library"], only_duplicates=True, removes=[extra], frees=size, arr=[], **more
            )

            def merged():
                title = titles_by_path().get(clean_path(stays))
                return title if title and not title["folders"] else None

            after = until("the title to be in one folder", merged, 5)
            for key in ("name", "location", "arr", "related_id"):
                lab.report.same(after[key], before[key], where, f"{key}, afterwards")
            lab.report.same(after["size"], before["size"] - size, where, "size, afterwards")
            hashes = [[torrent["hash"] for torrent in title["torrents"]] for title in (after, before)]
            lab.report.same(*hashes, where, "the torrents, afterwards")

        return scenario

    yield "only the extra folder, in another library", clean_up("two-libraries")
    yield "only the extra folder, which is the one that Plex shows", clean_up("duplicate", warns=True)
    yield "only the extra folder, when the other has one more version", clean_up("duplicate-two-versions")

    def nothing_to_clean(where):
        before = lab.snapshot()
        for case in ("duplicate-with-more", "two-libraries", "cross-seed"):
            plan = lab.plan([case], ["library"], only_duplicates=True)
            lab.report.check(plan["blockers"], where, f"{case} has no blockers")
            status, answer = post("/api/delete", {"plan_id": plan["id"]})
            lab.report.same(status, 409, where, f"the answer for {case}, {answer},")
        lab.unchanged(where, before)

    yield "an extra folder with a version of its own, and films without one", nothing_to_clean

    def symlinked(where):
        base = library("symlinked")[0]
        links = [
            path for path in lab.snapshot() if lab.below(path, [base]) and os.path.islink(lab.host(path))
        ]
        lab.report.same(len(links), 1, where, "the number of symlinks in the library")
        plan = lab.delete(
            where,
            ["symlinked"],
            ["downloads"],
            removes=links + entries("symlinked"),
            frees=cases["symlinked"]["size"] - sizes("symlinked")["library_only"],
            torrents=torrents("symlinked"),
        )
        lab.report.same(
            (plan["places"]["library"]["selected"], plan["places"]["library"]["forced"]),
            (True, True),
            where,
            "library selected, forced",
        )

    yield "downloads of a symlinked film, which takes only the symlink from the library", symlinked
    yield (
        "a cross-seeded film",
        lambda where: lab.delete(
            where,
            ["cross-seed"],
            EVERYWHERE,
            removes=library("cross-seed") + entries("cross-seed"),
            frees=cases["cross-seed"]["size"],
            torrents=torrents("cross-seed"),
        ),
    )
    yield "two torrents with the very same files", lambda where: lab.delete(
        where, ["same-files-two-torrents"], ["downloads"], removes=entries("same-files-two-torrents"), frees=sizes("same-files-two-torrents")["downloads_only"],
        torrents=torrents("same-files-two-torrents"),
    )  # fmt: skip
    yield "a film with a name outside the folders", lambda where: lab.delete(
        where, ["name-outside"], EVERYWHERE, removes=library("name-outside") + entries("name-outside"), warns=True,
        frees=sizes("name-outside")["library_only"] + sizes("name-outside")["downloads_only"], torrents=torrents("name-outside"),
    )  # fmt: skip
    yield (
        "a copied film",
        lambda where: lab.delete(
            where,
            ["copied"],
            EVERYWHERE,
            removes=library("copied") + entries("copied"),
            frees=cases["copied"]["size"],
            torrents=torrents("copied"),
        ),
    )
    invalid = "odd-invalid-utf8"
    odd = [case for case in cases if case.startswith("odd-") and case != invalid]
    yield (
        "a name that isn't valid UTF-8",
        lambda where: lab.delete(
            where,
            [invalid],
            ["library"],
            removes=library(invalid),
            frees=cases[invalid]["size"],
            gone=[invalid],
            plex_may_fail=True,  # Such a name can't be put in an address
        ),
    )
    yield (
        "names with odd characters",
        lambda where: lab.delete(
            where,
            odd,
            EVERYWHERE,
            removes=library(*odd) + entries(*odd),
            frees=sum(cases[case]["size"] for case in odd),
            torrents=torrents(*odd),
            gone=odd,
        ),
    )

    def old_version(where):
        lab.delete(
            where,
            ["old-version"],
            ["downloads", "arr"],
            removes=entries("old-version"),
            frees=cases["old-version"]["size"],
            torrents=torrents("old-version"),
            arr=[],
        )

    yield "an old version, and the new one stays in Radarr", old_version
    yield (
        "a download that isn't finished",
        lambda where: lab.delete(
            where,
            ["downloading"],
            ["downloads"],
            removes=entries("downloading"),
            frees=cases["downloading"]["size"],
            torrents=torrents("downloading"),
            warns=True,
        ),
    )


def delete_series(lab):
    cases = lab.cases

    def season(case, number):
        return next(season for season in cases[case]["seasons"] if season["number"] == number)

    def season_size(case, number):
        return season(case, number)["size"]

    def folder(case, number):
        return season(case, number)["folder"]

    def paths(downloads):
        return [download["path"] for download in downloads]

    def torrents(downloads):
        return {digest for download in downloads for digest in download["torrents"]}

    pack = lab.download("season-packs", "S01")
    yield "one season with its own pack", lambda where: lab.delete(
        where, [("season-packs", [1])], EVERYWHERE, removes=[folder("season-packs", 1), *paths(pack)], frees=season_size("season-packs", 1),
        torrents=torrents(pack), shared=[], arr=[("sonarr", "unmonitor", [1])],
    )  # fmt: skip
    case = "season-folder-names"
    twice = lab.download(case, "S02")
    seeding = {torrent["hash"] for torrent in cases[case]["torrents"]} - torrents(lab.download(case))

    def library_season(where):
        plan = lab.delete(
            where, [(case, [3])], ["library"], removes=[folder(case, 3)], frees=season_size(case, 3), torrents=seeding,
        )  # fmt: skip
        lab.torrents_forced(where, plan)

    yield "a season that seeds from the library, in a folder named like a release", library_season
    yield "a season with a cross-seeded pack", lambda where: lab.delete(
        where, [(case, [2])], EVERYWHERE, removes=[folder(case, 2), *paths(twice)], frees=season_size(case, 2),
        torrents=torrents(twice), shared=[], arr=[("sonarr", "unmonitor", [2])],
    )  # fmt: skip
    whole = lab.download("complete-torrent")
    yield (
        "one season of a torrent with all of them, which is kept",
        lambda where: lab.delete(
            where,
            [("complete-torrent", [1])],
            ["library", "downloads", "torrents"],
            removes=[folder("complete-torrent", 1)],
            frees=0,
            shared=[False],
            warns=True,
        ),
    )
    yield "the next season, and the shared torrent with it", lambda where: lab.delete(
        where, [("complete-torrent", [2])], ["library", "downloads", "torrents"], removes=[folder("complete-torrent", 2), *paths(whole)], include_shared=True,
        frees=season_size("complete-torrent", 1) + season_size("complete-torrent", 2), torrents=torrents(whole), shared=[True], warns=True,
    )  # fmt: skip
    mixed = lab.download("mixed-delivery", "S03")
    yield "a season with both a pack and single episodes", lambda where: lab.delete(
        where, [("mixed-delivery", [3])], EVERYWHERE, removes=[folder("mixed-delivery", 3), *paths(mixed)], frees=season_size("mixed-delivery", 3),
        torrents=torrents(mixed), shared=[], arr=[("sonarr", "unmonitor", [3])],
    )  # fmt: skip
    singles = lab.download("downloads-series-mixed", "S02")
    yield (
        "one season of a series that is only in the downloads",
        lambda where: lab.delete(
            where,
            [("downloads-series-mixed", [2])],
            ["downloads"],
            removes=paths(singles),
            frees=season_size("downloads-series-mixed", 2),
            torrents=torrents(singles),
        ),
    )
    yield "a whole series of loose episodes", lambda where: lab.delete(
        where, ["loose-episodes"], EVERYWHERE, removes=cases["loose-episodes"]["paths"] + paths(lab.download("loose-episodes")), frees=cases["loose-episodes"]["size"],
        torrents=torrents(lab.download("loose-episodes")), gone=["loose-episodes"], arr=[("sonarr", "remove", None)],
    )  # fmt: skip


def refusals(lab):
    report = lab.report

    def used_plan(where):
        before = lab.snapshot()
        report.same(
            post("/api/delete", {"plan_id": lab.last_plan["id"]})[0], 409, where, "the answer to a used plan"
        )
        status, content = post("/api/delete", {"plan_id": "no-such-plan"})
        report.same(status, 409, where, "the answer to an unknown plan")
        report.check(
            isinstance(content, dict) and content.get("error"), where, f"no error to show: {content}"
        )
        lab.unchanged(where, before)

    def other_pages(where):
        before = lab.snapshot()
        plan = lab.plan(["watched-by-another"], ["library"])
        good = {"Content-Type": "application/json", "X-Cleanout": "1"}
        for what, headers in (
            ("without X-Cleanout", {"Content-Type": "application/json"}),
            ("from another site", good | {"Sec-Fetch-Site": "cross-site"}),
            ("as a form", good | {"Content-Type": "text/plain"}),
        ):
            for path, body in (("/api/delete", {"plan_id": plan["id"]}), ("/api/scan", {})):
                status, _ = request(APP + path, body, headers)
                report.check(400 <= status < 500, where, f"POST {path} {what} answered {status}")
        lab.unchanged(where, before)

    def changed_file(where):
        """Another file in its place since the plan was made must survive."""
        case = "watched-by-several"
        plan = lab.plan([case], EVERYWHERE)
        host = lab.host(main_file(plan))
        os.rename(host, host + ".old")
        with open(host, "xb") as file:
            file.truncate(123_456_789)
        lab.refused(where, plan)
        # A new plan has both, so it was only the old one that was refused
        lab.delete(
            where, [case], EVERYWHERE, removes=lab.cases[case]["paths"], frees=lab.cases[case]["size"] + 123_456_789, gone=[case],
        )  # fmt: skip

    def main_file(plan):
        return clean_path(max(plan["files"], key=lambda file: file["size"])["path"])

    def added_torrent(where):
        """Someone starts to seed the files while the dialog is open, in any way the folder can be written."""
        case = "downloads-no-torrent"
        entry = lab.cases[case]["downloads"][0]["path"]
        folder, name = os.path.split(entry)
        size = os.path.getsize(lab.host(f"{entry}/release.nfo"))
        info = {"name": name, "piece length": 2**20, "pieces": zero_pieces(size, 2**20), "private": 1}
        info["files"] = [{"length": size, "path": ["release.nfo"]}]
        metainfo = b64encode(bencode({"info": info})).decode()

        def add(written):
            added = rpc("torrent-add", metainfo=metainfo, paused=True, **{"download-dir": written})
            digest = added["torrent-added"]["hashString"]
            lab.torrent(digest, downloadDir=written, percentDone=1)
            return digest

        for written in (folder, f"{SHARE}/DL//radarr", f"{SHARE}/DL/sonarr/../radarr"):
            plan = lab.plan([case], ["downloads"])
            report.same(plan["torrents"], [], where, "the torrents before one was added")
            digest = add(written)
            lab.refused(f"{where}, in {written}", plan)
            rpc("torrent-remove", ids=[digest], **{"delete-local-data": False})
        digest = add(f"{SHARE}/DL/sonarr/../radarr")
        plan = lab.delete(
            where, [case], ["downloads"], removes=[entry], frees=lab.cases[case]["size"], torrents=[digest], gone=[case],
        )  # fmt: skip
        lab.torrents_forced(where, plan)

    def other_spelling(where):
        """The same folder written in another way. A torrent that isn't recognised would lose its files."""
        for case, written in (
            ("extras-in-library", f"{SHARE}/DL//radarr"),
            ("same-size-download", f"{SHARE}/DL/sonarr/../radarr"),
        ):
            title, about = lab.cases[case], f"{where}, {written}"
            digests = [torrent["hash"] for torrent in title["torrents"]]
            for digest in digests:
                rpc("torrent-set-location", ids=[digest], location=written, move=False)
                lab.torrent(digest, downloadDir=written, percentDone=1)
            plan = lab.delete(
                about, [case], ["downloads"], removes=[download["path"] for download in title["downloads"]],
                frees=title["sizes"]["downloads_only"], torrents=digests,
            )  # fmt: skip
            lab.torrents_forced(about, plan)

    def renamed_in_torrent(where):
        """Transmission renames the file on the disk too, and its name, folder and size stay the same."""
        case = "sample-and-subtitles"
        title = lab.cases[case]
        entry, digest = title["downloads"][0]["path"], title["torrents"][0]["hash"]
        plan = lab.plan([case], EVERYWHERE)
        old = next(
            path for file in plan["files"] if (path := clean_path(file["path"])).startswith(entry + "/")
            and file["size"] == title["main_size"]
        )  # fmt: skip
        inside = f"{os.path.basename(entry)}/{os.path.basename(old)}"
        rpc("torrent-rename-path", ids=[digest], path=inside, name="renamed.mkv")
        names = [file["name"] for file in lab.torrent(digest)["files"]]
        if f"{os.path.basename(entry)}/renamed.mkv" not in names or os.path.exists(lab.host(old)):
            raise Failure(f"Transmission didn't rename the file: {names}")
        lab.refused(where, plan)
        lab.delete(
            where, [case], EVERYWHERE, removes=[*title["paths"], entry], frees=title["size"], torrents=[digest], gone=[case],
        )  # fmt: skip

    def new_hard_link(where):
        """Less would be freed than the plan said, wherever the new name is."""
        case = "marked-as-watched"
        title = lab.cases[case]
        plan = lab.plan([case], EVERYWHERE)
        main = main_file(plan)
        os.makedirs(lab.host(f"{SHARE}/elsewhere"))
        for place, name in (
            ("in the downloads", f"{SHARE}/DL/radarr/Kept.By.Someone.mkv"),
            ("outside the folders", f"{SHARE}/elsewhere/kept.mkv"),
        ):
            plan = lab.plan([case], EVERYWHERE)
            report.same(plan["freed_bytes"], title["size"], where, "freed_bytes before the new link")
            os.link(lab.host(main), lab.host(name))
            lab.refused(f"{where}, {place}", plan)
            if place == "in the downloads":
                os.unlink(lab.host(name))
        lab.delete(
            where, [case], EVERYWHERE, removes=title["paths"], frees=title["size"] - title["main_size"], gone=[case], warns=True,
        )  # fmt: skip

    def dropped_plan(where):
        """What one job deletes can change what the other plans would do."""
        first, second = "half-watched", "not-in-plex"
        plan = lab.plan([second], EVERYWHERE)
        for case in (first, second):
            lab.delete(
                where, [case], EVERYWHERE, removes=lab.cases[case]["paths"], frees=lab.cases[case]["size"], gone=[case],
            )  # fmt: skip
            if case == first:
                lab.refused(where, plan)

    def radarr_fails(where):
        before = lab.snapshot()
        plan = lab.plan(["twice-first"], ["library", "arr"])
        try:
            fake("radarr", "/_test/fail", {"on": True})
            job = lab.carry_out(plan)
        finally:
            fake("radarr", "/_test/fail", {"on": False})
        report.check(
            job["state"] != "done" and job["errors"],
            where,
            f"the job should say that it failed: {job['state']}, {job['errors']}",
        )
        steps = {step["name"]: step["state"] for step in job["steps"]}
        report.same(steps.get("arr"), "failed", where, "the step for Radarr")
        # Whether the library depends on Radarr is up to the app, but what it says must be true
        removed = lab.cases["twice-first"]["paths"] if steps.get("library") == "done" else []
        lab.unchanged(where, before, removed)

    def share_away(where):
        folder = os.path.join(HERE, "data", "share", "movies")
        count = len(titles_by_path())
        try:
            os.rename(folder, folder + ".away")
            status = scan()
            report.check(status["scan"]["error"], where, "the status should have an error")
            report.same(len(titles_by_path()), count, where, "the number of titles")
            code, plan = post(
                "/api/plan",
                {
                    "items": [{"id": lab.id("season-packs"), "seasons": None}],
                    "places": ["library"],
                    "include_shared": False,
                },
            )
            report.check(code >= 400 or plan["blockers"], where, "plans should be blocked")
        finally:
            os.rename(folder + ".away", folder)
        report.same(scan()["scan"]["error"], None, where, "scan.error when it is back")

    def unreadable(where):
        """What can't be read is unknown, not empty. A lost permission fails like a NAS that is slow."""
        folder = os.path.join(HERE, "data", "share", "shows", "Timber Town Tales (2009)", "Season 02")
        count, mode = len(titles_by_path()), os.stat(folder).st_mode
        try:
            os.chmod(folder, 0)
            report.check(scan()["scan"]["error"], where, "the status should have an error")
            report.same(len(titles_by_path()), count, where, "the number of titles")
        finally:
            os.chmod(folder, mode)
        report.same(scan()["scan"]["error"], None, where, "scan.error when it can be read again")

    def transmission_down(where):
        before = lab.snapshot()
        try:
            compose("stop", "transmission")
            plan = lab.plan(["two-versions"], ["library", "downloads", "torrents"])
            report.check(plan["blockers"], where, "the plan should be blocked")
            report.check(
                not plan["places"]["downloads"]["available"] and plan["places"]["downloads"]["reason"],
                where,
                f"downloads shouldn't be available: {plan['places']['downloads']}",
            )
            status, _ = post("/api/delete", {"plan_id": plan["id"]})
            report.check(400 <= status < 500, where, f"deleting with a blocked plan answered {status}")
            lab.unchanged(where, before)
            plan = lab.plan(["two-versions"], ["library"])
            report.same(plan["blockers"], [], where, "blockers for the library only")
            report.same(lab.carry_out(plan)["state"], "done", where, "the job for the library only")
            lab.unchanged(where, before, lab.cases["two-versions"]["paths"])
        finally:
            compose("up", "-d", "--wait", "--no-recreate", "transmission")

    yield "requests from other pages", other_pages
    yield "a file that changed after the plan", changed_file
    yield "a plan can be used once", used_plan  # The one from the deletion right before
    yield "a torrent that was added after the plan", added_torrent
    yield "a file that was renamed in its torrent after the plan", renamed_in_torrent
    yield "a hard link that was made after the plan", new_hard_link
    yield "a plan from before another one was carried out", dropped_plan
    yield "a torrent whose folder is written in another way", other_spelling
    yield "Radarr fails on the way", radarr_fails
    yield "the share is away", share_away
    yield "a folder that can't be read", unreadable
    yield "Transmission is down", transmission_down


def check_requests(report, lab, groups):
    """What the app asked the fakes to do."""
    with ThreadPoolExecutor(len(PORTS)) as pool:
        logs = dict(zip(PORTS, pool.map(lambda name: fake(name, "/_test/requests"), PORTS)))
    for name, log in logs.items():
        report.check(
            not any(entry["secret_in_url"] for entry in log),
            name,
            "got its secret in the address, where it ends up in logs",
        )
    written = [entry for entry in logs["seerr"] if entry["method"] != "GET"]
    report.check(not written, "seerr", f"is only to be read: {written}")
    for name, option in (("radarr", "addImportExclusion"), ("sonarr", "addImportListExclusion")):
        deleted = [entry for entry in logs[name] if entry["method"] == "DELETE"]
        if {"radarr": "films", "sonarr": "series"}[name] in groups:
            report.check(deleted, name, "was never asked to remove anything")
        for entry in deleted:
            report.check(
                entry["query"].get("deleteFiles", "false").lower() != "true",
                name,
                f"was told to delete files: {entry}",
            )
            report.same(entry["query"].get(option, "").lower(), "true", name, option)
    if "films" in groups:
        check_films_requests(report, lab, logs)
    if "series" in groups:
        check_series_requests(report, lab, logs)


def check_films_requests(report, lab, logs):
    path = f"/api/v3/movie/{lab.cases['upgraded']['arr_id']}"
    gone = any(entry["method"] == "DELETE" and entry["path"] == path for entry in logs["radarr"])
    report.check(not gone, "old-version", "the film was removed from Radarr with its old version")
    # The fake drops what it can't find when it is asked to scan, so this shows that the app asked well
    plex = ["X-Plex-Token: dev-plex-token", "Accept: application/json"]
    for section, gone in (
        (1, ("linked-high-ratio", "linked-low-ratio", "symlinked", "library-seeding")),
        (3, ("same-path-in-plex",)),
    ):
        films = fake("plex", f"/library/sections/{section}/all?type=1", headers=plex)
        names = [film["title"] for film in films["MediaContainer"]["Metadata"]]
        for case in gone:
            report.check(lab.cases[case]["name"] not in names, case, "is still in Plex")
    refreshed = [entry["query"].get("path") for entry in logs["plex"] if entry["path"].endswith("/refresh")]
    report.check(
        any(path and path.startswith("/movies") for path in refreshed),
        "plex",
        f"wasn't asked to scan the folder of a film: {refreshed}",
    )


def check_series_requests(report, lab, logs):
    changes = [entry for entry in logs["sonarr"] if entry["method"] == "PUT"]
    for case, season in (("season-packs", 1), ("mixed-delivery", 3)):
        path = f"/api/v3/series/{lab.cases[case]['arr_id']}"
        last = next((entry["body"] for entry in reversed(changes) if entry["path"] == path), None)
        if report.check(last, case, "the season wasn't unmonitored in Sonarr"):
            unmonitored = [s["seasonNumber"] for s in last["seasons"] if not s["monitored"]]
            report.same(
                (unmonitored, last["monitored"]),
                ([season], True),
                case,
                "unmonitored seasons, and the series itself",
            )


GROUPS = {"films": delete_films, "series": delete_series, "refusals": refusals}


def check_delete(report, expected, groups):
    wait_ready()
    lab = Lab(report, expected)
    for name in PORTS:
        fake(name, "/_test/reset", {})
    for group in groups:
        for where, scenario in GROUPS[group](lab):
            print(f"Deleting: {where}", flush=True)
            started = time.monotonic()
            try:
                scenario(where)
            except (Failure, OSError, KeyError, TypeError) as failure:
                report.check(False, where, f"stopped with {type(failure).__name__}: {failure}")
            print(f"  {time.monotonic() - started:.1f} s")
    check_requests(report, lab, groups)
    check_stack(report, expected, lab.removed)
    print("The data has changed now. `just reset` makes it new.")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--delete", nargs="*", choices=GROUPS, metavar="GROUP", help=", ".join(GROUPS))
    parser.add_argument("--stack", action="store_true")
    options = parser.parse_args()
    with open(os.path.join(HERE, "data", "expected.json"), encoding="utf-8") as file:
        expected = json.load(file)
    hosts = {host for torrent in expected["torrents"] for host in torrent["trackers"]}
    request.secrets = [*expected["passkeys"], "/announce", *(f"//{host}" for host in hosts)]
    report = Report()
    started = time.monotonic()
    try:
        if options.delete is not None:
            check_delete(report, expected, options.delete or list(GROUPS))
        else:
            check_stack(report, expected)
            if options.stack:
                check_fakes(report)
            else:
                check_app(report, expected)
                check_failing_services(report, expected)
        if not options.stack:
            check_leaks(report)
    except (Failure, OSError) as failure:
        report.check(False, "verify", f"stopped with {type(failure).__name__}: {failure}")
    result = (
        f"{report.problems} of {report.checks} checks failed"
        if report.problems
        else f"All {report.checks} checks passed"
    )
    print(f"{result}, in {time.monotonic() - started:.0f} s")
    sys.exit(1 if report.problems else 0)


if __name__ == "__main__":
    main()
