"""Token auth on every API route, and the /events WebSocket stream."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from jarvis.engine import domain_events
from jarvis.engine.bootstrap import prepare_database
from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.job import JobCreate
from jarvis.kernel.bus import EventBus
from jarvis.kernel.db import make_engine
from jarvis.kernel.events import JobUpdate, Notice, event_from_json, event_to_json
from jarvis.service import auth
from jarvis.service.app import app

TOKEN = "test-token-123"


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    return TOKEN


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> EventBus:
    fresh = EventBus()
    monkeypatch.setattr(domain_events, "bus", fresh)
    return fresh


def test_api_routes_need_the_token() -> None:
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/").status_code == 200
    assert client.get("/api/v1/llm/providers").status_code == 401
    assert client.get("/api/v1/llm/providers", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/llm/providers", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_generated_token_is_kept_in_the_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    from jarvis.kernel import secrets

    monkeypatch.delenv(auth.TOKEN_ENV)
    auth.reset_cache()
    first = auth.service_token()
    assert len(first) >= 32 and secrets.get_secret(auth.TOKEN_NAME) == first
    auth.reset_cache()
    assert auth.service_token() == first  # read back, not regenerated


def test_event_codec_round_trip_and_rejects_unknown_types() -> None:
    event = Notice(text="Deploy finished")
    assert event_from_json(event_to_json(event)) == event
    with pytest.raises(ValueError):
        event_from_json({"type": "Event", "data": {}})  # the base class is not a wire type
    with pytest.raises(ValueError):
        event_from_json({"type": "os.system", "data": {}})
    with pytest.raises(ValueError):
        event_from_json({"type": "Notice", "data": "nope"})


def test_events_socket_refuses_a_bad_token(bus: EventBus) -> None:
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/api/v1/events?token=wrong"):
            pass
    assert refused.value.code == 1008


def test_events_socket_replays_after_a_cursor(bus: EventBus) -> None:
    client = TestClient(app)
    with client.websocket_connect(f"/api/v1/events?token={TOKEN}") as ws:
        first, second = Notice(text="one"), Notice(text="two")
        assert bus.emit_threadsafe(first) and bus.emit_threadsafe(second)
        assert event_from_json(ws.receive_json()) == first
        assert event_from_json(ws.receive_json()) == second
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with client.websocket_connect(f"/api/v1/events?after={first.id}", headers=headers) as ws:
        assert event_from_json(ws.receive_json()) == second  # replayed from history


def test_events_socket_delivers_domain_events_after_commit(bus: EventBus, tmp_path: Path) -> None:
    engine = make_engine("sqlite:///" + (tmp_path / "ws.db").as_posix())
    prepare_database(engine)
    db = sessionmaker(bind=engine)()
    try:
        with TestClient(app).websocket_connect(f"/api/v1/events?token={TOKEN}") as ws:
            job = Jarvis(db).submit_job(JobCreate(task="Index the docs"))
            event = event_from_json(ws.receive_json())
            assert isinstance(event, JobUpdate)
            assert event.job_id == job.id and event.title == "Index the docs"
    finally:
        db.close()
        engine.dispose()
