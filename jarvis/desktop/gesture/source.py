"""Gesture source: reads the capture process's queue on the GUI loop and publishes InputEvents.

Everything downstream sees the same `InputEvent`s the keyboard produces, with
``source=InputSource.GESTURE``. The queue is polled with a QTimer (non-blocking
``get_nowait``), so the GUI thread never waits on the camera.

Nothing here imports OpenCV or MediaPipe; only the child process does.
"""

from __future__ import annotations

import logging
import queue as queue_mod
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer

from jarvis.desktop.gesture.capture import CaptureSettings, CaptureStatus, GestureProcess
from jarvis.desktop.gesture.types import Gesture, GestureHit, HandFrame
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import CameraState, CameraStatus, InputEvent, InputKind, InputSource, Notice, NoticeLevel

log = logging.getLogger(__name__)

POLL_MS = 8  # about 120 Hz, faster than any webcam
LATENCY_WINDOW = 600  # samples kept for latency_stats()
#: How far a full-width hand movement moves the window, in logical pixels.
MOVE_SCALE_X = 1600.0
MOVE_SCALE_Y = 900.0

#: Gesture -> HUD input. Swipes follow the hand: the camera image is mirrored, so a
#: hand moving to the user's left travels right in camera coordinates. The classifier
#: reports direction as seen by the user, and a swipe left pulls the next panel in
#: from the right, like swiping on a phone; a swipe right goes back.
GESTURE_INPUT: dict[Gesture, InputKind] = {
    Gesture.WAKE: InputKind.WAKE,
    Gesture.SELECT: InputKind.SELECT,
    Gesture.DISMISS: InputKind.DISMISS,
    Gesture.SWIPE_LEFT: InputKind.NEXT_PANEL,
    Gesture.SWIPE_RIGHT: InputKind.PREV_PANEL,
    Gesture.MOVE: InputKind.MOVE,
    Gesture.ZOOM: InputKind.ZOOM,
    Gesture.POINT_DOWN: InputKind.FOCUS_NEXT,
    Gesture.POINT_UP: InputKind.FOCUS_PREV,
}

#: Camera states worth a one-line notice (LIVE and OFF show as the CAM LIVE chip instead).
_STATUS_NOTICES: dict[CameraState, tuple[str, NoticeLevel]] = {
    CameraState.NO_CAMERA: ("No camera found; gestures are off. Keyboard still works.", NoticeLevel.WARNING),
    CameraState.OPEN_FAILED: ("The camera is in use or blocked; gestures are off.", NoticeLevel.WARNING),
    CameraState.MODEL_MISSING: (
        "Gesture model missing. Run `jarvis desktop --get-gesture-model` once.", NoticeLevel.WARNING,
    ),
    CameraState.ERROR: ("Gesture camera stopped.", NoticeLevel.ERROR),
}


Observer = Callable[[HandFrame, list[GestureHit], list[tuple[GestureHit, InputEvent]]], None]


class Classifier(Protocol):
    """What the source needs from step 1's GestureClassifier."""

    def update(self, frame: HandFrame) -> list[GestureHit]: ...

    def reset(self) -> None: ...

    @property
    def armed(self) -> bool: ...


class CaptureControl(Protocol):
    """What the source needs from GestureProcess (a fake in tests)."""

    queue: Any

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def is_alive(self) -> bool: ...


def hit_to_input(hit: GestureHit) -> InputEvent | None:
    kind = GESTURE_INPUT.get(hit.gesture)
    if kind is None:
        return None
    if kind is InputKind.MOVE:
        return InputEvent(kind=kind, source=InputSource.GESTURE, dx=hit.dx * MOVE_SCALE_X, dy=hit.dy * MOVE_SCALE_Y)
    if kind is InputKind.ZOOM:
        return InputEvent(kind=kind, source=InputSource.GESTURE, value=hit.value)
    return InputEvent(kind=kind, source=InputSource.GESTURE)


def _percentiles(samples: deque[float]) -> dict[str, float]:
    if not samples:
        return {"count": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0}
    ordered = sorted(samples)

    def pick(q: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))] * 1000.0, 2)

    return {"count": len(ordered), "p50": pick(0.50), "p95": pick(0.95), "p99": pick(0.99)}


