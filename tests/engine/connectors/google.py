"""A pretend Google for tests: invented tokens, no network. The browser is a real loopback request."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from pydantic import JsonValue

from jarvis.engine.connectors import google_sign_in, loopback
from jarvis.engine.connectors.google_sign_in import CLIENT_ID, CLIENT_SECRET
from jarvis.kernel.secrets import set_secret
from tests.conftest import TEST_KEYRING

CODE, ACCESS, REFRESH = "invented-code", "invented-access", "invented-refresh"
CLIENT, SECRET = "invented.apps.googleusercontent.com", "invented-client-secret"

Reply = httpx.Response | Exception


def tokens(scope: str, access: str = ACCESS, **changes: JsonValue) -> httpx.Response:
    return httpx.Response(200, json={"access_token": access, "expires_in": 3600, "token_type": "Bearer",
                                     "scope": scope, "refresh_token": REFRESH, **changes})


def refused(error: str, status: int = 400) -> httpx.Response:
    return httpx.Response(status, json={"error": error, "error_description": "Invented."})


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 4, 30, tzinfo=UTC)  # Tuesday, 10:00 in India

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class FakeGoogle:
    """Answers each request with the next reply in `replies` and remembers what it was sent."""

    def __init__(self) -> None:
        self.replies: list[Reply] = []
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def form(self, index: int = -1) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(self.requests[index].content.decode()).items()}

    def body(self, index: int = -1) -> JsonValue:
        return json.loads(self.requests[index].content)


def page_query(page: str) -> dict[str, str]:
    """The details in the sign-in page's address."""
    return {key: values[0] for key, values in parse_qs(urlsplit(page).query).items()}


@dataclass(frozen=True)
class Shown:
    """What the browser tab shows."""

    status: int
    text: str


def answer(page: str, path: str = "/", method: str = "GET", **query: str) -> Shown:
    """What the browser does after Google's page: load the local address with the answer.

    It uses `http.client` because httpx logs whole addresses, which would hide a leak in Jarvis.
    """
    asked = page_query(page)
    browser = HTTPConnection(urlsplit(asked["redirect_uri"]).netloc, timeout=10)
    try:
        browser.request(method, f"{path}?{urlencode({'state': asked['state'], **query})}")
        response = browser.getresponse()
        return Shown(response.status, response.read().decode())
    finally:
        browser.close()


def settle(connector_id: str) -> None:
    """Wait for every sign-in thread of one connector to end."""
    for thread in threading.enumerate():
        if thread.name == f"google-sign-in-{connector_id}":
            thread.join(10)
            assert not thread.is_alive()


@contextmanager
def signed_out(monkeypatch) -> Iterator[None]:
    """The owner's client is saved and nobody is signed in; afterwards nothing is left behind."""
    before = dict(TEST_KEYRING.store)
    monkeypatch.setattr(google_sign_in, "_SHARED", {})
    monkeypatch.setattr(loopback, "POLL_SECONDS", 0.01)
    set_secret(CLIENT_ID, CLIENT)
    set_secret(CLIENT_SECRET, SECRET)
    yield
    for shared in google_sign_in._SHARED.values():
        shared.attempt = None  # stops a listener that a test left waiting
    TEST_KEYRING.store.clear()
    TEST_KEYRING.store.update(before)
