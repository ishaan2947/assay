"""A polite HTTP client: paced, retrying, and careful never to leak a credential into a log."""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)
# httpx logs every URL in full, query string and all. ASSAY says what it is doing in its own words.
logging.getLogger("httpx").setLevel(logging.WARNING)

RETRYABLE = frozenset({408, 425, 429, 500, 502, 503, 504})
_MAX_WAIT_SECONDS = 60.0


class ProviderError(RuntimeError):
    """A data provider could not give a usable answer."""

    def __init__(
        self, provider: str, message: str, status: int | None = None, body: str = ""
    ) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status
        self.body = body  # For telling refusals apart. Never logged.


class NotFoundError(ProviderError):
    """The provider answered, and the answer is that there is nothing there."""


class Pacer:
    """Spaces requests evenly across threads so a provider's rate limit is never exceeded."""

    def __init__(
        self,
        per_second: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = 1.0 / per_second
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + self._interval
        if slot > now:
            self._sleep(slot - now)

    def hold(self, seconds: float) -> None:
        """Push every thread's next request back, used when a provider asks us to slow down."""
        with self._lock:
            self._next = max(self._next, self._clock() + seconds)


def _where(url: str) -> str:
    """A URL safe to log: host and path only, never the query string."""
    parts = urlsplit(url)
    return f"{parts.netloc}{parts.path}"


class PoliteClient:
    """Shared, thread-safe client for one provider."""

    def __init__(
        self,
        provider: str,
        *,
        headers: Mapping[str, str] | None = None,
        per_second: float = 5.0,
        timeout: float = 30.0,
        attempts: int = 4,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = provider
        self._attempts = attempts
        self._sleep = sleep
        self._pacer = Pacer(per_second, sleep=sleep)
        self._client = httpx.Client(
            headers=dict(headers or {}),
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send a request, retrying only failures that a retry can fix."""
        return self._retry(
            url,
            lambda: self._client.request(method, url, params=params, json=json, headers=headers),
        )

    def _retry(self, url: str, send: Callable[[], httpx.Response]) -> httpx.Response:
        problem = "no attempt made"
        for attempt in range(1, self._attempts + 1):
            self._pacer.wait()
            wait = min(_MAX_WAIT_SECONDS, 2.0 ** (attempt - 1)) * (0.75 + random.random() / 2)  # noqa: S311
            try:
                response = send()
            except httpx.TransportError as error:
                problem = type(error).__name__
            else:
                if response.is_success:
                    return response
                if response.status_code == 404:
                    raise NotFoundError(self.provider, f"nothing at {_where(url)}", 404)
                if response.status_code not in RETRYABLE:
                    raise ProviderError(
                        self.provider,
                        f"HTTP {response.status_code} from {_where(url)}",
                        response.status_code,
                        response.text[:4000],
                    )
                problem = f"HTTP {response.status_code}"
                asked = response.headers.get("retry-after", "")
                if asked.isdigit():
                    wait = min(_MAX_WAIT_SECONDS, float(asked))
                if response.status_code == 429:
                    self._pacer.hold(wait)
            if attempt < self._attempts:
                log.debug("%s: %s, retrying %s", self.provider, problem, _where(url))
                self._sleep(wait)
        raise ProviderError(
            self.provider, f"{problem} from {_where(url)} after {self._attempts} attempts"
        )

    def save(self, url: str, path: Path) -> None:
        """Stream a large file to disk. It gets its own name only once all of it has arrived."""
        partial = path.with_name(f"{path.name}.part")
        path.parent.mkdir(parents=True, exist_ok=True)

        def download() -> httpx.Response:
            with self._client.stream("GET", url) as response:
                if response.is_success:
                    with partial.open("wb") as out:
                        for piece in response.iter_bytes(1 << 20):
                            out.write(piece)
                else:
                    response.read()
                return response

        self._retry(url, download)
        partial.replace(path)

    def get_bytes(self, url: str, params: Mapping[str, Any] | None = None) -> bytes:
        return self.request("GET", url, params=params).content

    def get_text(self, url: str, params: Mapping[str, Any] | None = None) -> str:
        return self.request("GET", url, params=params).text

    def get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        response = self.request("GET", url, params=params)
        try:
            return response.json()
        except ValueError as error:
            raise ProviderError(self.provider, f"unreadable JSON from {_where(url)}") from error


def in_parallel[T, R](work: Callable[[T], R], items: Iterable[T], workers: int = 8) -> list[R]:
    """Map ``work`` over ``items`` on threads, keeping the input order."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(work, items))
