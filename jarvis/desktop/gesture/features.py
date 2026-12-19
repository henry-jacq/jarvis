"""Pure features of one hand, computed from MediaPipe's 21 landmarks.

Every distance is divided by the hand size (wrist to middle-finger knuckle), so the
scores don't change with how far the hand is from the camera. Landmark x is a fraction
of the frame width and y of its height; pass ``aspect`` (width / height) to measure in
square units.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from jarvis.desktop.gesture.types import (
    INDEX_MCP,
    INDEX_PIP,
    INDEX_TIP,
    MIDDLE_MCP,
    PINKY_MCP,
    THUMB_TIP,
    WRIST,
    Hand,
)

#: (mcp, pip, dip, tip) for index, middle, ring and pinky.
FINGERS: tuple[tuple[int, int, int, int], ...] = ((5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20))
THUMB: tuple[int, int, int, int] = (1, 2, 3, 4)
FINGER_NAMES = ("thumb", "index", "middle", "ring", "pinky")

#: Finger ratio (wrist-to-tip over wrist-to-pip) that maps to extension 0 (curled) and 1 (straight).
#: A curled finger's tip comes back nearer the wrist than its middle joint; PoseConfig carries tuned copies.
CURLED_RATIO = 0.75
EXTENDED_RATIO = 1.25

Point2 = tuple[float, float]


@dataclass(frozen=True, slots=True)
class HandFeatures:
    size: float  # wrist to middle knuckle, in square frame units
    extension: tuple[float, float, float, float, float]  # thumb, index, middle, ring, pinky; 0 curled .. 1 straight
    open_score: float  # all five fingers extended
    fist_score: float  # all four fingers curled
    pinch: float  # thumb tip to index tip, in hand sizes
    pointing: float  # index extended, the other three curled
    palm_facing: float  # -1..1; positive when the palm faces the camera (sign set by handedness)
    centre: Point2  # mean of wrist and the four knuckles, in frame fractions
    wrist: Point2
    index_tip: Point2


def _xy(point: Sequence[float], aspect: float) -> Point2:
    return (point[0] * aspect, point[1])


def _dist(a: Point2, b: Point2) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def hand_size(hand: Hand, aspect: float = 1.0) -> float:
    lm = hand.landmarks
    return max(_dist(_xy(lm[WRIST], aspect), _xy(lm[MIDDLE_MCP], aspect)), 1e-6)


def finger_ratio(hand: Hand, joints: tuple[int, int, int, int], aspect: float = 1.0) -> float:
    """Wrist-to-tip over wrist-to-pip distance: about 1.4 for a straight finger, under 0.8 curled.

    Uses 2D positions only: MediaPipe's z is too noisy, and a finger bending toward the camera
    still pulls its tip back toward the wrist in the image.
    """
    lm = hand.landmarks
    wrist = _xy(lm[WRIST], aspect)
    return _dist(wrist, _xy(lm[joints[3]], aspect)) / max(_dist(wrist, _xy(lm[joints[1]], aspect)), 1e-6)


def thumb_extension(hand: Hand, aspect: float = 1.0) -> float:
    """How far the thumb tip is from the index knuckle, scaled 0..1 (tucked .. out)."""
    lm = hand.landmarks
    reach = _dist(_xy(lm[THUMB_TIP], aspect), _xy(lm[INDEX_MCP], aspect)) / hand_size(hand, aspect)
    return _clamp01((reach - 0.3) / 0.4)


def finger_extensions(
    hand: Hand,
    aspect: float = 1.0,
    curled: float = CURLED_RATIO,
    extended: float = EXTENDED_RATIO,
) -> tuple[float, float, float, float, float]:
    """Extension 0..1 of thumb, index, middle, ring and pinky."""
    span = extended - curled
    fingers = [_clamp01((finger_ratio(hand, f, aspect) - curled) / span) for f in FINGERS]
    return (thumb_extension(hand, aspect), *fingers)  # type: ignore[return-value]


def palm_facing(hand: Hand, aspect: float = 1.0, sign: int = 1) -> float:
    """Signed palm orientation, -1..1: the 2D cross product of wrist->index and wrist->pinky knuckles.

    Which sign means "palm toward the camera" depends on the handedness label (Left and Right
    are mirror images) and on whether MediaPipe saw a mirrored image; `sign` flips the result
    if calibration shows it reversed.
    """
    lm = hand.landmarks
    w = _xy(lm[WRIST], aspect)
    i = _xy(lm[INDEX_MCP], aspect)
    p = _xy(lm[PINKY_MCP], aspect)
    a = (i[0] - w[0], i[1] - w[1])
    b = (p[0] - w[0], p[1] - w[1])
    cross = (a[0] * b[1] - a[1] * b[0]) / max(math.hypot(*a) * math.hypot(*b), 1e-9)
    handed = -1.0 if hand.handedness.lower().startswith("r") else 1.0
    return max(-1.0, min(1.0, cross * handed * sign))


def hand_features(
    hand: Hand,
    aspect: float = 1.0,
    curled: float = CURLED_RATIO,
    extended: float = EXTENDED_RATIO,
    palm_sign: int = 1,
) -> HandFeatures:
    lm = hand.landmarks
    size = hand_size(hand, aspect)
    ext = finger_extensions(hand, aspect, curled, extended)
    fingers = ext[1:]
    knuckles = [lm[WRIST], *(lm[f[0]] for f in FINGERS)]
    centre = (sum(p[0] for p in knuckles) / len(knuckles), sum(p[1] for p in knuckles) / len(knuckles))
    pinch = _dist(_xy(lm[THUMB_TIP], aspect), _xy(lm[INDEX_TIP], aspect)) / size
    others_curled = 1.0 - max(fingers[1:])
    # A pointing index rises well above its own knuckle; a curled one doesn't.
    index_up = _clamp01(_dist(_xy(lm[INDEX_TIP], aspect), _xy(lm[INDEX_PIP], aspect)) / size / 0.3)
    return HandFeatures(
        size=size,
        extension=ext,
        open_score=min(ext[0] * 0.5 + 0.5, min(fingers)),
        fist_score=1.0 - max(fingers),
        pinch=pinch,
        pointing=min(fingers[0], others_curled) * index_up,
        palm_facing=palm_facing(hand, aspect, palm_sign),
        centre=centre,
        wrist=(lm[WRIST][0], lm[WRIST][1]),
        index_tip=(lm[INDEX_TIP][0], lm[INDEX_TIP][1]),
    )
