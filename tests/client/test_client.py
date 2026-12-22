"""jarvis.client against a real service on a loopback port (lifespan off, temporary SQLite)."""

import asyncio
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from sqlalchemy.orm import sessionmaker

import jarvis.client as client_module
from jarvis.client import ApiError, JarvisClient, ServiceUnavailable, Unauthorized, ensure_service
from jarvis.engine import domain_events
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.schemas.job import JobCreate
from jarvis.kernel.bus import EventBus
from jarvis.kernel.db import get_db
from jarvis.kernel.events import Notice
from jarvis.service import auth
from jarvis.service.app import app
from tests.support import fresh_database

TOKEN = "client-test-token"


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(domain_events, "bus", EventBus())
    engine = fresh_database(tmp_path / "client.db")
    Session = sessionmaker(bind=engine, autoflush=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not (server.started and server.servers) and time.monotonic() < deadline:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)
        app.dependency_overrides.clear()
        engine.dispose()


AGENT = AgentCreate(
    name="Client Agent",
    role="Tester",
    initial_version=AgentVersionCreate(system_prompt="Brief.", model_provider="mock", model_name="mock-model"),
)


def test_typed_calls(service: str) -> None:
    with JarvisClient(service, TOKEN) as client:
        assert client.health()["status"] == "ok"
        agent = client.create_agent(AGENT)
        assert [a.id for a in client.list_agents()] == [agent.id]
        run = client.run_task("Say hi", agent_id=agent.id)
        assert run.status == "COMPLETED" and client.get_execution(run.id).id == run.id
        job = client.submit_job(JobCreate(task="Later", agent_id=agent.id))
        assert client.cancel_job(job.id).status == "CANCELLED"
        assert client.status()["agents"] == 1
        assert client.pending_approvals() == []
        with pytest.raises(ApiError) as missing:
            client.get_agent("nope")
        assert missing.value.status_code == 404


def test_wrong_token_and_no_service(service: str) -> None:
    with pytest.raises(Unauthorized):
        JarvisClient(service, "wrong").list_agents()
    with pytest.raises(ServiceUnavailable):
        JarvisClient("http://127.0.0.1:9", TOKEN, timeout=1).health()


async def test_event_stream_with_replay_cursor(service: str) -> None:
    client = JarvisClient(service, TOKEN)
    bus = domain_events.bus

    async def first_event(after=None):
        stream = client.events(after=after)
        try:
            return await asyncio.wait_for(anext(stream), 10)
        finally:
            await stream.aclose()

    pending = asyncio.create_task(first_event())
    one = Notice(text="one")
    for _ in range(200):  # the server attaches its loop to the bus on the first connection
        if bus.emit_threadsafe(one):
            break
        await asyncio.sleep(0.02)
    assert await pending == one

    two = Notice(text="two")
    assert bus.emit_threadsafe(two)
    assert await first_event(after=one.id) == two  # resumes after the cursor
    client.close()


async def test_events_published_while_on_open_runs_are_not_lost(service: str) -> None:
    client = JarvisClient(service, TOKEN)
    during = Notice(text="during")
    opened: list[bool] = []

    async def on_open() -> None:
        opened.append(domain_events.bus.emit_threadsafe(during))
        await asyncio.sleep(0)

    stream = client.events(on_open=on_open)
    assert await asyncio.wait_for(anext(stream), 10) == during
    assert opened == [True]  # the service was already listening on this client's behalf
    await stream.aclose()
    client.close()


async def test_event_stream_refuses_a_bad_token(service: str) -> None:
    stream = JarvisClient(service, "wrong").events()
    with pytest.raises(Unauthorized):
        await asyncio.wait_for(anext(stream), 10)


def test_ensure_service_starts_it_when_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([False, False, True])
    spawned = []

    class FakeProcess:
        returncode = None

        def poll(self):
            return None

    monkeypatch.setattr(client_module, "_healthy", lambda url: next(answers))
    monkeypatch.setattr(client_module, "_spawn_service", lambda: spawned.append(1) or FakeProcess())
    assert ensure_service(timeout=5, base_url="http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    assert spawned == [1]

    monkeypatch.setattr(client_module, "_healthy", lambda url: True)
    assert ensure_service(base_url="http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    assert spawned == [1]  # already running: nothing spawned


def test_ensure_service_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    class Dead:
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(client_module, "_healthy", lambda url: False)
    monkeypatch.setattr(client_module, "_spawn_service", lambda: Dead())
    with pytest.raises(ServiceUnavailable, match="exited with code 1"):
        ensure_service(timeout=2, base_url="http://127.0.0.1:8765")
