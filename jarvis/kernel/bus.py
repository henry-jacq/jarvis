"""In-process async pub/sub with typed events and a replay log.

Handlers subscribe to an event class and also receive its subclasses, so
subscribing to ``Event`` sees everything. Handlers may be plain functions or
coroutines; they run in subscription order and must return quickly (start a
task for slow work). One failing handler is logged and never stops the others.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from jarvis.kernel.events import Event

log = logging.getLogger(__name__)

E = TypeVar("E", bound=Event)
Handler = Callable[[Any], Awaitable[None] | None]

_order = itertools.count()


@dataclass(eq=False)
class Subscription:
    bus: EventBus
    event_type: type[Event]
    handler: Handler
    order: int = field(default_factory=lambda: next(_order))

    def cancel(self) -> None:
        self.bus._remove(self)


class EventBus:
    def __init__(self, history_size: int = 500) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: dict[type[Event], list[Subscription]] = {}
        self._history: deque[Event] = deque(maxlen=history_size)
        self._pending: set[asyncio.Task[None]] = set()

    def subscribe(self, event_type: type[E], handler: Callable[[E], Awaitable[None] | None]) -> Subscription:
        sub = Subscription(self, event_type, handler)
        self._subs.setdefault(event_type, []).append(sub)
        return sub

    def _remove(self, sub: Subscription) -> None:
        subs = self._subs.get(sub.event_type, [])
        if sub in subs:
            subs.remove(sub)

    def _matching(self, event_type: type[Event]) -> list[Subscription]:
        found = [sub for cls in event_type.__mro__ for sub in self._subs.get(cls, ())]
        return sorted(found, key=lambda s: s.order)

    async def publish(self, event: Event) -> None:
        if type(event).record:
            self._history.append(event)
        for sub in self._matching(type(event)):
            try:
                result = sub.handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("Handler %r failed on %s", sub.handler, type(event).__name__)

    def emit(self, event: Event) -> None:
        """Publish from synchronous code, such as a Qt slot, on the running loop."""
        task = asyncio.get_running_loop().create_task(self.publish(event))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    def attach_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Tie the bus to the event loop that runs it, so other threads can publish."""
        self._loop = loop or asyncio.get_running_loop()

    def ensure_loop(self) -> None:
        """Attach the running loop unless a live one is attached already."""
        if self._loop is None or self._loop.is_closed() or not self._loop.is_running():
            self.attach_loop()

    def detach_loop(self) -> None:
        self._loop = None

    def emit_threadsafe(self, event: Event) -> bool:
        """Publish from any thread (the engine runs in worker threads). False if no loop is attached."""
        loop = self._loop
        if loop is None or loop.is_closed():
            log.debug("Dropped %s: no event loop attached to the bus", type(event).__name__)
            return False
        loop.call_soon_threadsafe(self.emit, event)
        return True

    async def drain(self) -> None:
        """Wait until every event passed to ``emit`` has been delivered."""
        while True:
            waiting = [task for task in self._pending if not task.done()]
            if not waiting:
                # Awaiting only finished tasks never yields, so their done-callbacks
                # would never run; drop them here instead of spinning forever.
                self._pending.difference_update([task for task in self._pending if task.done()])
                return
            await asyncio.gather(*waiting)

    @property
    def history(self) -> list[Event]:
        return list(self._history)
