"""Synthetic hands for gesture tests: parametric poses placed in a camera frame, as MediaPipe would report them.

A hand is built in local "hand units" (wrist at the origin, middle knuckle at (0, 1), y up,
fingers curling toward the camera), then scaled, rotated and moved into the frame. Poses
can be blended, so sequences can move smoothly between them.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable, Sequence

from jarvis.desktop.gesture.types import Hand, HandFrame

Local = list[tuple[float, float, float]]

WIDTH, HEIGHT = 640, 480
FPS = 30.0

# Knuckle positions, straight-finger directions (degrees from vertical) and bone lengths.
_KNUCKLES = {"index": (0.30, 0.95), "middle": (0.0, 1.0), "ring": (-0.27, 0.95), "pinky": (-0.50, 0.85)}
_SPREAD = {"index": 8.0, "middle": 0.0, "ring": -8.0, "pinky": -16.0}
_BONES = {"index": (0.45, 0.27, 0.22), "middle": (0.50, 0.30, 0.24), "ring": (0.47, 0.28, 0.22), "pinky": (0.37, 0.21, 0.19)}
_ORDER = ("index", "middle", "ring", "pinky")

_THUMB_CMC = (0.25, 0.20, 0.0)
_THUMB_OUT = [(0.51, 0.35, 0.0), (0.73, 0.475, 0.0), (0.90, 0.575, 0.0)]
_THUMB_TUCKED = [(0.35, 0.45, -0.05), (0.25, 0.65, -0.1), (0.08, 0.72, -0.1)]

POSES: dict[str, dict] = {
    "open": {"curls": (0.0, 0.0, 0.0, 0.0), "thumb": "out"},
    "fist": {"curls": (1.0, 1.0, 1.0, 1.0), "thumb": "tucked"},
    "pinch": {"curls": (0.5, 0.0, 0.0, 0.0), "thumb": "pinch"},
    "point": {"curls": (0.0, 0.95, 0.95, 0.95), "thumb": "tucked"},
    "relaxed": {"curls": (0.45, 0.45, 0.45, 0.45), "thumb": "half"},
}


def _finger(name: str, curl: float) -> Local:
    kx, ky = _KNUCKLES[name]
    a = math.radians(_SPREAD[name])
    u = (math.sin(a), math.cos(a))
    bends = (80.0 * curl, 100.0 * curl, 70.0 * curl)
    pts = [(kx, ky, 0.0)]
    total = 0.0
    x, y, z = kx, ky, 0.0
    for length, bend in zip(_BONES[name], bends):
        total += math.radians(bend)
        x += length * u[0] * math.cos(total)
        y += length * u[1] * math.cos(total)
        z -= length * math.sin(total)  # toward the camera
        pts.append((x, y, z))
    return pts


def _thumb(mode: str, index_tip: tuple[float, float, float]) -> Local:
    if mode == "out":
        rest = _THUMB_OUT
    elif mode == "tucked":
        rest = _THUMB_TUCKED
    elif mode == "half":
        rest = [tuple((a + b) / 2 for a, b in zip(p, q)) for p, q in zip(_THUMB_OUT, _THUMB_TUCKED)]
    elif mode == "pinch":
        tip = (index_tip[0] + 0.03, index_tip[1] - 0.02, index_tip[2])
        cx, cy, _ = _THUMB_CMC
        rest = [
            (cx + (tip[0] - cx) * f + 0.18 * math.sin(math.pi * f), cy + (tip[1] - cy) * f, tip[2] * f)
            for f in (1 / 3, 2 / 3, 1.0)
        ]
    else:
        raise ValueError(mode)
    return [_THUMB_CMC, *rest]  # type: ignore[list-item]


def pose(name: str | None = None, curls: Sequence[float] | None = None, thumb: str | None = None) -> Local:
    """21 local landmarks for a named pose, optionally overriding finger curls (index..pinky) and thumb."""
    spec = dict(POSES[name]) if name else {"curls": (0.0,) * 4, "thumb": "out"}
    if curls is not None:
        spec["curls"] = tuple(curls)
    if thumb is not None:
        spec["thumb"] = thumb
    fingers = {n: _finger(n, c) for n, c in zip(_ORDER, spec["curls"])}
    out: Local = [(0.0, 0.0, 0.0)]
    out += _thumb(spec["thumb"], fingers["index"][-1])
    for n in _ORDER:
        out += fingers[n]
    return out


def blend(a: Local, b: Local, w: float) -> Local:
    return [tuple(p + (q - p) * w for p, q in zip(pa, pb)) for pa, pb in zip(a, b)]  # type: ignore[misc]


def place(
    local: Local,
    centre: tuple[float, float] = (0.5, 0.5),
    size: float = 0.18,
    angle: float = 0.0,
    handedness: str = "Right",
    palm: str = "front",
    jitter: float = 0.0,
    rng: random.Random | None = None,
    score: float = 0.95,
) -> Hand:
    """Put a local hand in the frame.

    `centre` is where the wrist-to-middle-knuckle midpoint lands (frame fractions), `size` the
    hand size as a fraction of the frame height, `angle` a rotation in degrees. A Left hand, or
    a hand showing its back, is the mirror image of a Right one showing its palm.
    """
    mirror = (handedness.lower().startswith("l")) != (palm == "back")
    rad = math.radians(angle)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    aspect = WIDTH / HEIGHT
    rng = rng or random.Random(0)
    pts = []
    for x, y, z in local:
        x = -x if mirror else x
        y -= 0.5  # rotate and scale about the hand's middle
        rx, ry = x * cos_a - y * sin_a, x * sin_a + y * cos_a
        sx = centre[0] + rx * size / aspect
        sy = centre[1] - ry * size  # image y grows downward
        if jitter:
            sx += rng.gauss(0.0, jitter)
            sy += rng.gauss(0.0, jitter)
        pts.append((sx, sy, z * size))
    return Hand(tuple(pts), handedness, score)


def frames(make: Callable[[float], Iterable[Hand]], duration: float, t0: float = 0.0, fps: float = FPS) -> list[HandFrame]:
    """HandFrames for `duration` seconds; `make(s)` gets seconds since the start and returns the hands."""
    count = int(round(duration * fps))
    return [
        HandFrame(t_frame=t0 + i / fps, hands=tuple(make(i / fps)), t_landmarks=t0 + i / fps + 0.012, width=WIDTH, height=HEIGHT)
        for i in range(count)
    ]


class Script:
    """Builds one continuous timeline from segments, so tests read like a story."""

    def __init__(self, fps: float = FPS) -> None:
        self.fps = fps
        self.items: list[HandFrame] = []
        self.t = 0.0

    def add(self, make: Callable[[float], Iterable[Hand]], duration: float) -> Script:
        new = frames(make, duration, self.t, self.fps)
        self.items += new
        self.t += len(new) / self.fps
        return self

    def hold(self, local: Local, duration: float, **placement) -> Script:
        return self.add(lambda s: [place(local, **placement)], duration)

    def empty(self, duration: float) -> Script:
        return self.add(lambda s: [], duration)

    def morph(self, a: Local, b: Local, duration: float, **placement) -> Script:
        return self.add(lambda s: [place(blend(a, b, min(1.0, s / duration)), **placement)], duration)

    def move(self, local: Local, start: tuple[float, float], end: tuple[float, float], duration: float, **placement) -> Script:
        def make(s: float) -> list[Hand]:
            w = min(1.0, s / duration)
            c = (start[0] + (end[0] - start[0]) * w, start[1] + (end[1] - start[1]) * w)
            return [place(local, centre=c, **placement)]

        return self.add(make, duration)
