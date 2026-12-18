"""The engine publishes typed domain events after each commit, and none after a rollback."""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from jarvis.engine import domain_events
from jarvis.engine.bootstrap import prepare_database
from jarvis.engine.facade import Jarvis, NotFound
from jarvis.engine.jobs.worker import WorkerEngine
from jarvis.engine.models.settings import AppSetting
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.kernel.bus import EventBus
from jarvis.kernel.db import make_engine
from jarvis.kernel.events import Event, ExecutionUpdated, JobState, JobUpdate, MemoryChanged


@pytest.fixture
def jarvis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = make_engine("sqlite:///" + (tmp_path / "events.db").as_posix())
    prepare_database(engine)
    bus = EventBus()
    monkeypatch.setattr(domain_events, "bus", bus)
    db = sessionmaker(bind=engine)()
    yield Jarvis(db, bus=bus)
    db.close()
    engine.dispose()


async def _delivered(bus: EventBus) -> list[Event]:
    for _ in range(5):
        await asyncio.sleep(0)  # run the call_soon_threadsafe callbacks
    await bus.drain()
    return bus.history


def _agent(jarvis: Jarvis) -> str:
    return jarvis.create_agent(AgentCreate(
        name="Events Agent",
        role="Tester",
        initial_version=AgentVersionCreate(system_prompt="Test.", model_provider="mock", model_name="mock-model"),
    )).id


async def test_a_job_reports_its_lifecycle(jarvis: Jarvis) -> None:
    jarvis.bus.attach_loop()
    job = jarvis.submit_job(JobCreate(task="Inspect the repository", agent_id=_agent(jarvis)))
    assert WorkerEngine(worker_id="events-worker").process_one_message(jarvis.db)

    events = await _delivered(jarvis.bus)
    states = [e.state for e in events if isinstance(e, JobUpdate) and e.job_id == job.id]
    assert states[0] is JobState.QUEUED
    assert states[-1] is JobState.SUCCEEDED
    assert all(e.title == "Inspect the repository" for e in events if isinstance(e, JobUpdate))

    execution = jarvis.get_job(job.id).execution_id
    updates = [e for e in events if isinstance(e, ExecutionUpdated) and e.execution_id == execution]
    assert any(e.status == "COMPLETED" for e in updates)
    assert any(e.step for e in updates)  # execution_events rows become steps


async def test_memory_changes_are_counted_per_scope(jarvis: Jarvis) -> None:
    jarvis.bus.attach_loop()
    jarvis.propose_memory(MemoryCandidateCreate(scope="global", key="editor", content="Uses VS Code"))
    events = await _delivered(jarvis.bus)
    assert MemoryChanged in {type(e) for e in events}
    change = next(e for e in events if isinstance(e, MemoryChanged))
    assert change.scope == "global" and change.added == 1


async def test_rolled_back_work_publishes_nothing(jarvis: Jarvis) -> None:
    jarvis.bus.attach_loop()
    jarvis.db.add(AppSetting(key="k", value="v", category="general", data_type="string"))
    jarvis.db.flush()
    jarvis.db.rollback()
    assert await _delivered(jarvis.bus) == []


def test_without_a_loop_events_are_dropped_quietly(jarvis: Jarvis) -> None:
    _agent(jarvis)  # commits; no loop attached, so nothing is published or raised
    assert jarvis.bus.history == []


def test_missing_records_raise_not_found(jarvis: Jarvis) -> None:
    with pytest.raises(NotFound, match="Agent 'nope' not found."):
        jarvis.get_agent("nope")
    with pytest.raises(NotFound):
        jarvis.get_setting("missing")
