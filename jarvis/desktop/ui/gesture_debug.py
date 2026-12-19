"""State for the gesture debug overlay (`--gesture-debug`) and the record or bench banner.

The overlay draws landmark coordinates only; camera frames never reach the GUI.
Frames arrive up to 60 times a second, but QML is told about them at most about
30 times a second (a GUI-thread QTimer), so debugging never costs the HUD its frame rate.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal

from jarvis.desktop.gesture.types import GestureHit, HandFrame

REFRESH_MS = 33  # about 30 Hz

#: Pairs of landmark indices joined by a bone (MediaPipe's hand topology).
BONES: tuple[tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4),  # thumb
    (0, 5), (5, 6), (6, 7), (7, 8),  # index
    (5, 9), (9, 10), (10, 11), (11, 12),  # middle
    (9, 13), (13, 14), (14, 15), (15, 16),  # ring
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),  # pinky and palm
)


class GestureDebug(QObject):
    changed = Signal()
    bannerChanged = Signal()

    def __init__(self, mirror: bool = True, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mirror = mirror
        self._active = False
        self._points: list[dict[str, float]] = []
        self._segments: list[list[float]] = []
        self._pose = "none"
        self._armed = False
        self._armed_left = 0.0
        self._last_gesture = ""
        self._p50 = 0.0
        self._p95 = 0.0
        self._banner = ""
        self._countdown = -1
        self._pending: tuple[HandFrame, dict[str, Any]] | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._flush)

    # --- fed by the gesture source (GUI thread) ------------------------------

    def set_active(self, active: bool) -> None:
        if active == self._active:
            return
        self._active = active
        if active:
            self._timer.start()
        else:
            self._timer.stop()
        self.changed.emit()

    def observe(self, frame: HandFrame, hits: list[GestureHit], detail: dict[str, Any]) -> None:
        """Remember the newest frame; QML is updated on the next refresh tick."""
        self._pending = (frame, detail)
        if hits:
            self._last_gesture = str(hits[-1].gesture)

    def set_latency(self, p50_ms: float, p95_ms: float) -> None:
        self._p50, self._p95 = p50_ms, p95_ms

    def set_banner(self, text: str, countdown: int = -1) -> None:
        """A big label (e.g. RECORDING open_wake) with an optional seconds counter (-1 hides it)."""
        if (text, countdown) != (self._banner, self._countdown):
            self._banner, self._countdown = text, countdown
            self.bannerChanged.emit()

    def _flush(self) -> None:
        if self._pending is None:
            return
        frame, detail = self._pending
        self._pending = None
        points: list[dict[str, float]] = []
        segments: list[list[float]] = []
        for index, hand in enumerate(frame.hands[:2]):
            xy = [((1.0 - x) if self._mirror else x, y) for x, y, _z in hand.landmarks]
            points += [{"x": x, "y": y, "hand": float(index)} for x, y in xy]
            segments += [[xy[a][0], xy[a][1], xy[b][0], xy[b][1]] for a, b in BONES if b < len(xy)]
        self._points, self._segments = points, segments
        self._pose = str(detail.get("pose", "none"))
        self._armed = bool(detail.get("armed", False))
        self._armed_left = float(detail.get("armed_left", 0.0))
        self.changed.emit()

    # --- QML -------------------------------------------------------------------

    active = Property(bool, lambda self: self._active, notify=changed)
    points = Property("QVariantList", lambda self: self._points, notify=changed)
    segments = Property("QVariantList", lambda self: self._segments, notify=changed)
    pose = Property(str, lambda self: self._pose, notify=changed)
    armed = Property(bool, lambda self: self._armed, notify=changed)
    armedLeft = Property(float, lambda self: self._armed_left, notify=changed)
    lastGesture = Property(str, lambda self: self._last_gesture, notify=changed)
    p50 = Property(float, lambda self: self._p50, notify=changed)
    p95 = Property(float, lambda self: self._p95, notify=changed)
    banner = Property(str, lambda self: self._banner, notify=bannerChanged)
    countdown = Property(int, lambda self: self._countdown, notify=bannerChanged)
