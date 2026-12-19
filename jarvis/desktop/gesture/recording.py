"""Recorded landmark fixtures: what `jarvis desktop --gesture-record NAME` writes and the tests replay.

A fixture holds landmarks only, never images. Times are seconds from the first
recorded frame, so fixtures are small and replay deterministically.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.desktop.gesture.types import Gesture, Hand, HandFrame

FORMAT_VERSION = 1

#: Where fixtures live: next to the replay tests, so recordings are committed with them.
FIXTURES_DIR = Path(__file__).resolve().parents[3] / "tests" / "desktop" / "gesture" / "fixtures"

#: The recordings PHASE2.md asks for, with what to do during each one.
FIXTURE_HINTS: dict[str, str] = {
    "open_wake": "Raise an open palm toward the camera and hold it still for about a second, then lower it.",
    "pinch_select": "With a relaxed hand up, pinch thumb and index together once, then release.",
    "swipe_left": "With an open hand up, sweep it to your own left in one quick motion.",
    "swipe_right": "With an open hand up, sweep it to your own right in one quick motion.",
    "grab_drag": "Close your fist, move it slowly across, then open your hand before you stop.",
    "fist_dismiss": "Make a fist and hold it still for about a second, then lower it.",
    "two_hand_zoom": "Raise both open hands close together, then spread them apart.",
    "point_down": "Point with only your index finger and move the hand down a little.",
    "point_up": "Point with only your index finger and move the hand up a little.",
    "noise_typing": "Just type normally on the keyboard with your hands in view.",
    "noise_resting": "Rest your hands on the desk or keyboard without gesturing.",
    "noise_face_touch": "Touch your face, scratch your chin, adjust your glasses: no gestures.",
    "noise_reach_mouse": "Reach for the mouse, use it, reach back to the keyboard: no gestures.",
}
FIXTURE_NAMES: tuple[str, ...] = tuple(FIXTURE_HINTS)


def frame_to_dict(frame: HandFrame, t0: float = 0.0) -> dict[str, Any]:
    return {
        "t_frame": round(frame.t_frame - t0, 6),
        "t_landmarks": round(frame.t_landmarks - t0, 6) if frame.t_landmarks else 0.0,
        "width": frame.width,
        "height": frame.height,
        "hands": [
            {
                "handedness": hand.handedness,
                "score": round(hand.score, 4),
                "landmarks": [[round(c, 5) for c in point] for point in hand.landmarks],
            }
            for hand in frame.hands
        ],
    }


def frame_from_dict(data: dict[str, Any]) -> HandFrame:
    hands = tuple(
        Hand(
            landmarks=tuple((float(p[0]), float(p[1]), float(p[2])) for p in hand["landmarks"]),
            handedness=str(hand.get("handedness", "Right")),
            score=float(hand.get("score", 1.0)),
        )
        for hand in data.get("hands", [])
    )
    return HandFrame(
        t_frame=float(data["t_frame"]),
        hands=hands,
        t_landmarks=float(data.get("t_landmarks", 0.0)),
        width=int(data.get("width", 0)),
        height=int(data.get("height", 0)),
    )


def save_fixture(
    path: Path,
    name: str,
    frames: list[HandFrame],
    gestures_seen: list[Gesture] | None = None,
    camera: dict[str, Any] | None = None,
) -> Path:
    """Write `frames` (rebased to the first frame's time) as a fixture JSON file."""
    t0 = frames[0].t_frame if frames else 0.0
    payload = {
        "format": FORMAT_VERSION,
        "name": name,
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "hint": FIXTURE_HINTS.get(name, ""),
        "camera": camera or {},
        "gestures_seen": [str(g) for g in (gestures_seen or [])],
        "frames": [frame_to_dict(frame, t0) for frame in frames],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    return path


def load_fixture(path: Path) -> tuple[dict[str, Any], list[HandFrame]]:
    """Return the fixture's metadata (everything but the frames) and its frames."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != FORMAT_VERSION:
        raise ValueError(f"{path}: unsupported fixture format {data.get('format')!r}")
    frames = [frame_from_dict(item) for item in data.get("frames", [])]
    meta = {key: value for key, value in data.items() if key != "frames"}
    return meta, frames
