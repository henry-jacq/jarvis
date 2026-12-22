import asyncio
import logging

import pytest

from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import AssistantReply, AudioLevel, Event, InputEvent, InputKind, InputSource, Notice


def wake() -> InputEvent:
    return InputEvent(kind=InputKind.WAKE, source=InputSource.KEYBOARD)


async def test_handlers_receive_their_event_type() -> None:
    bus = EventBus()
    seen: list[str] = []
    bus.subscribe(InputEvent, lambda e: seen.append(f"input:{e.kind}"))
    bus.subscribe(Notice, lambda e: seen.append(f"notice:{e.text}"))

    await bus.publish(wake())
    await bus.publish(Notice(text="hello"))

    assert seen == ["input:wake", "notice:hello"]


async def test_base_class_subscribers_see_subclasses_in_subscription_order() -> None:
    bus = EventBus()
    order: list[str] = []
    bus.subscribe(Event, lambda e: order.append("all"))
    bus.subscribe(InputEvent, lambda e: order.append("input"))
    bus.subscribe(Event, lambda e: order.append("all-again"))

    await bus.publish(wake())

    assert order == ["all", "input", "all-again"]


async def test_async_handlers_are_awaited() -> None:
    bus = EventBus()
    done: list[bool] = []

    async def slow(_: InputEvent) -> None:
        await asyncio.sleep(0.01)
        done.append(True)

    bus.subscribe(InputEvent, slow)
    await bus.publish(wake())
    assert done == [True]


async def test_a_failing_handler_does_not_stop_the_others(caplog: pytest.LogCaptureFixture) -> None:
    bus = EventBus()
    seen: list[str] = []

    def broken(_: InputEvent) -> None:
        raise RuntimeError("boom")

    bus.subscribe(InputEvent, broken)
    bus.subscribe(InputEvent, lambda e: seen.append("ok"))

    with caplog.at_level(logging.ERROR):
        await bus.publish(wake())

    assert seen == ["ok"]
    assert "boom" in caplog.text


async def test_cancelled_subscriptions_stop_receiving() -> None:
    bus = EventBus()
    seen: list[InputEvent] = []
    sub = bus.subscribe(InputEvent, seen.append)
    await bus.publish(wake())
    sub.cancel()
    sub.cancel()  # cancelling twice is harmless
    await bus.publish(wake())
    assert len(seen) == 1


async def test_history_is_bounded_and_skips_high_rate_events() -> None:
    bus = EventBus(history_size=3)
    for i in range(5):
        await bus.publish(Notice(text=str(i)))
    await bus.publish(AudioLevel(level=0.5))

    assert [e.text for e in bus.history] == ["2", "3", "4"]  # type: ignore[attr-defined]


async def test_private_events_are_delivered_but_not_kept() -> None:
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(Event, seen.append)
    private = AssistantReply(conversation_id="c1", reply_id="r1", done=True, outcome="Lunch at one.", private=True)
    public = Notice(text="hello")

    await bus.publish(private)
    await bus.publish(public)

    assert seen == [private, public]
    assert bus.history == [public]


async def test_emit_from_sync_code_delivers_in_order() -> None:
    bus = EventBus()
    seen: list[str] = []
    bus.subscribe(Notice, lambda e: seen.append(e.text))

    for text in ("a", "b", "c"):
        bus.emit(Notice(text=text))
    await bus.drain()

    assert seen == ["a", "b", "c"]


def test_emit_needs_a_running_loop() -> None:
    with pytest.raises(RuntimeError):
        EventBus().emit(wake())


async def test_other_threads_can_publish_once_a_loop_is_attached() -> None:
    import threading

    bus = EventBus()
    got: list[Notice] = []
    bus.subscribe(Notice, got.append)
    assert bus.emit_threadsafe(Notice(text="too early")) is False  # no loop yet

    bus.attach_loop()
    worker = threading.Thread(target=lambda: bus.emit_threadsafe(Notice(text="from a worker thread")))
    worker.start()
    worker.join()
    for _ in range(20):
        await asyncio.sleep(0.01)
        if got:
            break
    await bus.drain()
    assert [n.text for n in got] == ["from a worker thread"]
