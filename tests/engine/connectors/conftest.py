"""Fixtures for connectors: temporary SQLite, a bus that records events and the mock connector."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from jarvis.engine import domain_events
from jarvis.engine.connectors import registry
from jarvis.engine.connectors.mock import MockConnector
from jarvis.engine.connectors.service import RECENT
from jarvis.engine.facade import Jarvis
from jarvis.engine.policy.confirm import CONFIRM_TOKENS
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import ResultItem
from tests.support import fresh_database

MARKER = "ZEBRA-7731"


class RecordingBus(EventBus):
    def __init__(self) -> None:
        super().__init__()
        self.events: list = []

    def emit_threadsafe(self, event) -> bool:
        self.events.append(event)
        return True

    def of(self, kind: type) -> list:
        return [event for event in self.events if isinstance(event, kind)]


@pytest.fixture
def bus(monkeypatch) -> RecordingBus:
    recording = RecordingBus()
    monkeypatch.setattr(domain_events, "bus", recording)
    return recording


@pytest.fixture
def factory(tmp_path: Path):
    engine = fresh_database(tmp_path / "connectors.db")
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


@pytest.fixture
def jarvis(factory, bus):
    db = factory()
    try:
        yield Jarvis(db, bus)
    finally:
        db.close()


@pytest.fixture
def mock(monkeypatch):
    """The mock connector, registered for one test, with one letter holding private text."""
    monkeypatch.setattr(MockConnector, "done", [])
    monkeypatch.setattr(MockConnector, "letters", [ResultItem(title="From Priya", detail=MARKER, ref="1")])
    RECENT.forget()
    CONFIRM_TOKENS.clear()
    with registry.registered(MockConnector):
        yield MockConnector


def approve(jarvis: Jarvis, response) -> object:
    """What the desktop does: spend a ConfirmToken on the waiting action."""
    token = CONFIRM_TOKENS.mint(response.approval_id)
    return jarvis.decide_approval(response.execution_id, response.approval_id, "APPROVED", confirm_token=token)
