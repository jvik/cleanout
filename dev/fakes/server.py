"""Fake Plex, Radarr, Sonarr and Seerr, and the trackers Transmission announces to.

They answer like the real APIs, as far as Cleanout uses them. What they serve comes from the JSON
files that dev/seed.py writes, and changes are kept in memory only.

For tests, each of the four also has:
  GET  /_test/requests           every request it got, oldest first
  POST /_test/fail {"on": true}  answer 503 to everything until it is turned off
  POST /_test/reset              read the JSON file again, and forget requests and failures
"""

import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

DATA = os.environ.get("FAKES_DATA", "/fakes-data")


class Service:
    def __init__(self, name):
        self.name = name
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        with open(os.path.join(DATA, f"{self.name}.json"), encoding="utf-8") as file:
            self.state = json.load(file)
        self.requests = []
        self.failing = False


class Handler(BaseHTTPRequestHandler):
    service = None  # Set on the subclass made for each port
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send(self, status, body=b"", content_type="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            return self.send(400, {"message": "The body isn't JSON"})
        self.multi = parse_qs(url.query, True)
        query = {key: values[-1] for key, values in self.multi.items()}
        service = self.service
        with service.lock:
            if url.path.startswith("/_test/"):
                return self.test(url.path, body)
            entry = {
                "at": time.time(),
                "method": self.command,
                "path": url.path,
                "query": query,
                "body": body,
            }
            # A secret in the address ends up in logs, so a test may want to know that it was there
            entry["secret_in_url"] = any(
                key.lower() in ("x-plex-token", "apikey", "x-api-key") for key in query
            )
            service.requests.append(entry)
            if service.failing:
                return self.send(503, {"message": "Failing because a test asked for it"})
            return self.respond(url.path, query, body)

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def test(self, path, body):
        if path == "/_test/requests":
            return self.send(200, self.service.requests)
        if path == "/_test/fail" and self.command == "POST":
            self.service.failing = bool((body or {}).get("on"))
            return self.send(200, {"failing": self.service.failing})
        if path == "/_test/reset" and self.command == "POST":
            self.service.reset()
            return self.send(200, {})
        return self.send(404, {"message": "No such test endpoint"})


# ---- Plex ----


def to_xml(container):
    """Plex answers with XML unless asked for JSON, with the same names as attributes."""

    def build(tag, value):
        element = ElementTree.Element(tag)
        for key, item in value.items():
            if isinstance(item, list):
                for child in item:
                    name = key
                    if key == "Metadata":
                        name = "Directory" if child.get("type") == "show" else "Video"
                    element.append(build(name, child))
            else:
                element.set(key, str(int(item) if isinstance(item, bool) else item))
        return element

    return ElementTree.tostring(build("MediaContainer", container), encoding="utf-8", xml_declaration=True)


class PlexHandler(Handler):
    def respond(self, path, query, body):
        state = self.service.state
        token = self.headers.get("X-Plex-Token") or query.get("X-Plex-Token")
        if path == "/identity":  # The only one the real server answers without a token
            return self.container(
                {"size": 0, "claimed": True, "machineIdentifier": "cleanout-dev", "version": "1.42.2.10156"}
            )
        if token != state["token"]:
            return self.send(401, b"<html><head><title>Unauthorized</title></head></html>", "text/html")
        if path == "/accounts":
            return self.container(
                {"identifier": "com.plexapp.system.accounts"}, "Account", state["accounts"], query
            )
        if path == "/library/sections":
            return self.container(
                {"title1": "Plex Library"}, "Directory", [self.directory(s) for s in state["sections"]], query
            )
        if path == "/status/sessions/history/all":
            return self.history(query)
        if match := re.fullmatch(r"/library/sections/(\w+)/(all|refresh)", path):
            section = next((s for s in state["sections"] if s["key"] == match[1]), None)
            if section is not None:
                if match[2] == "refresh":
                    return self.refresh(section, query.get("path"))
                return self.section(section, query)
        return self.send(404, b"<html><head><title>Not Found</title></head></html>", "text/html")

    def directory(self, section):
        return {
            "key": section["key"],
            "type": section["type"],
            "title": section["title"],
            "agent": "tv.plex.agents.series" if section["type"] == "show" else "tv.plex.agents.movie",
            "language": "en-US",
            "uuid": f"cleanout-dev-{section['key']}",
            "refreshing": False,
            "Location": [{"id": int(section["key"]), "path": section["path"]}],
        }

    def history(self, query):
        entries = self.service.state["history"]
        for key in ("accountID", "librarySectionID"):
            if key in query:
                entries = [entry for entry in entries if str(entry.get(key)) == query[key]]
        # The real server writes the comparison as part of the name: viewedAt>=123
        if "viewedAt>" in query:
            entries = [entry for entry in entries if entry["viewedAt"] >= int(query["viewedAt>"])]
        if "viewedAt<" in query:
            entries = [entry for entry in entries if entry["viewedAt"] <= int(query["viewedAt<"])]
        entries = sorted(
            entries, key=lambda entry: entry["viewedAt"], reverse=query.get("sort") == "viewedAt:desc"
        )
        return self.container({}, "Metadata", entries, query)

    def section(self, section, query):
        kind = query.get("type", "2" if section["type"] == "show" else "1")
        items = section["items"].get(kind, [])
        if kind == "2":
            items = [show | self.counts(section, show) for show in items]
        if query.get("includeGuids") != "1":  # The IDs at TMDB and TVDB, which it leaves out unless asked
            items = [{key: value for key, value in item.items() if key != "Guid"} for item in items]
        extra = {
            "allowSync": True,
            "librarySectionID": int(section["key"]),
            "librarySectionTitle": section["title"],
            "viewGroup": section["type"],
        }
        return self.container(extra, "Metadata", items, query)

    def counts(self, section, show):
        episodes = [e for e in section["items"]["4"] if e["grandparentRatingKey"] == show["ratingKey"]]
        return {
            "leafCount": len(episodes),
            "viewedLeafCount": sum(1 for episode in episodes if episode.get("viewCount")),
            "childCount": len({episode["parentIndex"] for episode in episodes}),
        }

    def refresh(self, section, path):
        def remains(item):
            files = [part["file"] for media in item["Media"] for part in media["Part"]]
            if path and not any(file == path or file.startswith(path.rstrip("/") + "/") for file in files):
                return True
            return any(os.path.exists(section["local_path"] + file[len(section["path"]) :]) for file in files)

        items = section["items"]
        for kind in ("1", "4"):
            if kind in items:
                items[kind] = [item for item in items[kind] if remains(item)]
        if "2" in items:
            shows = {episode["grandparentRatingKey"] for episode in items["4"]}
            items["2"] = [show for show in items["2"] if show["ratingKey"] in shows]
        return self.send(200, b"", "text/html")

    def container(self, extra, name=None, items=None, query=None):
        container = dict(extra)
        if items is not None:
            start = self.headers.get("X-Plex-Container-Start") or query.get("X-Plex-Container-Start")
            size = self.headers.get("X-Plex-Container-Size") or query.get("X-Plex-Container-Size")
            page = items
            if start is not None or size is not None:
                first = int(start or 0)
                page = items[first : None if size is None else first + int(size)]
                container |= {"offset": first, "totalSize": len(items)}
            container["size"] = len(page)
            if page:  # Like the real server, leave the list out when it is empty
                container[name] = page
        if "application/json" in self.headers.get("Accept", ""):
            return self.send(200, {"MediaContainer": container})
        return self.send(200, to_xml(container), "text/xml;charset=utf-8")


# ---- Radarr and Sonarr ----


class ArrHandler(Handler):
    resource = None
    file_resource = None
    includes = {}
    events = {}

    def respond(self, path, query, body):
        state = self.service.state
        if (self.headers.get("X-Api-Key") or query.get("apikey")) != state["api_key"]:
            return self.send(401, {"error": "Unauthorized"})
        if match := re.fullmatch(rf"/api/v3/{self.resource}/(\d+)", path):
            return self.one(int(match[1]), query, body)
        if self.command != "GET":
            return self.send(405)
        if path == "/api/v3/system/status":
            name = self.service.name.capitalize()
            return self.send(
                200, {"appName": name, "instanceName": name, "version": state["version"], "isDocker": True}
            )
        if path == f"/api/v3/{self.resource}":
            return self.send(200, state["items"])
        if path == "/api/v3/rootfolder":
            return self.send(200, state["root_folders"])
        if path in (f"/api/v3/{self.file_resource}", "/api/v3/episode") and path.rsplit("/", 1)[1] in state:
            parent = f"{self.resource}Id"
            if parent not in query:
                return self.send(400, {"message": f"{parent} must be provided"})
            rows = state[path.rsplit("/", 1)[1]]
            return self.send(200, [row for row in rows if str(row[parent]) == query[parent]])
        if path == "/api/v3/history":
            return self.history_page(query)
        if path == "/api/v3/history/since":
            return self.history_since(query)
        return self.send(404, {"message": "NotFound"})

    def one(self, number, query, body):
        items = self.service.state["items"]
        item = next((item for item in items if item["id"] == number), None)
        if item is None:
            return self.send(
                404, {"message": "NotFound", "description": f"{self.resource} {number} does not exist"}
            )
        if self.command == "GET":
            return self.send(200, item)
        if self.command == "DELETE":
            if query.get("deleteFiles", "false").lower() == "true":
                print(
                    f"!!!! {self.service.name} WAS TOLD TO DELETE FILES: {self.path} !!!!",
                    file=sys.stderr,
                    flush=True,
                )
            items.remove(item)
            # The real ones delete a title's history with it
            state = self.service.state
            state["history"] = [row for row in state["history"] if row[f"{self.resource}Id"] != number]
            return self.send(200, {})
        if self.command == "PUT":
            # The real one replaces the series with the body, so a client that sends only what it
            # changed must fail here too
            needed = ("id", "title", "path", "qualityProfileId")
            missing = [key for key in needed if not (body or {}).get(key)]
            if missing or body["id"] != number:
                return self.send(
                    400,
                    [{"propertyName": key, "errorMessage": "must not be empty"} for key in missing or ["id"]],
                )
            items[items.index(item)] = body
            return self.send(202, body)
        return self.send(405)

    def expand(self, row, query):
        """Adds the movie, series or episode to a history row when asked for it."""
        state = self.service.state
        row = dict(row)
        for option, (key, source, id_field) in self.includes.items():
            if query.get(option, "false").lower() == "true":
                found = next((item for item in state[source] if item["id"] == row[id_field]), None)
                if found:
                    row[key] = found
        return row

    def history_page(self, query):
        rows = self.service.state["history"]
        wanted = [
            value
            for values in (self.multi.get("eventType"), self.multi.get("eventType[]"))
            for value in values or []
        ]
        if wanted:
            try:  # Numbers only here, unlike in /since
                numbers = {int(value) for value in wanted}
            except ValueError:
                return self.send(400, {"message": "The value for eventType is not valid"})
            rows = [row for row in rows if self.events[row["eventType"]] in numbers]
        if query.get("downloadId"):
            rows = [row for row in rows if row.get("downloadId") == query["downloadId"]]
        direction = query.get("sortDirection", "descending")
        rows = sorted(rows, key=lambda row: (row["date"], row["id"]), reverse=direction != "ascending")
        page, size = max(int(query.get("page", 1)), 1), int(query.get("pageSize", 10))
        records = [self.expand(row, query) for row in rows[(page - 1) * size : page * size]]
        return self.send(
            200,
            {
                "page": page,
                "pageSize": size,
                "sortKey": query.get("sortKey", "date"),
                "sortDirection": "ascending" if direction == "ascending" else "descending",
                "totalRecords": len(rows),
                "records": records,
            },
        )

    def history_since(self, query):
        rows = self.service.state["history"]
        # A date that is left out is year 1 in the real ones, so everything comes back
        date = query.get("date", "")[:19]
        wanted = query.get("eventType")
        rows = [
            self.expand(row, query)
            for row in rows
            if row["date"][:19] >= date
            and (
                wanted is None
                or wanted.lower() in (row["eventType"].lower(), str(self.events[row["eventType"]]))
            )
        ]
        return self.send(200, sorted(rows, key=lambda row: row["date"]))


class RadarrHandler(ArrHandler):
    resource = "movie"
    file_resource = "moviefile"
    includes = {"includeMovie": ("movie", "items", "movieId")}
    events = {
        "unknown": 0,
        "grabbed": 1,
        "downloadFolderImported": 3,
        "downloadFailed": 4,
        "movieFileDeleted": 6,
    }
    events |= {"movieFolderImported": 7, "movieFileRenamed": 8, "downloadIgnored": 9}


class SonarrHandler(ArrHandler):
    resource = "series"
    file_resource = "episodefile"
    includes = {
        "includeSeries": ("series", "items", "seriesId"),
        "includeEpisode": ("episode", "episode", "episodeId"),
    }
    events = {
        "unknown": 0,
        "grabbed": 1,
        "seriesFolderImported": 2,
        "downloadFolderImported": 3,
        "downloadFailed": 4,
    }
    events |= {"episodeFileDeleted": 5, "episodeFileRenamed": 6, "downloadIgnored": 7}


# ---- Seerr ----


class SeerrHandler(Handler):
    def respond(self, path, query, body):
        state = self.service.state
        if self.command != "GET":
            print(
                f"!!!! SEERR IS ONLY TO BE READ: {self.command} {self.path} !!!!", file=sys.stderr, flush=True
            )
            return self.send(405, {"message": "Only reading is faked"})
        if path == "/api/v1/status":  # The only one of these that the real one answers without a key
            return self.send(
                200, {"version": state["version"], "commitTag": "local", "restartRequired": False}
            )
        if self.headers.get("X-Api-Key") != state["api_key"]:
            return self.send(
                403, {"status": 403, "error": "You do not have permission to access this endpoint"}
            )
        if path == "/api/v1/request":
            return self.page(state["requests"], query)
        return self.send(404, {"message": "not found", "errors": []})

    def page(self, rows, query):
        size, skip = int(query.get("take") or 10), int(query.get("skip") or 0)
        field = {"added": "createdAt", "modified": "updatedAt"}.get(query.get("sort"), "id")
        newest = query.get("sortDirection") != "asc"
        rows = sorted(rows, key=lambda row: (row[field], row["id"]), reverse=newest)
        info = {
            "pages": -(-len(rows) // size),
            "pageSize": size,
            "results": len(rows),
            "page": -(-skip // size) + 1,
        }
        return self.send(200, {"pageInfo": info, "results": rows[skip : skip + size]})


# ---- Trackers ----


class TrackerHandler(BaseHTTPRequestHandler):
    """Keeps Transmission content: no peers, and one tracker that doesn't know its torrents."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if not urlsplit(self.path).path.endswith("/announce"):
            body = b"d5:filesdee"
        elif host.startswith("gone."):
            reason = b"Unregistered torrent"
            body = b"d14:failure reason%d:%se" % (len(reason), reason)
        else:
            body = b"d8:completei1e10:incompletei0e8:intervali3600e5:peers0:e"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    servers = [ThreadingHTTPServer(("", 80), TrackerHandler)]
    for name, port, base in (
        ("plex", 32400, PlexHandler),
        ("radarr", 7878, RadarrHandler),
        ("sonarr", 8989, SonarrHandler),
        ("seerr", 5055, SeerrHandler),
    ):
        if not os.path.exists(os.path.join(DATA, f"{name}.json")):  # Data from an older seed
            print(f"There is no {name}.json, so no fake {name} either", file=sys.stderr, flush=True)
            continue
        handler = type(f"{name}Handler", (base,), {"service": Service(name)})
        servers.append(ThreadingHTTPServer(("", port), handler))
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print("The fakes are ready", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
