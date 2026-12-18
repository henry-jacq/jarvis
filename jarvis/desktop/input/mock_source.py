"""Keyboard-driven mock event source for Phase 1.

Fills the HUD with plausible connectors, jobs and notices so the shell can be
demoed before any real connector or job engine exists. Everything it shows is
labelled as mock or demo data.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone

from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    Command,
    CommandEvent,
    ConnectorState,
    ConnectorStatus,
    JobState,
    JobUpdate,
    Notice,
    NoticeLevel,
)

#: Owner timezone (Asia/Kolkata). IST has no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

SEED_CONNECTORS: tuple[tuple[str, str, str, ConnectorState, str], ...] = (
    ("mock", "Mock", "api", ConnectorState.CONNECTED, "Development stand-in · press C"),
    ("spotify", "Spotify", "api", ConnectorState.DISCONNECTED, "Not signed in · Phase 4"),
    ("system", "System", "api", ConnectorState.UNAVAILABLE, "Volume, apps, files · Phase 4"),
    ("calendar", "Calendar", "api", ConnectorState.UNAVAILABLE, "Google or Microsoft · Phase 4"),
    ("email", "Email", "api", ConnectorState.UNAVAILABLE, "Drafts need confirmation · Phase 4"),
    ("rapido", "Rapido", "deeplink", ConnectorState.UNAVAILABLE, "Hand-off to the app · Phase 4"),
    ("redbus", "redBus", "deeplink", ConnectorState.UNAVAILABLE, "Hand-off to search · Phase 4"),
    ("zepto", "Zepto", "deeplink", ConnectorState.UNAVAILABLE, "Hand-off to the app · Phase 4"),
)

JOB_TITLES = (
    "Track mock order",
    "Refresh mock playlist",
    "Sync mock calendar",
    "Check mock bus fares",
)

NOTICES: tuple[tuple[str, NoticeLevel], ...] = (
    ("All systems nominal.", NoticeLevel.INFO),
    ("Standing by.", NoticeLevel.INFO),
    ("Spotify isn't responding. I'll try again in five minutes.", NoticeLevel.WARNING),
    ("That one failed. Details are in the Jobs panel.", NoticeLevel.ERROR),
)

_CONNECTOR_CYCLE = (ConnectorState.CONNECTED, ConnectorState.DISCONNECTED, ConnectorState.UNAVAILABLE)


def next_weekday_at(now: datetime, hour: int, minute: int = 0, tz: timezone = IST) -> datetime:
    """The next Monday-to-Friday occurrence of hour:minute in ``tz`` strictly after ``now``."""
    local = now.astimezone(tz)
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


class MockSource:
    def __init__(
        self,
        bus: EventBus,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._bus = bus
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._now = now
        self._ids = itertools.count(1)
        self._notices = itertools.cycle(NOTICES)
        self._mock_state = itertools.cycle(_CONNECTOR_CYCLE[1:] + _CONNECTOR_CYCLE[:1])
        self._tasks: set[asyncio.Task[None]] = set()
        bus.subscribe(CommandEvent, self._on_command)

    async def seed(self) -> None:
        for cid, name, tier, state, detail in SEED_CONNECTORS:
            await self._bus.publish(ConnectorStatus(connector_id=cid, name=name, tier=tier, state=state, detail=detail))
        await self._bus.publish(
            JobUpdate(
                job_id="routine-focus",
                title="Deep Focus playlist",
                state=JobState.SCHEDULED,
                detail="Weekdays 09:00 IST · demo routine",
                next_run=next_weekday_at(self._now(), 9),
            )
        )
        await self._bus.publish(Notice(text="Holodesk online. Demo data only.", level=NoticeLevel.INFO))

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _on_command(self, event: CommandEvent) -> None:
        match event.command:
            case Command.MOCK_JOB:
                task = asyncio.get_running_loop().create_task(self.run_job())
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            case Command.MOCK_NOTICE:
                text, level = next(self._notices)
                await self._bus.publish(Notice(text=text, level=level))
            case Command.MOCK_CONNECTOR:
                state = next(self._mock_state)
                await self._bus.publish(
                    ConnectorStatus(
                        connector_id="mock",
                        name="Mock",
                        tier="api",
                        state=state,
                        detail="Development stand-in · press C",
                    )
                )

    async def run_job(self, steps: int = 10) -> None:
        job_id = f"mock-{next(self._ids)}"
        title = self._rng.choice(JOB_TITLES)
        await self._bus.publish(JobUpdate(job_id=job_id, title=title, state=JobState.QUEUED, detail="Mock job"))
        await self._sleep(0.4)
        progress = 0.0
        fail_at = self._rng.randint(3, steps) if self._rng.random() < 0.2 else None
        for i in range(1, steps + 1):
            if fail_at == i:
                break
            progress = i / steps
            await self._bus.publish(
                JobUpdate(job_id=job_id, title=title, state=JobState.RUNNING, progress=progress, detail="Mock job")
            )
            await self._sleep(self._rng.uniform(0.2, 0.5))
        if fail_at is None:
            await self._bus.publish(
                JobUpdate(job_id=job_id, title=title, state=JobState.SUCCEEDED, progress=1.0, detail="Mock job · done")
            )
            await self._bus.publish(Notice(text=f"{title}: done.", level=NoticeLevel.SUCCESS))
        else:
            await self._bus.publish(
                JobUpdate(
                    job_id=job_id, title=title, state=JobState.FAILED, progress=progress, detail="Mock job · failed"
                )
            )
            await self._bus.publish(Notice(text=f"{title} failed. I'll leave it there.", level=NoticeLevel.WARNING))
