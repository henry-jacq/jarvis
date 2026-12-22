"""Keyboard-driven mock event source for Phase 1.

Fills the HUD with plausible connectors, jobs and notices so the shell can be
demoed before any real connector or job engine exists. Everything it shows is
labelled as mock or demo data.

It also answers the command box with a scripted reply stream and the Usage panel with
demo figures, so `--demo` shows the whole assistant flow offline. None of it is the
assistant: the text says plainly that it is demo text.

Each demo connector offers a sample from the Connectors panel: result rows, a QR hand-off or
a confirmation. They come from the same events the engine sends, so the whole connector UI can
be seen offline. Nothing is sent, opened or changed.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

from jarvis.desktop.assistant import AskAccepted, AskRequested, NewConversation, UsageRequested, UsageSnapshot
from jarvis.desktop.connectors import (
    IST,
    ActivityLoaded,
    ActivityRequested,
    ActivityRow,
    ConnectorDetails,
    ConnectorSettled,
    ConnectRequested,
    DisconnectRequested,
    MemorySwitchChange,
    MemorySwitchRequested,
    MemorySwitchState,
    RunActionRequested,
)
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    PANELS,
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    AssistantReply,
    Command,
    CommandEvent,
    ConnectorResult,
    ConnectorState,
    ConnectorStatus,
    Event,
    JobState,
    JobUpdate,
    Notice,
    NoticeLevel,
    PreviewField,
    ResultItem,
    UsageRecorded,
)

Tier = Literal["local", "api", "deeplink"]

#: id, name, tier, state, detail, needs sign-in.
SEED_CONNECTORS: tuple[tuple[str, str, Tier, ConnectorState, str, bool], ...] = (
    ("mock", "Mock", "api", ConnectorState.CONNECTED, "Demo · development stand-in · press C", False),
    ("system", "System", "local", ConnectorState.CONNECTED, "Demo · volume, apps and files", False),
    ("media", "Media", "local", ConnectorState.CONNECTED, "Demo · play, pause, what's playing", False),
    ("calendar", "Calendar", "api", ConnectorState.DISCONNECTED, "Demo · Google Calendar", True),
    ("email", "Email", "api", ConnectorState.DISCONNECTED, "Demo · Gmail, every send is confirmed", True),
    ("redbus", "redBus", "deeplink", ConnectorState.CONNECTED, "Demo · hand-off, you book there", False),
    ("zepto", "Zepto", "deeplink", ConnectorState.CONNECTED, "Demo · hand-off, you order there", False),
    ("rapido", "Rapido", "deeplink", ConnectorState.CONNECTED, "Demo · hand-off to your phone", False),
)
#: connector: (action, its title in the panel, its effect).
DEMO_ACTIONS: dict[str, tuple[str, str, str]] = {
    "mock": ("mock_notice", "Show a demo line", "none"),
    "system": ("system_find", "Find a demo file", "none"),
    "media": ("media_now", "What's playing (demo)", "none"),
    "calendar": ("calendar_list", "Show a demo day", "none"),
    "email": ("email_send", "Send a demo email", "message"),
    "redbus": ("redbus_open", "Show a demo hand-off", "none"),
    "zepto": ("zepto_open", "Show a demo hand-off", "none"),
    "rapido": ("rapido_open", "Show a demo hand-off", "none"),
}
DEMO_HOSTS = {"calendar": ["www.googleapis.com", "oauth2.googleapis.com"],
              "email": ["gmail.googleapis.com", "oauth2.googleapis.com"]}
DEMO_OPENS = {"calendar": ["accounts.google.com"], "email": ["accounts.google.com"], "redbus": ["example.com"],
              "zepto": ["example.com"], "rapido": ["example.com"]}
#: The demo hand-off goes nowhere in particular.
DEMO_LINK = "https://example.com"
DEMO_APPROVAL_PREFIX = "demo-approval-"
DEMO_EMAIL_BODY = """Hi Priya,

This is a sample message, so you can see how Jarvis asks before anything leaves this PC. The sheet shows every field in full and the whole body, exactly as it would be sent.

Three things for the Friday review:

1. The venue is booked from 5 pm. The projector works, but the HDMI cable doesn't, so please bring the spare one.
2. Karthik will show the new dashboard first. After that we go through the open questions, and there is time at the end for anything else.
3. If the rain keeps up, take the metro. The parking behind the building floods, and last month it took an hour to get the cars out.

Approve stays off until you have scrolled to the end of a long message like this one, so nothing at the bottom can be missed.

In the demo, approving sends nothing.

