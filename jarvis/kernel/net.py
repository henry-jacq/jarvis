"""The only HTTP client connectors may use: it reaches the hosts it was given and no others.

The check sits in the transport, so it runs for every request the client really sends,
redirects included. Requests must be HTTPS on the standard port, and proxy settings from the
environment are ignored (a proxy would be one more host).

`on_request` receives one `RequestLog` per request: method, host, path and status. The query,
headers and bodies are left out because they can hold private data.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=10.0)

# At INFO, httpx logs every URL whole, and a query can be a private search. `on_request` is the log.
logging.getLogger("httpx").setLevel(logging.WARNING)


class HostNotAllowed(PermissionError):
    """A request or link points somewhere the connector's manifest doesn't list."""


@dataclass(frozen=True)
class RequestLog:
    method: str
    host: str
    path: str
    #: None when no response arrived.
    status: int | None
    ms: int

    @property
    def ok(self) -> bool:
        return self.status is not None and self.status < 400


def _normal(host: str) -> str:
    return host.lower().rstrip(".")


class GuardedTransport(httpx.BaseTransport):
    def __init__(self, hosts: Iterable[str], on_request: Callable[[RequestLog], None] | None = None,
                 inner: httpx.BaseTransport | None = None) -> None:
        self._hosts = frozenset(_normal(host) for host in hosts)
        self._on_request = on_request
        self._inner = inner or httpx.HTTPTransport(trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https" or url.port not in (None, 443) or _normal(url.host) not in self._hosts:
            raise HostNotAllowed(f"Blocked a request to {url.scheme}://{url.host}: not in the connector's manifest.")
        started = time.perf_counter()
        status: int | None = None
        try:
            response = self._inner.handle_request(request)
            status = response.status_code
            return response
        finally:
            if self._on_request is not None:
                self._on_request(RequestLog(request.method, _normal(url.host), url.path, status,
                                            int((time.perf_counter() - started) * 1000)))

    def close(self) -> None:
        self._inner.close()


def guarded_client(hosts: Iterable[str], on_request: Callable[[RequestLog], None] | None = None,
                   transport: httpx.BaseTransport | None = None,
                   timeout: httpx.Timeout | float = DEFAULT_TIMEOUT) -> httpx.Client:
    """An `httpx.Client` limited to `hosts`. Redirects are off unless a call asks for them."""
    return httpx.Client(transport=GuardedTransport(hosts, on_request, transport), timeout=timeout,
                        follow_redirects=False, trust_env=False)


def check_link(url: str, allowed: Iterable[str]) -> str:
    """Return `url` if it may be opened: HTTPS to an allowed host, or an allowed scheme ("spotify:")."""
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in url) or "\\" in url or '"' in url:
        raise HostNotAllowed("Blocked a link with unsafe characters.")
    parts = urlsplit(url)
    entries = {_normal(entry) for entry in allowed}
    if parts.scheme.lower() == "https":
        try:
            port = parts.port
        except ValueError:
            port = -1
        host_ok = parts.hostname and _normal(parts.hostname) in entries and port in (None, 443)
        if host_ok and not (parts.username or parts.password):
            return url
    elif parts.scheme and f"{parts.scheme.lower()}:" in entries:
        return url
    raise HostNotAllowed(f"Blocked a link to {parts.scheme}:{parts.hostname or ''}: not in the connector's manifest.")


__all__ = ["GuardedTransport", "HostNotAllowed", "RequestLog", "check_link", "guarded_client"]
