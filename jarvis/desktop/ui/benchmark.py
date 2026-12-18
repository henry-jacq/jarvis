"""Scripted run through every HUD transition while measuring frame times.

Used for the Phase 1 exit criterion (60 fps on integrated graphics):
``uv run jarvis desktop --benchmark 20``.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import Command, CommandEvent, InputEvent, InputKind, InputSource
from jarvis.desktop.ui.frame_stats import FrameStats

WARMUP_MS = 1500
STEP_MS = 700

_S = InputSource.MOCK
SCRIPT: tuple[InputEvent | CommandEvent, ...] = (
    InputEvent(kind=InputKind.WAKE, source=_S),
    CommandEvent(command=Command.MOCK_JOB, source=_S),
    InputEvent(kind=InputKind.NEXT_PANEL, source=_S),
    InputEvent(kind=InputKind.FOCUS_NEXT, source=_S),
    InputEvent(kind=InputKind.NEXT_PANEL, source=_S),
    InputEvent(kind=InputKind.NEXT_PANEL, source=_S),
    InputEvent(kind=InputKind.FOCUS_NEXT, source=_S),
    InputEvent(kind=InputKind.NEXT_PANEL, source=_S),
    InputEvent(kind=InputKind.ZOOM, source=_S, value=2),
    CommandEvent(command=Command.MOCK_NOTICE, source=_S),
    InputEvent(kind=InputKind.ZOOM, source=_S, value=-2),
    InputEvent(kind=InputKind.PREV_PANEL, source=_S),
    InputEvent(kind=InputKind.DISMISS, source=_S),
    InputEvent(kind=InputKind.DISMISS, source=_S),
    InputEvent(kind=InputKind.SELECT, source=_S),
)


class Benchmark(QObject):
    def __init__(
        self,
        bus: EventBus,
        stats: FrameStats,
        seconds: float,
        on_done: Callable[[dict[str, float]], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._stats = stats
        self._on_done = on_done
        self._steps = itertools.cycle(SCRIPT)
        self._step_timer = QTimer(self)
        self._step_timer.setInterval(STEP_MS)
        self._step_timer.timeout.connect(self._step)
        self._end_timer = QTimer(self)
        self._end_timer.setSingleShot(True)
        self._end_timer.setInterval(round(seconds * 1000))
        self._end_timer.timeout.connect(self._finish)

    def start(self) -> None:
        QTimer.singleShot(WARMUP_MS, self._begin)

    def _begin(self) -> None:
        self._stats.reset()
        self._step_timer.start()
        self._end_timer.start()

    def _step(self) -> None:
        self._bus.emit(next(self._steps))

    def _finish(self) -> None:
        self._step_timer.stop()
        self._on_done(self._stats.summary())
