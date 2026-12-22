"""The desktop side of the assistant: local events, and joining streamed replies.

The HUD asks through local bus events (`AskRequested`, `NewConversation`, `UsageRequested`).
In live mode the service bridge turns them into REST calls; with `--demo` the mock source
answers them. Either way the answers come back as the same events, so the panels never
know which one is on the other end.

These events are desktop-only: they are not in `jarvis.kernel.events`, so they can never
arrive from the network (the wire codec decodes only kernel events).

No Qt here, so the joining rules are testable on their own.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field

from jarvis.kernel.events import PANELS, AssistantReply, Event

#: The intent whose reply switches a HUD panel. The engine puts the panel id in `outcome`.
SHOW_PANEL_INTENT = "hud.show_panel"
#: Replies for reply ids nobody asked for yet are kept this long (they may beat the REST answer).
PENDING_LIMIT = 32
#: Why an ask wasn't sent while the engine service is down (shown in the command box).
SERVICE_OFFLINE = "Service offline"


class AskRequested(Event):
    """The owner typed something into the command box."""

    ask_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    text: str
    source: str = "typed"


class AskAccepted(Event):
    """The engine took the request; its reply streams as AssistantReply events with `reply_id`."""

    ask_id: str
    conversation_id: str
    reply_id: str


class AskFailed(Event):
    """The request never reached the engine (offline, refused, timed out)."""

    ask_id: str
    detail: str


class NewConversation(Event):
    """Forget the session's conversation; the next ask starts a new one."""


class UsageRequested(Event):
    """The Usage panel wants a fresh summary."""


class UsageSnapshot(Event):
    """A usage summary (the fields of `jarvis.engine.schemas.assistant.UsageSummary`)."""

    summary: dict[str, Any]


def panel_from_outcome(outcome: str) -> str | None:
    """The panel a `hud.show_panel` reply names: the outcome is the panel id (any panel word in it is accepted)."""
    text = outcome.strip().lower()
    if text in PANELS:
        return text
    words = {w.strip(".,:;!?'\"") for w in text.split()}
    return next((p for p in PANELS if p in words), None)


def spoken_outcome(reply: Reply) -> str:
    """What to say after a reply's text: its outcome, unless the text already said it."""
    outcome = reply.outcome.strip()
    if not outcome or reply.error or (reply.intent == SHOW_PANEL_INTENT and outcome.lower() in PANELS):
        return ""
    said, line = _words(reply.text), _words(outcome)
    return "" if said[-len(line):] == line else outcome


def _words(text: str) -> list[str]:
    return [w for w in (word.strip(".,:;!?…'\"").casefold() for word in text.split()) if w]


def plain(value: Any) -> dict[str, Any]:
    """A pydantic model, a dict or a simple object as a plain dict."""
    if isinstance(value, dict):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dict(dump())
    return dict(vars(value))


@dataclass
class Reply:
    """One reply, joined from its delta events."""

    reply_id: str
    conversation_id: str = ""
    chunks: dict[int, str] = field(default_factory=dict)
    final: AssistantReply | None = None

    @property
    def text(self) -> str:
        return "".join(self.chunks[seq] for seq in sorted(self.chunks))

    @property
    def done(self) -> bool:
        return self.final is not None

    @property
    def intent(self) -> str | None:
        return self.final.intent if self.final else None

    @property
    def outcome(self) -> str:
        return self.final.outcome if self.final else ""

    @property
    def private(self) -> bool:
        return bool(self.final and self.final.private)

    def forget_outcome(self) -> None:
        """Drop a private outcome once it has been shown."""
        if self.final is not None:
            self.final = self.final.model_copy(update={"outcome": ""})

    @property
    def fallback(self) -> bool:
        return bool(self.final and self.final.fallback)

    @property
    def error(self) -> str:
        return (self.final.error or "") if self.final else ""


class ReplyAssembler:
    """Joins AssistantReply deltas by reply_id in seq order.

    Out-of-order events are placed by `seq`; a repeated `seq` (a replayed or duplicated
    event) is ignored. Several replies can stream at once.
    """

    def __init__(self) -> None:
        self._replies: dict[str, Reply] = {}

    def add(self, event: AssistantReply) -> tuple[Reply, bool]:
        """Apply one event; returns the reply and whether this event just finished it."""
        reply = self._replies.get(event.reply_id)
        if reply is None:
            reply = self._replies[event.reply_id] = Reply(event.reply_id, event.conversation_id)
            while len(self._replies) > PENDING_LIMIT:
                del self._replies[next(iter(self._replies))]
        if event.seq in reply.chunks:
            return reply, False
        reply.chunks[event.seq] = event.delta
        finished = event.done and reply.final is None
        if finished:
            reply.final = event
        return reply, finished

    def get(self, reply_id: str) -> Reply | None:
        return self._replies.get(reply_id)

    def clear(self) -> None:
        self._replies.clear()