Regards,
Jarvis (demo)"""

JOB_TITLES = (
    "Track mock order",
    "Refresh mock playlist",
    "Sync mock calendar",
    "Check mock bus fares",
)

NOTICES: tuple[tuple[str, NoticeLevel], ...] = (
    ("All systems nominal.", NoticeLevel.INFO),
    ("Standing by.", NoticeLevel.INFO),
    ("The calendar isn't responding. I'll try again in five minutes.", NoticeLevel.WARNING),
    ("That one failed. Details are in the Jobs panel.", NoticeLevel.ERROR),
)

#: The scripted replies (demo text, labelled as such). A panel name in the question opens that panel.
DEMO_REPLY = "Demo reply: scripted text, not the assistant. Run without --demo to ask the engine."
DEMO_PANEL_REPLY = "Demo reply: opening {panel}."
DEMO_SAMPLE_REPLY = "Demo reply: here is a sample."
#: Words in a demo question that bring up a connector's sample.
DEMO_WORDS = {"calendar": "calendar", "day": "calendar", "email": "email", "mail": "email", "bus": "redbus",
              "redbus": "redbus", "zepto": "zepto", "rapido": "rapido", "file": "system", "playing": "media"}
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
        self._memories_on = True
        self._connector_states = {cid: state for cid, _name, _tier, state, _detail, _auth in SEED_CONNECTORS}
        self._activity: dict[str, list[ActivityRow]] = {}
        self._subs = [
            bus.subscribe(CommandEvent, self._on_command),
            bus.subscribe(AskRequested, lambda e: self._spawn(self.reply(e))),
            bus.subscribe(NewConversation, self._on_new_conversation),
            bus.subscribe(UsageRequested, lambda _e: self._bus.emit(UsageSnapshot(summary=self.usage_summary()))),
            bus.subscribe(RunActionRequested, lambda e: self._run_sample(e.name)),
            bus.subscribe(ApprovalDecision, self._on_decision),
            bus.subscribe(ConnectRequested, lambda e: self._sign_in(e.connector_id, ConnectorState.CONNECTED)),
            bus.subscribe(DisconnectRequested, lambda e: self._sign_in(e.connector_id, ConnectorState.DISCONNECTED)),
            bus.subscribe(ActivityRequested, lambda e: self._bus.emit(
                ActivityLoaded(connector_id=e.connector_id, rows=self._activity.get(e.connector_id, [])))),
            bus.subscribe(MemorySwitchRequested, lambda _e: self._bus.emit(MemorySwitchState(on=self._memories_on))),
            bus.subscribe(MemorySwitchChange, self._on_memory_switch),
        ]

    def detach(self) -> None:
        """Stop answering the bus (the engine service answers instead)."""
        for sub in self._subs:
            sub.cancel()
        self._subs.clear()

    async def seed(self) -> None:
        for cid, *_rest in SEED_CONNECTORS:
            await self._bus.publish(self._connector_details(cid))
            await self._bus.publish(self._connector_status(cid))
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

    # --- demo connectors ------------------------------------------------------------

    @staticmethod
    def _connector_details(connector_id: str) -> ConnectorDetails:
        action, title, effect = DEMO_ACTIONS[connector_id]
        return ConnectorDetails(connector_id=connector_id, info={
            "description": "Demo connector: made-up data, nothing leaves this PC.",
            "hosts": DEMO_HOSTS.get(connector_id, []), "opens": DEMO_OPENS.get(connector_id, []),
            "actions": [{"name": action, "title": title, "effect": effect, "input_schema": {}}],
        })

    def _connector_status(self, connector_id: str) -> ConnectorStatus:
        _cid, name, tier, _state, detail, auth = next(c for c in SEED_CONNECTORS if c[0] == connector_id)
        return ConnectorStatus(connector_id=connector_id, name=name, tier=tier,
                               state=self._connector_states[connector_id], detail=detail, needs_sign_in=auth)

    def _sign_in(self, connector_id: str, state: ConnectorState) -> None:
        self._connector_states[connector_id] = state
        self._log(connector_id, "Demo sign-in" if state is ConnectorState.CONNECTED else "Demo sign-out")
        self._bus.emit(self._connector_status(connector_id))
        self._bus.emit(ConnectorSettled(connector_id=connector_id))
        self._bus.emit(Notice(text="Demo: signed in without an account." if state is ConnectorState.CONNECTED
                              else "Demo: signed out."))

    def _log(self, connector_id: str, summary: str) -> None:
        rows = self._activity.setdefault(connector_id, [])
        rows.insert(0, {"at": self._now(), "kind": "action", "summary": summary, "ok": True})

    def _on_memory_switch(self, event: MemorySwitchChange) -> None:
        self._memories_on = event.on
        self._bus.emit(MemorySwitchState(on=event.on))

    def _run_sample(self, action: str) -> None:
        connector_id = next((cid for cid, spec in DEMO_ACTIONS.items() if spec[0] == action), None)
        if connector_id is None:
            return
        self._log(connector_id, DEMO_ACTIONS[connector_id][1])
        self._bus.emit(self._sample(connector_id, action))

    def _sample(self, connector_id: str, action: str) -> Event:
        """What the engine would send back for this connector's action."""
        if connector_id == "mock":
            return Notice(text="Demo: done, sir. Nothing happened.")
        if connector_id == "email":
            return self._sample_send(action)
        if connector_id in ("redbus", "zepto", "rapido"):
            name = self._connector_status(connector_id).name
            return ConnectorResult(connector_id=connector_id, action=action, title=f"Demo hand-off: {name}",
                                   link=DEMO_LINK)
        title, items = self._sample_rows(connector_id, self._now())
        return ConnectorResult(connector_id=connector_id, action=action, title=title, items=items, private=True)

    def _sample_send(self, action: str) -> ApprovalRequested:
        return ApprovalRequested(
            approval_id=f"{DEMO_APPROVAL_PREFIX}{next(self._ids)}", execution_id=f"demo-{next(self._ids)}",
            request_type="CONNECTOR_ACTION", tool_name=action, on_screen_only=True, title="Demo: send this email?",
            fields=[PreviewField(label="To", value="Priya Raman <priya.raman@example.com>"),
                    PreviewField(label="Subject", value="Friday review: venue, dashboard and the way there")],
            body=DEMO_EMAIL_BODY, expires_at=self._now() + timedelta(minutes=15),
        )

    @staticmethod
    def _sample_rows(connector_id: str, now: datetime) -> tuple[str, list[ResultItem]]:
        if connector_id == "system":
            return "Demo files: \"budget\"", [
                ResultItem(title="Budget 2027.xlsx", subtitle="Documents", detail="Sample file, nothing to open."),
                ResultItem(title="budget-notes.txt", subtitle="Desktop", detail="Sample file, nothing to open."),
            ]
        if connector_id == "media":
            return "Demo: now playing", [ResultItem(title="Raindrops on a tin roof", subtitle="Sample Artist",
                                                    detail="Sample track. No player was asked.")]
        today = now.astimezone(IST).replace(hour=9, minute=30, second=0, microsecond=0)
        return "Demo day", [
            ResultItem(title="Stand-up", subtitle="15 min · video call", when=today,
                       detail="Sample event.\nEveryone says what they did, briefly."),
            ResultItem(title="Dentist", subtitle="45 min · 12 Lake Road", when=today + timedelta(hours=5),
                       detail="Sample event.\nBring the X-ray from last time."),
            ResultItem(title="Friday review", subtitle="1 h · Room 4", when=today + timedelta(days=1, hours=7.5),
                       detail="Sample event.\nAgenda: venue, dashboard, open questions."),
        ]

    def _on_decision(self, event: ApprovalDecision) -> None:
        """The demo confirmation: decided on the sheet like a real one, and nothing is sent."""
        if not event.approval_id.startswith(DEMO_APPROVAL_PREFIX):
            return
        self._bus.emit(ApprovalResolved(approval_id=event.approval_id, execution_id=event.execution_id,
                                        decision=event.decision))
        if event.decision == "APPROVED":
            self._bus.emit(ConnectorResult(connector_id="email", action="email_send", title="Demo email",
                                           text="Demo: approved. Nothing was sent, sir.",
                                           execution_id=event.execution_id))
        else:
            self._bus.emit(Notice(text="Demo: rejected. Nothing was sent."))

    # --- the demo assistant -----------------------------------------------------------

    async def reply(self, ask: AskRequested) -> None:
        """A scripted AssistantReply stream for `ask`, word by word, like the engine's."""
        reply_id = f"demo-reply-{next(self._ids)}"
        await self._bus.publish(AskAccepted(ask_id=ask.ask_id, conversation_id=self._conversation, reply_id=reply_id))
        words = {w.strip(".,!?").lower() for w in ask.text.split()}
        panel = next((p for p in PANELS if p in words), None)
        sample = None if panel else next((DEMO_WORDS[w] for w in DEMO_WORDS if w in words), None)
        text = self._reply_text(panel, sample)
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
        if sample:
            self._run_sample(DEMO_ACTIONS[sample][0])
        self._usage_calls += 1
        await self._bus.publish(UsageRecorded(provider=DEMO_PROVIDER, model=DEMO_MODEL, input_tokens=len(ask.text),
                                              output_tokens=len(text)))
        await self._bus.publish(UsageSnapshot(summary=self.usage_summary()))

    @staticmethod
    def _reply_text(panel: str | None, sample: str | None) -> str:
        if panel:
            return DEMO_PANEL_REPLY.format(panel=panel)
        if sample:
            return DEMO_SAMPLE_REPLY
        return DEMO_REPLY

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
                self._connector_states["mock"] = next(self._mock_state)
                await self._bus.publish(self._connector_status("mock"))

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