class GestureSource(QObject):
    def __init__(
        self,
        bus: EventBus,
        classifier: Classifier,
        process: CaptureControl,
        clock: Callable[[], float] = time.perf_counter,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._classifier = classifier
        self._process = process
        self._clock = clock
        self._state = CameraState.OFF
        self._event_latency: deque[float] = deque(maxlen=LATENCY_WINDOW)
        self._landmark_latency: deque[float] = deque(maxlen=LATENCY_WINDOW)
        #: Called after each frame with (frame, hits, [(hit, event emitted)]): the debug overlay, recorder and bench.
        self._observers: list[Observer] = []
        #: The last status from the capture process (LIVE carries the camera's real size and fps).
        self.last_status: CaptureStatus | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.poll)

    @property
    def state(self) -> CameraState:
        return self._state

    @property
    def classifier(self) -> Classifier:
        return self._classifier

    def add_observer(self, observer: Observer) -> None:
        self._observers.append(observer)

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def start(self) -> None:
        if self.running:
            return
        try:
            self._classifier.reset()
            self._process.start()
        except Exception as exc:
            log.exception("Could not start the gesture process")
            self._report(CameraState.ERROR, str(exc))
            return
        self._report(CameraState.STARTING)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        try:
            self._process.stop()
        except Exception:
            log.exception("Could not stop the gesture process cleanly")
        if self._state is not CameraState.OFF:
            self._report(CameraState.OFF)

    def poll(self) -> None:
        """Drain whatever the capture process has sent; never blocks, never raises."""
        try:
            for _ in range(8):  # bounded per tick; the queue holds 2 anyway
                try:
                    message = self._process.queue.get_nowait()
                except queue_mod.Empty:
                    break
                if isinstance(message, CaptureStatus):
                    self._on_status(message)
                elif isinstance(message, HandFrame):
                    self._on_frame(message)
            if self.running and self._state is CameraState.LIVE and not self._process.is_alive():
                self._timer.stop()
                self._report(CameraState.ERROR, "The capture process exited.")
        except Exception as exc:
            log.exception("Gesture source failed; stopping it")
            self._timer.stop()
            try:
                self._process.stop()
            finally:
                self._report(CameraState.ERROR, str(exc))

    def _on_status(self, status: CaptureStatus) -> None:
        self.last_status = status
        state = CameraState(status.state)
        if state is CameraState.OFF:
            if self._state is CameraState.LIVE or self._state is CameraState.STARTING:
                self._report(CameraState.OFF)
            self._timer.stop()
            return
        if state not in (CameraState.STARTING, CameraState.LIVE):
            self._timer.stop()  # a terminal problem: the child is exiting
        self._report(state, status.detail)

    def _on_frame(self, frame: HandFrame) -> None:
        if frame.t_landmarks:
            self._landmark_latency.append(frame.t_landmarks - frame.t_frame)
        hits = self._classifier.update(frame)
        events: list[tuple[GestureHit, InputEvent]] = []
        for hit in hits:
            event = hit_to_input(hit)
            if event is None:
                continue
            self._event_latency.append(self._clock() - hit.t_frame)
            self._bus.emit(event)
            events.append((hit, event))
        for observer in self._observers:
            try:
                observer(frame, hits, events)
            except Exception:  # a debugging aid must never break input
                log.exception("Gesture observer failed")

    def _report(self, state: CameraState, detail: str = "") -> None:
        changed = state is not self._state
        self._state = state
        self._bus.emit(CameraStatus(state=state, detail=detail))
        if changed and state in _STATUS_NOTICES:
            text, level = _STATUS_NOTICES[state]
            self._bus.emit(Notice(text=text, level=level))

    def latency_stats(self) -> dict[str, dict[str, float]]:
        """Milliseconds, over the last LATENCY_WINDOW samples: frame -> event, and frame -> landmarks."""
        return {"frame_to_event": _percentiles(self._event_latency),
                "frame_to_landmarks": _percentiles(self._landmark_latency)}


def make_gesture_source(bus: EventBus, parent: QObject | None = None) -> GestureSource:
    """Build the real source: step 1's classifier and config, plus the capture process.

    Imported lazily so the app never loads gesture code while gestures are off.
    """
    from jarvis.desktop.config.gestures import load_gesture_config
    from jarvis.desktop.gesture.classifier import GestureClassifier
    from jarvis.desktop.gesture.model import ensure_model

    config = load_gesture_config()
    settings = CaptureSettings(
        camera_index=config.camera.index,
        target_fps=config.camera.target_fps,
        max_hands=config.camera.max_hands,
        model_path=ensure_model(download=False),
    )
    return GestureSource(bus, GestureClassifier(config), GestureProcess(settings), parent=parent)
