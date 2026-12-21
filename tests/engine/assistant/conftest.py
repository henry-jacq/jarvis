"""Fixtures for the assistant: temporary SQLite, scripted models, and a bus that records events."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from jarvis.engine import domain_events, llm
from jarvis.engine.assistant import service as assistant_service
from jarvis.engine.assistant.agent import AssistantAgent
from jarvis.engine.bootstrap import prepare_database
from jarvis.engine.facade import Jarvis
from jarvis.engine.llm import reload_providers
from jarvis.kernel.bus import EventBus
from jarvis.kernel.config import settings
from jarvis.kernel.db import make_engine
from tests.engine.assistant import scripted


class RecordingBus(EventBus):
    """Keeps every event emitted from any thread, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list = []

    def emit_threadsafe(self, event) -> bool:
        self.events.append(event)
        return True

    def emit(self, event) -> None:
        self.events.append(event)


def pytest_collection_modifyitems(config, items):
    """live_llm tests (real Gemini or Ollama) run only when asked for with `-m live_llm`."""
    if "live_llm" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="needs a real model: run with -m live_llm")
    for item in items:
        if "live_llm" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def bus(monkeypatch) -> RecordingBus:
    recording = RecordingBus()
    monkeypatch.setattr(domain_events, "bus", recording)
    return recording


@pytest.fixture
def factory(tmp_path: Path):
    engine = make_engine("sqlite:///" + (tmp_path / "assistant.db").as_posix())
    prepare_database(engine)
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


@pytest.fixture
def jarvis(factory, bus):
    db = factory()
    try:
        yield Jarvis(db, bus)
    finally:
        db.close()


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    """Scripted "primary" and "backup" providers; nothing reaches the network."""
    monkeypatch.setattr(settings, "LLM_PROVIDERS_FILE", None)
    monkeypatch.setattr(settings, "LLM_PROVIDERS_JSON", None)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "")
    monkeypatch.setattr(settings, "ASSISTANT_PROVIDER", "primary")
    monkeypatch.setattr(settings, "ASSISTANT_FALLBACK_PROVIDER", "backup")
    monkeypatch.setattr(settings, "ASSISTANT_MODEL", None)
    monkeypatch.setattr(settings, "LLM_PRICES_INR", {"primary": {"input": 100.0, "output": 400.0}})
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()
    scripted.install("primary", "backup")
    scripted.SCRIPTS.clear()
    scripted.CALLS.clear()
    assistant_service.set_agent_factory(lambda: AssistantAgent(provider="primary", fallback="backup"))
    yield
    assistant_service.set_agent_factory(None)
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()
