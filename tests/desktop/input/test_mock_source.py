import random
from datetime import UTC, datetime

from jarvis.desktop.connectors import (
    ActivityLoaded,
    ActivityRequested,
    ConnectorDetails,
    ConnectRequested,
    RunActionRequested,
)
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    Command,
    CommandEvent,
    ConnectorResult,
    ConnectorState,
    ConnectorStatus,
    InputSource,
    JobState,
    JobUpdate,
    Notice,
)
from jarvis.desktop.input.mock_source import (
    DEMO_ACTIONS,
    DEMO_LINK,
    IST,
    SEED_CONNECTORS,
    MockSource,
    next_weekday_at,
)


async def no_sleep(_: float) -> None:
    return None


def collect(bus: EventBus) -> list[object]:
    seen: list[object] = []
    bus.subscribe(JobUpdate, seen.append)
    bus.subscribe(ConnectorStatus, seen.append)
    bus.subscribe(Notice, seen.append)
    return seen


def test_next_weekday_at_skips_weekends_and_past_times() -> None:
    friday_evening = datetime(2026, 12, 18, 20, 0, tzinfo=IST)
    nxt = next_weekday_at(friday_evening, 9)
    assert (nxt.weekday(), nxt.hour, nxt.day) == (0, 9, 21)  # Monday 09:00

    tuesday_morning = datetime(2026, 12, 15, 8, 59, tzinfo=IST)
    assert next_weekday_at(tuesday_morning, 9) == datetime(2026, 12, 15, 9, 0, tzinfo=IST)

    exactly_nine = datetime(2026, 12, 15, 9, 0, tzinfo=IST)
    assert next_weekday_at(exactly_nine, 9).day == 16


async def test_seed_publishes_connectors_a_routine_and_a_notice() -> None:
    bus = EventBus()
    seen = collect(bus)
    now = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)  # Saturday in IST
    await MockSource(bus, now=lambda: now).seed()

    connectors = [e for e in seen if isinstance(e, ConnectorStatus)]
    assert [c.connector_id for c in connectors] == [c[0] for c in SEED_CONNECTORS]
    assert not any(c.connector_id in {"swiggy", "zomato"} for c in connectors)
    assert [c.connector_id for c in connectors] == ["mock", "system", "media", "calendar", "email", "redbus", "zepto",
                                                    "rapido"]
    assert all("Demo" in c.detail for c in connectors)
    assert {c.connector_id for c in connectors if c.needs_sign_in} == {"calendar", "email"}
    assert {c.connector_id: c.tier for c in connectors if c.tier == "deeplink"}.keys() == {"redbus", "zepto", "rapido"}

    routine = next(e for e in seen if isinstance(e, JobUpdate))
    assert routine.state is JobState.SCHEDULED
    assert routine.next_run is not None
    assert routine.next_run.astimezone(IST).weekday() == 0
    assert any(isinstance(e, Notice) for e in seen)


async def test_mock_job_runs_to_completion_with_rising_progress() -> None:
    bus = EventBus()
    seen = collect(bus)
    source = MockSource(bus, sleep=no_sleep, rng=random.Random(1))
    await source.run_job(steps=5)

    updates = [e for e in seen if isinstance(e, JobUpdate)]
    assert updates[0].state is JobState.QUEUED
    assert updates[-1].state in (JobState.SUCCEEDED, JobState.FAILED)
    progress = [u.progress for u in updates if u.state is JobState.RUNNING]
    assert progress == sorted(progress)
    assert len({u.job_id for u in updates}) == 1


async def test_some_mock_jobs_fail_and_say_so() -> None:
    outcomes = set()
    for seed in range(40):
        bus = EventBus()
        seen = collect(bus)
        await MockSource(bus, sleep=no_sleep, rng=random.Random(seed)).run_job(steps=5)
        final = [e for e in seen if isinstance(e, JobUpdate)][-1]
        outcomes.add(final.state)
        assert isinstance(seen[-1], Notice)
    assert outcomes == {JobState.SUCCEEDED, JobState.FAILED}


