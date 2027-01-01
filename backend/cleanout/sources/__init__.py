"""The services that know things about the files. Each is optional, and each can be down."""

from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import Service

TIMEOUT = httpx.Timeout(60, connect=5)


class SourceError(Exception):
    """A service didn't do what it was asked. The message is for people."""


class HttpSource:
    """What the clients have in common: one connection pool, and errors that a person understands."""

    label = ""

    def __init__(
        self,
        service: Service,
        headers: dict[str, str] | None = None,
        auth: httpx.BasicAuth | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.service = service
        self.path_map = service.path_map
        self._client = httpx.Client(
            headers={"Accept": "application/json", **(headers or {})},
            auth=auth,
            timeout=TIMEOUT,
            verify=service.verify_tls,
            transport=transport,
        )

    @property
    def _place(self) -> str:
        # Not the whole URL, which could have a password in it
        parts = urlsplit(self.service.url)
        return f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else "")

    def request(self, method: str, path: str = "", **options: Any) -> httpx.Response:
        """The answer, whatever its status is."""
        try:
            return self._client.request(method, self.service.url + path, **options)
        except httpx.TimeoutException as error:
            raise SourceError(f"{self.label} at {self._place} didn't answer in time.") from error
        except httpx.HTTPError as error:
            raise SourceError(f"Can't connect to {self.label} at {self._place}: {error}") from error

    def check(self, response: httpx.Response) -> httpx.Response:
        status = response.status_code
        if status in (401, 403):
            raise SourceError(f"{self.label} refused the login (HTTP {status}). Check {self.credentials}.")
        if 300 <= status < 400:
            raise SourceError(
                f"{self.label} sent us somewhere else (HTTP {status}). Check the URL in the configuration."
            )
        if status >= 400:
            raise SourceError(f"{self.label} answered with an error (HTTP {status}).")
        return response

    credentials = "the API key"

    def json(self, method: str, path: str = "", **options: Any) -> Any:
        return self.decode(self.check(self.request(method, path, **options)))

    def decode(self, response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as error:
            raise SourceError(f"{self.label} didn't answer with JSON. Is {self._place} the right address?") from error
