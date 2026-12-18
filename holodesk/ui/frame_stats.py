"""Frame timing from the window's frameSwapped signal: live fps and a benchmark summary."""

from __future__ import annotations

import time
from collections import deque

TARGET_FPS = 60.0


class FrameStats:
    def __init__(self, keep: int = 50_000) -> None:
        self._stamps: deque[float] = deque(maxlen=keep)

    def tick(self, t: float | None = None) -> None:
        self._stamps.append(time.perf_counter() if t is None else t)

    def reset(self) -> None:
        self._stamps.clear()

    def fps(self, now: float | None = None, window: float = 1.0) -> float:
        now = time.perf_counter() if now is None else now
        stamps = list(self._stamps)
        recent = [t for t in stamps if now - window < t <= now]
        return len(recent) / window

    def summary(self) -> dict[str, float]:
        stamps = list(self._stamps)
        if len(stamps) < 2:
            return {"frames": float(len(stamps)), "seconds": 0.0, "avg_fps": 0.0, "p50_ms": 0.0,
                    "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0, "dropped_pct": 0.0}
        intervals = sorted((b - a) * 1000.0 for a, b in zip(stamps, stamps[1:], strict=False))
        seconds = stamps[-1] - stamps[0]
        budget = 1000.0 / TARGET_FPS * 1.5  # an interval this long means a missed 60 fps frame

        def pct(p: float) -> float:
            return intervals[min(len(intervals) - 1, int(round(p / 100.0 * (len(intervals) - 1))))]

        return {
            "frames": float(len(stamps)),
            "seconds": round(seconds, 3),
            "avg_fps": round((len(stamps) - 1) / seconds, 1) if seconds > 0 else 0.0,
            "p50_ms": round(pct(50), 2),
            "p95_ms": round(pct(95), 2),
            "p99_ms": round(pct(99), 2),
            "max_ms": round(intervals[-1], 2),
            "dropped_pct": round(100.0 * sum(1 for i in intervals if i > budget) / len(intervals), 2),
        }
