"""The HTTP side: the API, the built page, and the headers that keep other web pages out."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .state import Problem, State
from .text import to_json

log = logging.getLogger(__name__)

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class JsonResponse(Response):
    """Can write names that aren't valid UTF-8."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return content if isinstance(content, bytes) else to_json(content)


class PlanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    seasons: list[int] | None


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[PlanItem] = Field(max_length=10_000)
    places: list[Literal["library", "downloads", "torrents", "arr"]]
    include_shared: bool
    only_duplicates: bool = False


class DeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str


class Guard:
    """Refuses requests that other web pages can make the browser send, and adds the security headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                if scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if problem := self._refuse(scope):
            await _error(403, problem)(scope, receive, send_with_headers)
        else:
            await self.app(scope, receive, send_with_headers)

    @staticmethod
    def _refuse(scope: Scope) -> str | None:
        headers = Headers(scope=scope)
        site = headers.get("sec-fetch-site")
        if scope["method"] in ("GET", "HEAD", "OPTIONS"):
            # "none" is when somebody types the address. Links to the page itself may come from anywhere
            if scope["path"].startswith("/api/") and site not in (None, "same-origin", "none"):
                return "Requests from other web pages are refused."
            return None
        if site not in (None, "same-origin"):
            return "Requests from other web pages are refused."
        if headers.get("x-cleanout") != "1":
            return "The header X-Cleanout: 1 is missing."
        if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            return "The Content-Type must be application/json."
        return None


class Page(StaticFiles):
    """The built page. Unknown paths get it too, since it has addresses of its own."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        is_asset = path.startswith("assets/")
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or is_asset:
                raise
            response = await super().get_response("index.html", scope)
        # Files in assets/ have a hash in their name, so they never change
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if is_asset else "no-cache"
        return response


def _error(status: int, message: str) -> JsonResponse:
    return JsonResponse({"error": message}, status)


def create_app(state: State, static_folder: str) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state.start()
        yield
        state.stop()

    # The generated documentation loads scripts from elsewhere, which the page's policy refuses
    app = FastAPI(title="Cleanout", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
    app.add_middleware(Guard)

    @app.exception_handler(Problem)
    def on_problem(request: Request, error: Problem) -> Response:
        return _error(error.status, str(error))

    @app.exception_handler(RequestValidationError)
    def on_invalid(request: Request, error: RequestValidationError) -> Response:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"][1:])
        return _error(400, f"The request isn't valid: {where}: {first['msg']}")

    @app.exception_handler(HTTPException)
    def on_http(request: Request, error: HTTPException) -> Response:
        return _error(error.status_code, "There is nothing here." if error.status_code == 404 else str(error.detail))

    @app.exception_handler(Exception)
    def on_crash(request: Request, error: Exception) -> Response:
        # The server logs the traceback
        return _error(500, "Something unexpected went wrong. The log says more.")

    # Not async, so that they run in threads: a plan waits for the disk

    @app.get("/healthz")
    def health() -> Response:
        return JsonResponse({"ok": True})

    @app.get("/api/status")
    def status() -> Response:
        return JsonResponse(state.status_view())

    @app.post("/api/scan")
    def scan() -> Response:
        state.request_scan()
        return JsonResponse(state.status_view(), 202)

    @app.get("/api/titles")
    def titles() -> Response:
        return JsonResponse(state.titles_json())

    @app.get("/api/titles/{id_}")
    def title(id_: str) -> Response:
        return JsonResponse(state.detail(id_))

    @app.post("/api/plan")
    def plan(body: PlanRequest) -> Response:
        items = [(item.id, None if item.seasons is None else frozenset(item.seasons)) for item in body.items]
        return JsonResponse(state.plan(items, body.places, body.include_shared, body.only_duplicates))

    @app.post("/api/delete")
    def delete(body: DeleteRequest) -> Response:
        return JsonResponse(state.start_delete(body.plan_id), 202)

    @app.get("/api/jobs/{id_}")
    def job(id_: str) -> Response:
        return JsonResponse(state.job_view(id_))

    @app.get("/api/history")
    def history() -> Response:
        return JsonResponse(state.history_view())

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown(path: str) -> Response:
        return _error(404, "There is nothing here.")

    if Path(static_folder, "index.html").is_file():
        app.mount("/", Page(directory=static_folder, html=True))
    else:
        log.warning("There is no built page in %s, so only the API works", static_folder)
    return app
