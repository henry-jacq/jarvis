"""One Euro filter (Casiez, Roussel and Vogel, CHI 2012) for noisy landmark positions.

Low jitter when the hand is still, low lag when it moves: the cutoff frequency rises
with speed. Timestamps are passed in, so behaviour is deterministic in tests.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def _alpha(cutoff: float, dt: float) -> float:
    tau = 1.0 / (2.0 * math.pi * cutoff)
    return 1.0 / (1.0 + tau / dt)


class OneEuroFilter:
    """Filters one scalar signal."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 8.0, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.reset()

    def reset(self) -> None:
        self._x: float | None = None
        self._dx = 0.0
        self._t: float | None = None

    def __call__(self, x: float, t: float) -> float:
        if self._x is None or self._t is None:
            self._x, self._t = x, t
            return x
        if t <= self._t:  # repeated or out-of-order timestamp: keep the last estimate
            return self._x
        dt = t - self._t
        dx = (x - self._x) / dt
        self._dx += _alpha(self.d_cutoff, dt) * (dx - self._dx)
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        self._x += _alpha(cutoff, dt) * (x - self._x)
        self._t = t
        return self._x


class PointsFilter:
    """Filters a fixed-length sequence of points (each a tuple of floats), coordinate by coordinate."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 8.0, d_cutoff: float = 1.0) -> None:
        self._params = (min_cutoff, beta, d_cutoff)
        self._filters: list[list[OneEuroFilter]] = []

    def reset(self) -> None:
        self._filters = []

    def __call__(self, points: Sequence[Sequence[float]], t: float) -> tuple[tuple[float, ...], ...]:
        if len(self._filters) != len(points) or any(len(f) != len(p) for f, p in zip(self._filters, points)):
            self._filters = [[OneEuroFilter(*self._params) for _ in p] for p in points]
        return tuple(
            tuple(f(value, t) for f, value in zip(filters, point))
            for filters, point in zip(self._filters, points)
        )