async def test_commands_drive_the_mock() -> None:
    bus = EventBus()
    seen = collect(bus)
    source = MockSource(bus, sleep=no_sleep, rng=random.Random(1))

    await bus.publish(CommandEvent(command=Command.MOCK_NOTICE, source=InputSource.KEYBOARD))
    await bus.publish(CommandEvent(command=Command.MOCK_CONNECTOR, source=InputSource.KEYBOARD))
    await bus.publish(CommandEvent(command=Command.MOCK_CONNECTOR, source=InputSource.KEYBOARD))
    await bus.publish(CommandEvent(command=Command.MOCK_JOB, source=InputSource.KEYBOARD))
    await source.stop()

    assert isinstance(seen[0], Notice)
    states = [e.state for e in seen if isinstance(e, ConnectorStatus)]
    assert states == [ConnectorState.DISCONNECTED, ConnectorState.UNAVAILABLE]


async def test_stop_cancels_running_jobs() -> None:
    import asyncio

    bus = EventBus()
    seen = collect(bus)
    source = MockSource(bus, sleep=asyncio.sleep, rng=random.Random(1))
    await bus.publish(CommandEvent(command=Command.MOCK_JOB, source=InputSource.KEYBOARD))
    await asyncio.sleep(0.05)
    await source.stop()

    states = [e.state for e in seen if isinstance(e, JobUpdate)]
    assert JobState.SUCCEEDED not in states


async def test_every_demo_connector_has_a_sample() -> None:
    bus = EventBus()
    got: list[object] = []
    for kind in (ConnectorResult, ApprovalRequested, Notice, ConnectorDetails):
        bus.subscribe(kind, got.append)
    source = MockSource(bus)
    await source.seed()
    described = {e.connector_id: e.info["actions"][0]["name"] for e in got if isinstance(e, ConnectorDetails)}
    assert described == {cid: spec[0] for cid, spec in DEMO_ACTIONS.items()}

    samples = {}
    for cid, name in described.items():
        got.clear()
        await bus.publish(RunActionRequested(name=name))
        await bus.drain()
        samples[cid] = got[0]
    assert len(samples["calendar"].items) == 3 and all(i.when for i in samples["calendar"].items)
    assert samples["system"].items and samples["media"].items and samples["system"].private
    assert {samples[cid].link for cid in ("redbus", "zepto", "rapido")} == {DEMO_LINK} == {"https://example.com"}
    assert all("emo" in s.title for cid, s in samples.items() if cid not in ("mock",))
    assert isinstance(samples["mock"], Notice) and samples["mock"].text.startswith("Demo:")


async def test_the_demo_confirmation_is_decided_and_sends_nothing() -> None:
    bus = EventBus()
    got: list[object] = []
    for kind in (ApprovalRequested, ApprovalResolved, ConnectorResult):
        bus.subscribe(kind, got.append)
    MockSource(bus)
    await bus.publish(RunActionRequested(name="email_send"))
    await bus.drain()
    request = got[0]
    assert request.on_screen_only and request.title.startswith("Demo:") and len(request.body) > 600
    assert request.expires_at is not None and request.fields[0].value.endswith("@example.com>")

    await bus.publish(ApprovalDecision(approval_id="a-real-one", execution_id="x", decision="APPROVED"))
    await bus.drain()
    assert len(got) == 1  # only its own request is answered here
    await bus.publish(ApprovalDecision(approval_id=request.approval_id, execution_id=request.execution_id,
                                       decision="APPROVED", on_screen_only=True))
    await bus.drain()
    assert got[1].decision == "APPROVED" and got[2].execution_id == request.execution_id
    assert "Nothing was sent" in got[2].text


async def test_demo_sign_in_changes_the_state_and_the_activity() -> None:
    bus = EventBus()
    got: list[object] = []
    bus.subscribe(ConnectorStatus, got.append)
    bus.subscribe(ActivityLoaded, got.append)
    MockSource(bus)
    await bus.publish(ConnectRequested(connector_id="email"))
    await bus.publish(ActivityRequested(connector_id="email"))
    await bus.drain()
    assert got[0].state is ConnectorState.CONNECTED and got[1].rows[0]["summary"] == "Demo sign-in"
