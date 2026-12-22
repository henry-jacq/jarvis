"""Test-wide isolation: nothing touches the real app-data folder or the OS keyring."""

import os
import tempfile

# Must run before any jarvis module reads settings.
os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-home-")

import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.errors import PasswordDeleteError  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.store.pop((service, username), None) is None:
            raise PasswordDeleteError(username)


TEST_KEYRING = MemoryKeyring()
keyring.set_keyring(TEST_KEYRING)

from jarvis.engine.connectors import runtime as connector_runtime  # noqa: E402


def _refuse(*_args, **_kwargs):
    raise AssertionError("A test tried to use the network, open a link or control the computer through a connector.")


class _RefusingPlayer:
    send = now_playing = staticmethod(_refuse)


class _RefusingMachine:
    volume = set_level = set_muted = apps = open_app = folders = open_file = staticmethod(_refuse)


# Connectors never reach the network, the browser or an app from a test; tests put fakes here.
connector_runtime.current = connector_runtime.Runtime(
    open_link=_refuse, transport=_refuse, media_player=_RefusingPlayer(), machine=_RefusingMachine())


# ── an in-process service for client-side tests ─────────────────────────────

import pytest  # noqa: E402

SERVICE_TOKEN = "in-process-test-token"


import httpx  # noqa: E402


class AppTransport(httpx.BaseTransport):
    """An httpx transport that hands each request to a Starlette TestClient (in-process ASGI)."""

    def __init__(self, test_client) -> None:
        self._client = test_client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self._client.request(
            request.method, str(request.url), headers=dict(request.headers), content=request.read()
        )
        return httpx.Response(response.status_code, headers=response.headers, content=response.content)

    def close(self) -> None:
        self._client.close()


@pytest.fixture
def service_client(tmp_path, monkeypatch):
    """A `JarvisClient` wired to the real FastAPI app in-process: temporary SQLite, test token,
    no network and no lifespan (so no worker threads). Yields (client, session_factory)."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from jarvis.client import JarvisClient
    from jarvis.engine import domain_events
    from jarvis.kernel.bus import EventBus
    from jarvis.kernel.db import get_db
    from jarvis.service import auth
    from jarvis.service.app import app
    from tests.support import fresh_database

    monkeypatch.setenv(auth.TOKEN_ENV, SERVICE_TOKEN)
    auth.reset_cache()
    monkeypatch.setattr(domain_events, "bus", EventBus())
    engine = fresh_database(tmp_path / "service.db")
    factory = sessionmaker(bind=engine, autoflush=False)

    def override():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    client = JarvisClient(base_url="http://testserver", token=SERVICE_TOKEN, transport=AppTransport(TestClient(app)))
    try:
        yield client, factory
    finally:
        client.close()
        app.dependency_overrides.pop(get_db, None)
        auth.reset_cache()
        engine.dispose()
