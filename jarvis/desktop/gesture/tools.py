"""Owner tools for Phase 2 steps 3 and 4: record landmark fixtures and benchmark gestures.

Both run against a live `GestureSource` (they observe it, never replace it) and report
through `GestureDebug`'s banner. Each waits for the camera to go live, so the cold
MediaPipe import (several seconds) is not counted.

- `RecordSession`: a 3-second countdown, then N seconds of frames into a fixture JSON.
- `BenchSession`: N seconds of latency (and, with idle=True, false-trigger) statistics.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer

from jarvis.desktop.gesture import bench as bench_mod
from jarvis.desktop.gesture.recording import save_fixture
from jarvis.desktop.gesture.types import Gesture, GestureHit, HandFrame
from jarvis.desktop.ui.gesture_debug import GestureDebug
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import CameraState, CameraStatus, InputEvent

TICK_MS = 100
COUNTDOWN_S = 3
START_TIMEOUT_S = 60.0  # camera open plus a cold MediaPipe import
_TERMINAL = {CameraState.NO_CAMERA, CameraState.OPEN_FAILED, CameraState.MODEL_MISSING, CameraState.ERROR}

Done = Callable[[int, str], None]


def _camera_info(source: Any) -> dict[str, Any]:
    status = getattr(source, "last_status", None)
    if status is None:
        return {}
    return {"width": getattr(status, "width", 0), "height": getattr(status, "height", 0),
            "fps_reported": getattr(status, "camera_fps", 0.0)}


class _Session(QObject):
    """Shared plumbing: wait for LIVE, tick a clock, finish once."""

    def __init__(self, source: Any, debug: GestureDebug, bus: EventBus, done: Done,
                 clock: Callable[[], float] = time.perf_counter, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.source = source
        self.debug = debug
        self.done = done
        self.clock = clock
        self.phase = "waiting"
        self._t_created = clock()
        self._t_phase = self._t_created
        self._finished = False
        source.add_observer(self._observe)
        self._status_sub = bus.subscribe(CameraStatus, self._on_status)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)

    def start(self) -> None:
        self.debug.set_banner(self._waiting_text())
        self._timer.start()

    def _waiting_text(self) -> str:
        return "STARTING CAMERA"

    def _on_status(self, status: CameraStatus) -> None:
        if self._finished:
            return
        if status.state in _TERMINAL:
            self.finish(1, f"Camera problem: {status.state} {status.detail}".strip())
        elif status.state is CameraState.LIVE and self.phase == "waiting":
            self._go_live()

    def _go_live(self) -> None:
        raise NotImplementedError

    def _enter(self, phase: str) -> None:
        self.phase = phase
        self._t_phase = self.clock()

    def _observe(self, frame: HandFrame, hits: list[GestureHit], events: list[tuple[GestureHit, InputEvent]]) -> None:
        raise NotImplementedError

    def tick(self) -> None:
        if self._finished:
            return
        if self.phase == "waiting" and self.clock() - self._t_created > START_TIMEOUT_S:
            self.finish(1, "The camera did not go live within a minute.")

    def finish(self, code: int, message: str) -> None:
        if self._finished:
            return
        self._finished = True
        self.phase = "done"
        self._timer.stop()
        self._status_sub.cancel()
        self.debug.set_banner("")
        self.done(code, message)


class RecordSession(_Session):
    def __init__(self, source: Any, debug: GestureDebug, bus: EventBus, name: str, seconds: float,
                 out_dir: Path, done: Done, clock: Callable[[], float] = time.perf_counter,
                 countdown: int = COUNTDOWN_S, parent: QObject | None = None) -> None:
        super().__init__(source, debug, bus, done, clock, parent)
        self.name = name
        self.seconds = seconds
        self.out_dir = out_dir
        self.countdown = countdown
        self.frames: list[HandFrame] = []
        self.gestures: list[Gesture] = []

    def _go_live(self) -> None:
        self._enter("countdown")
        self.tick()

    def _observe(self, frame: HandFrame, hits: list[GestureHit], events: list[tuple[GestureHit, InputEvent]]) -> None:
        if self.phase == "recording":
            self.frames.append(frame)
            self.gestures += [hit.gesture for hit in hits]

    def tick(self) -> None:
        super().tick()
        if self._finished:
            return
        elapsed = self.clock() - self._t_phase
        if self.phase == "countdown":
            left = self.countdown - int(elapsed)
            if left <= 0:
                self._enter("recording")
                self.debug.set_banner(f"RECORDING {self.name}", int(round(self.seconds)))
            else:
                self.debug.set_banner(f"GET READY: {self.name}", left)
        elif self.phase == "recording":
            left = self.seconds - elapsed
            if left <= 0:
                self._save()
            else:
                self.debug.set_banner(f"RECORDING {self.name}", int(left) + 1)

    def _save(self) -> None:
        if not self.frames:
            self.finish(1, "No frames arrived from the camera; nothing was saved.")
            return
        path = save_fixture(self.out_dir / f"{self.name}.json", self.name, self.frames,
                            self.gestures, _camera_info(self.source))
        hands = sum(1 for frame in self.frames if frame.hands)
        seen = ", ".join(str(g) for g in self.gestures) or "none"
        self.finish(0, f"Saved {len(self.frames)} frames ({hands} with hands) to {path}. Gestures seen: {seen}.")


class BenchSession(_Session):
    def __init__(self, source: Any, debug: GestureDebug, bus: EventBus, seconds: float, idle: bool,
                 logs_dir: Path, done: Done, requested_fps: int = 0,
                 clock: Callable[[], float] = time.perf_counter, parent: QObject | None = None) -> None:
        super().__init__(source, debug, bus, done, clock, parent)
        self.seconds = seconds
        self.idle = idle
        self.logs_dir = logs_dir
        self.stats = bench_mod.BenchStats(requested_fps)
        self.summary: dict[str, Any] | None = None
        self._pending_hud: dict[str, float] = {}  # InputEvent id -> t_frame
        # Subscribed after the HUD bridge, so delivery here means the bridge has applied the event.
        self._input_sub = bus.subscribe(InputEvent, self._on_input)

    def _label(self) -> str:
        return "IDLE TEST: work normally" if self.idle else "BENCH: make gestures"

    def _go_live(self) -> None:
        status = getattr(self.source, "last_status", None)
        if status is not None:
            self.stats.on_camera(getattr(status, "width", 0), getattr(status, "height", 0),
                                 getattr(status, "camera_fps", 0.0))
        self._enter("measuring")
        self.debug.set_banner(self._label(), int(round(self.seconds)))

    def _observe(self, frame: HandFrame, hits: list[GestureHit], events: list[tuple[GestureHit, InputEvent]]) -> None:
        if self.phase != "measuring":
            return
        self.stats.on_frame(frame)
        now = self.clock()
        for hit, event in events:
            self.stats.on_event(str(hit.gesture), hit.t_frame, frame.t_landmarks, now)
            self._pending_hud[event.id] = hit.t_frame

    def _on_input(self, event: InputEvent) -> None:
        t_frame = self._pending_hud.pop(event.id, None)
        if t_frame is not None:
            self.stats.on_hud(t_frame, self.clock())

    def tick(self) -> None:
        super().tick()
        if self._finished or self.phase != "measuring":
            return
        left = self.seconds - (self.clock() - self._t_phase)
        if left <= 0:
            self._report()
        else:
            self.debug.set_banner(self._label(), int(left) + 1)

    def _report(self) -> None:
        self._input_sub.cancel()
        duration = self.clock() - self._t_phase
        self.summary = self.stats.summary(self._t_phase, duration, self.idle)
        path = bench_mod.write_report(self.summary, self.logs_dir)
        ok = bench_mod.passed(self.summary)
        self.finish(0 if ok else 1, json.dumps(self.summary, indent=2) + f"\nReport written to {path}")
