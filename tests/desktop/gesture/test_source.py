"""The gesture source with a fake capture process and a fake classifier: no camera, no MediaPipe."""

from __future__ import annotations

import queue

import pytest

from jarvis.desktop.gesture.capture import QUEUE_SIZE, CaptureStatus, put_latest
from jarvis.desktop.gesture.source import MOVE_SCALE_X, MOVE_SCALE_Y, GestureSource, hit_to_input
from jarvis.desktop.gesture.types import Gesture, GestureHit, HandFrame
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import CameraState, CameraStatus, InputEvent, InputKind, InputSource, Notice


class FakeProcess:
    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
        self.alive = False
        self.starts = self.stops = 0

    def start(self) -> None:
        self.starts += 1
        self.alive = True

    def stop(self) -> None:
        self.stops += 1
        self.alive = False

    def is_alive(self) -> bool:
        return self.alive


class FakeClassifier:
    """Returns whatever hits are scripted for the next frame."""

    def __init__(self) -> None:
        self.script: list[list[GestureHit]] = []
        self.frames: list[HandFrame] = []
        self.resets = 0

    def update(self, frame: HandFrame) -> list[GestureHit]:
        self.frames.append(frame)
        return self.script.pop(0) if self.script else []

    def reset(self) -> None:
        self.resets += 1

    @property
    def armed(self) -> bool:
        return True


@pytest.fixture
def rig(qapp):  # noqa: ANN001, ANN201
    bus = EventBus()
    process, classifier = FakeProcess(), FakeClassifier()
    clock = iter(float(i) for i in range(10, 10_000))
    source = GestureSource(bus, classifier, process, clock=lambda: next(clock) * 0.001)
    return bus, process, classifier, source


@pytest.mark.parametrize(
    ("gesture", "kind"),
    [
        (Gesture.WAKE, InputKind.WAKE), (Gesture.SELECT, InputKind.SELECT), (Gesture.DISMISS, InputKind.DISMISS),
        (Gesture.SWIPE_LEFT, InputKind.NEXT_PANEL), (Gesture.SWIPE_RIGHT, InputKind.PREV_PANEL),
        (Gesture.POINT_DOWN, InputKind.FOCUS_NEXT), (Gesture.POINT_UP, InputKind.FOCUS_PREV),
    ],
)
def test_each_gesture_maps_to_the_keyboard_vocabulary(gesture: Gesture, kind: InputKind) -> None:
    event = hit_to_input(GestureHit(gesture, t_frame=0.0))
    assert event == InputEvent(kind=kind, source=InputSource.GESTURE, id=event.id, ts=event.ts)


def test_move_and_zoom_carry_their_values() -> None:
    move = hit_to_input(GestureHit(Gesture.MOVE, t_frame=0.0, dx=0.25, dy=-0.5))
    assert (move.kind, move.dx, move.dy) == (InputKind.MOVE, 0.25 * MOVE_SCALE_X, -0.5 * MOVE_SCALE_Y)
    zoom = hit_to_input(GestureHit(Gesture.ZOOM, t_frame=0.0, value=-2.0))
    assert (zoom.kind, zoom.value) == (InputKind.ZOOM, -2.0)


def test_the_queue_keeps_only_the_newest_frames() -> None:
    q: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
    for i in range(5):
        put_latest(q, i)
    assert [q.get_nowait(), q.get_nowait()] == [3, 4]


async def test_frames_become_input_events_with_latency(rig) -> None:  # noqa: ANN001
    bus, process, classifier, source = rig
    source.start()
    assert process.starts == 1 and classifier.resets == 1 and source.running
    process.queue.put(CaptureStatus("live"))
    classifier.script = [[GestureHit(Gesture.WAKE, t_frame=0.002)]]
    process.queue.put(HandFrame(t_frame=0.002, t_landmarks=0.006))
    source.poll()
    await bus.drain()

    kinds = [e.kind for e in bus.history if isinstance(e, InputEvent)]
    assert kinds == [InputKind.WAKE]
    assert all(e.source is InputSource.GESTURE for e in bus.history if isinstance(e, InputEvent))
    assert source.state is CameraState.LIVE
    stats = source.latency_stats()
    assert stats["frame_to_landmarks"]["p95"] == pytest.approx(4.0)
    assert stats["frame_to_event"]["count"] == 1 and stats["frame_to_event"]["p50"] == pytest.approx(8.0)


async def test_a_missing_camera_is_reported_once_and_polling_stops(rig) -> None:  # noqa: ANN001
    bus, process, _classifier, source = rig
    source.start()
    process.queue.put(CaptureStatus("no_camera", "No camera at index 0."))
    source.poll()
    source.poll()
    await bus.drain()
    states = [e.state for e in bus.history if isinstance(e, CameraStatus)]
    assert states == [CameraState.STARTING, CameraState.NO_CAMERA]
    notices = [e.text for e in bus.history if isinstance(e, Notice)]
    assert len(notices) == 1 and "No camera" in notices[0]
    assert not source.running


async def test_a_crashed_child_or_a_bad_message_never_raises(rig) -> None:  # noqa: ANN001
    bus, process, classifier, source = rig
    source.start()
    process.queue.put(CaptureStatus("live"))
    source.poll()
    process.alive = False  # the child died without saying so
    source.poll()
    await bus.drain()
    assert source.state is CameraState.ERROR and not source.running

    def boom(_frame: HandFrame) -> list[GestureHit]:
        raise RuntimeError("classifier bug")

    classifier.update = boom  # type: ignore[method-assign]
    source.start()
    process.queue.put(HandFrame(t_frame=1.0))
    source.poll()  # must not raise
    await bus.drain()
    assert source.state is CameraState.ERROR and process.stops >= 1


async def test_stop_turns_the_camera_off(rig) -> None:  # noqa: ANN001
    bus, process, _classifier, source = rig
    source.start()
    process.queue.put(CaptureStatus("live"))
    source.poll()
    source.stop()
    await bus.drain()
    assert source.state is CameraState.OFF and process.stops == 1 and not source.running
