"""Keyboard-driven mock event source for Phase 1.

Fills the HUD with plausible connectors, jobs and notices so the shell can be
demoed before any real connector or job engine exists. Everything it shows is
labelled as mock or demo data.

It also answers the command box with a scripted reply stream and the Usage panel with
demo figures, so `--demo` shows the whole assistant flow offline. None of it is the
assistant: the text says plainly that it is demo text.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone

from jarvis.desktop.assistant import AskAccepted, AskRequested, NewConversation, UsageRequested, UsageSnapshot
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    PANELS,
    AssistantReply,
    Command,
    CommandEvent,
    ConnectorState,
    ConnectorStatus,
    JobState,
    JobUpdate,
    Notice,
    NoticeLevel,
    UsageRecorded,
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

#: The scripted replies (demo text, labelled as such). A panel name in the question opens that panel.
DEMO_REPLY = "Demo reply: scripted text, not the assistant. Run without --demo to ask the engine."
DEMO_PANEL_REPLY = "Demo reply: opening {panel}."
DEMO_PROVIDER, DEMO_MODEL = "demo", "scripted"
#: Pause between streamed words.
DEMO_WORD_SECONDS = 0.06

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
        self._conversation = f"demo-{next(self._ids)}"
        self._usage_calls = 0
        self._subs = [
            bus.subscribe(CommandEvent, self._on_command),
            bus.subscribe(AskRequested, lambda e: self._spawn(self.reply(e))),
            bus.subscribe(NewConversation, self._on_new_conversation),
            bus.subscribe(UsageRequested, lambda _e: self._bus.emit(UsageSnapshot(summary=self.usage_summary()))),
        ]

    def detach(self) -> None:
        """Stop answering the bus (the engine service answers instead)."""
        for sub in self._subs:
            sub.cancel()
        self._subs.clear()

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
        await self._bus.publish(Notice(text="Jarvis online. Demo data only.", level=NoticeLevel.INFO))

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _spawn(self, coro) -> None:  # noqa: ANN001
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_new_conversation(self, _event: NewConversation) -> None:
        self._conversation = f"demo-{next(self._ids)}"

    async def reply(self, ask: AskRequested) -> None:
        """A scripted AssistantReply stream for `ask`, word by word, like the engine's."""
        reply_id = f"demo-reply-{next(self._ids)}"
        await self._bus.publish(AskAccepted(ask_id=ask.ask_id, conversation_id=self._conversation, reply_id=reply_id))
        words = {w.strip(".,!?").lower() for w in ask.text.split()}
        panel = next((p for p in PANELS if p in words), None)
        text = DEMO_PANEL_REPLY.format(panel=panel) if panel else DEMO_REPLY
        seq = 0
        for i, word in enumerate(text.split(" ")):
            await self._sleep(DEMO_WORD_SECONDS)
            await self._bus.publish(AssistantReply(conversation_id=self._conversation, reply_id=reply_id, seq=seq,
                                                   delta=word if i == 0 else " " + word))
            seq += 1
        await self._bus.publish(AssistantReply(
            conversation_id=self._conversation, reply_id=reply_id, seq=seq, done=True,
            intent="hud.show_panel" if panel else "chat", outcome=panel or "",
        ))
        self._usage_calls += 1
        await self._bus.publish(UsageRecorded(provider=DEMO_PROVIDER, model=DEMO_MODEL, input_tokens=len(ask.text),
                                              output_tokens=len(text)))
        await self._bus.publish(UsageSnapshot(summary=self.usage_summary()))

    def usage_summary(self) -> dict[str, object]:
        """Demo usage figures: the calls made this session, at no cost."""
        calls = self._usage_calls
        return {
            "today_inr": 0.0, "month_inr": 0.0, "today_calls": calls, "month_calls": calls,
            "by_provider": [{"provider": DEMO_PROVIDER, "model": DEMO_MODEL, "calls": calls, "input_tokens": 0,
                             "output_tokens": 0, "cost_inr": 0.0, "fallbacks": 0}] if calls else [],
            "cap_inr": None, "cap_reached": False,
        }

    async def _on_command(self, event: CommandEvent) -> None:
        match event.command:
            case Command.MOCK_JOB:
                self._spawn(self.run_job())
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
