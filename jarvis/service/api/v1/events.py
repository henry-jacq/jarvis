"""`/api/v1/events`: the engine bus as a WebSocket stream of typed events.

Each message is ``{"type": <event class>, "data": <fields>}`` (see
`jarvis.kernel.events.event_to_json`). ``?after=<event id>`` replays the bus history
after that event first, so a reconnecting client catches up; an unknown or missing id
replays the whole history (the bus keeps the last 500 events). Each client gets a
bounded queue: one that falls that far behind is disconnected rather than slowing the bus.
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from jarvis.engine import domain_events
from jarvis.kernel.events import Event, event_to_json
from jarvis.service.auth import is_authorized

router = APIRouter(tags=["Events"])

QUEUE_SIZE = 1000
#: Close codes: 1008 policy violation (bad token), 1013 try again later (fell behind).
CLOSE_UNAUTHORIZED = 1008
CLOSE_TOO_SLOW = 1013


def _after(history: list[Event], after: str | None) -> list[Event]:
    if after:
        for index, item in enumerate(history):
            if item.id == after:
                return history[index + 1 :]
    return history


@router.websocket("/events")
async def stream_events(websocket: WebSocket, after: str | None = None) -> None:
    if not is_authorized(websocket):
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return

    bus = domain_events.bus
    bus.ensure_loop()  # the service attaches at start-up; this covers embedded and test apps
    queue: asyncio.Queue[Event | None] = asyncio.Queue(maxsize=QUEUE_SIZE)

    def deliver(item: Event) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:  # too slow: drop the backlog and tell the sender to stop
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)

    # Subscribe and snapshot the history without awaiting in between: nothing is missed or repeated.
    subscription = bus.subscribe(Event, deliver)
    backlog = _after(bus.history, after)
    await websocket.accept()

    async def watch_disconnect() -> None:
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    watcher = asyncio.create_task(watch_disconnect())
    try:
        for item in backlog:
            await websocket.send_json(event_to_json(item))
        while True:
            getter = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({getter, watcher}, return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                getter.cancel()
                return
            item = getter.result()
            if item is None:
                await websocket.close(code=CLOSE_TOO_SLOW)
                return
            await websocket.send_json(event_to_json(item))
    except (WebSocketDisconnect, RuntimeError):
        return
    finally:
        subscription.cancel()
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await watcher
