"""Gesture latency and false-trigger statistics for `jarvis desktop --gesture-bench`.

Pure bookkeeping: the bench session feeds it timestamps (time.perf_counter seconds)
and it reports milliseconds and a verdict against the PHASE2.md exit criteria:

- p95 camera frame -> gesture event under 50 ms (70 ms accepted on a weak webcam);
- in the 10-minute idle test, under 5% of 10-second windows contain any gesture event.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.desktop.gesture.types import HandFrame

P95_TARGET_MS = 50.0
P95_ACCEPTED_MS = 70.0
IDLE_WINDOW_S = 10.0
IDLE_TARGET = 0.05


def percentiles(samples_s: list[float]) -> dict[str, float]:
    """count, p50, p95 and p99 of `samples_s` (seconds), in milliseconds (nearest rank)."""
    if not samples_s:
        return {"count": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0}
    ordered = sorted(samples_s)

    def rank(q: float) -> float:
        index = max(0, math.ceil(q * len(ordered)) - 1)
        return round(ordered[index] * 1000.0, 2)

    return {"count": len(ordered), "p50": rank(0.50), "p95": rank(0.95), "p99": rank(0.99)}


class BenchStats:
    def __init__(self, requested_fps: int = 0) -> None:
        self.requested_fps = requested_fps
        self.frame_to_landmarks: list[float] = []
        self.landmarks_to_event: list[float] = []
        self.frame_to_event: list[float] = []
        self.frame_to_hud: list[float] = []
        self.frame_times: list[float] = []
        self.events: list[tuple[float, str]] = []  # (t_event, gesture)
        self.width = 0
        self.height = 0
        self.camera_fps = 0.0

    def on_camera(self, width: int, height: int, camera_fps: float) -> None:
        self.width, self.height, self.camera_fps = width, height, camera_fps

    def on_frame(self, frame: HandFrame) -> None:
        self.frame_times.append(frame.t_frame)
        if frame.t_landmarks:
            self.frame_to_landmarks.append(frame.t_landmarks - frame.t_frame)
        if frame.width and not self.width:
            self.width, self.height = frame.width, frame.height

    def on_event(self, gesture: str, t_frame: float, t_landmarks: float, t_event: float) -> None:
        self.events.append((t_event, gesture))
        self.frame_to_event.append(t_event - t_frame)
        if t_landmarks:
            self.landmarks_to_event.append(t_event - t_landmarks)

    def on_hud(self, t_frame: float, t_hud: float) -> None:
        """The HUD bridge has applied the event (state updated on the GUI thread)."""
        self.frame_to_hud.append(t_hud - t_frame)

    def achieved_fps(self) -> float:
        if len(self.frame_times) < 2:
            return 0.0
        span = self.frame_times[-1] - self.frame_times[0]
        return round((len(self.frame_times) - 1) / span, 1) if span > 0 else 0.0

    def idle_windows(self, t_start: float, duration: float) -> dict[str, Any]:
        windows = max(1, int(duration // IDLE_WINDOW_S))
        hit = set()
        for t_event, _gesture in self.events:
            index = int((t_event - t_start) // IDLE_WINDOW_S)
            if 0 <= index < windows:
                hit.add(index)
        return {"windows": windows, "windows_with_events": len(hit), "share": round(len(hit) / windows, 4)}

    def summary(self, t_start: float, duration: float, idle: bool) -> dict[str, Any]:
        result: dict[str, Any] = {
            "mode": "idle" if idle else "latency",
            "duration_s": round(duration, 1),
            "camera": {
                "resolution": f"{self.width}x{self.height}" if self.width else "unknown",
                "fps_requested": self.requested_fps,
                "fps_reported": round(self.camera_fps, 1),
                "fps_achieved": self.achieved_fps(),
                "frames": len(self.frame_times),
            },
            "latency_ms": {
                "frame_to_landmarks": percentiles(self.frame_to_landmarks),
                "landmarks_to_event": percentiles(self.landmarks_to_event),
                "frame_to_event": percentiles(self.frame_to_event),
                "frame_to_hud": percentiles(self.frame_to_hud),
            },
            "events": dict(Counter(gesture for _t, gesture in self.events)),
        }
        if idle:
            result["idle"] = self.idle_windows(t_start, duration)
        result["verdict"] = verdict(result)
        return result


def verdict(summary: dict[str, Any]) -> dict[str, str]:
    """PASS, PASS (weak camera), FAIL or NO DATA for each criterion that applies."""
    out: dict[str, str] = {}
    if summary.get("mode") == "idle":
        share = summary["idle"]["share"]
        out["idle_false_triggers"] = "PASS" if share < IDLE_TARGET else "FAIL"
    else:
        latency = summary["latency_ms"]["frame_to_event"]
        if not latency["count"]:
            out["p95_frame_to_event"] = "NO DATA (make some gestures during the run)"
        elif latency["p95"] < P95_TARGET_MS:
            out["p95_frame_to_event"] = "PASS"
        elif latency["p95"] < P95_ACCEPTED_MS:
            out["p95_frame_to_event"] = "PASS (weak camera allowance, under 70 ms)"
        else:
            out["p95_frame_to_event"] = "FAIL"
    return out


def passed(summary: dict[str, Any]) -> bool:
    return all(value.startswith("PASS") for value in summary["verdict"].values())


def write_report(summary: dict[str, Any], logs_dir: Path) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / f"gesture-bench-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return path
