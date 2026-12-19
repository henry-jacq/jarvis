"""Data passed between the gesture layers. Plain, picklable and free of Qt and MediaPipe.

capture process  --HandFrame-->  classifier  --GestureHit-->  source  --InputEvent-->  bus
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

#: MediaPipe's 21 hand landmarks, by index.
WRIST = 0
THUMB_CMC, THUMB_MCP, THUMB_IP, THUMB_TIP = 1, 2, 3, 4
INDEX_MCP, INDEX_PIP, INDEX_DIP, INDEX_TIP = 5, 6, 7, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_DIP, MIDDLE_TIP = 9, 10, 11, 12
RING_MCP, RING_PIP, RING_DIP, RING_TIP = 13, 14, 15, 16
PINKY_MCP, PINKY_PIP, PINKY_DIP, PINKY_TIP = 17, 18, 19, 20
LANDMARK_COUNT = 21

#: One landmark: x and y normalised to the frame (0..1, origin top-left, as seen by the camera), z relative depth.
Point = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Hand:
    landmarks: tuple[Point, ...]  # exactly LANDMARK_COUNT points
    handedness: str  # "Left" or "Right", as MediaPipe reports it
    score: float = 1.0


@dataclass(frozen=True, slots=True)
class HandFrame:
    """What the capture process sends for each processed frame (an empty `hands` means no hand seen)."""

    t_frame: float  # time.perf_counter() when the frame was captured, in seconds
    hands: tuple[Hand, ...] = ()
    t_landmarks: float = 0.0  # when MediaPipe returned the landmarks
    width: int = 0  # frame size in pixels, for scaling MOVE deltas
    height: int = 0


class Gesture(StrEnum):
    WAKE = "wake"  # open palm held
    SELECT = "select"  # pinch and release
    SWIPE_LEFT = "swipe_left"
    SWIPE_RIGHT = "swipe_right"
    MOVE = "move"  # grab and drag; dx, dy carry the motion
    DISMISS = "dismiss"  # fist held still
    ZOOM = "zoom"  # two-hand spread; value carries zoom steps
    POINT_DOWN = "point_down"  # index only, moving down
    POINT_UP = "point_up"


@dataclass(frozen=True, slots=True)
class GestureHit:
    """A recognised gesture, ready to become an InputEvent."""

    gesture: Gesture
    t_frame: float  # capture time of the frame that completed the gesture (for latency)
    dx: float = 0.0  # MOVE: motion as a fraction of the frame width and height
    dy: float = 0.0
    value: float = 0.0  # ZOOM: signed zoom steps
    detail: dict[str, float] = field(default_factory=dict)  # debug values for the overlay
