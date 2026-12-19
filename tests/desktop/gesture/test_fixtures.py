"""Replay recorded landmark fixtures through the real classifier.

Each gesture fixture must produce its gesture (exactly once, or only that gesture for
continuous ones), and each noise fixture must produce nothing, even while armed.
Fixtures are recorded by the owner with `jarvis desktop --gesture-record NAME`.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from jarvis.desktop.config.gestures import load_gesture_config
from jarvis.desktop.gesture.classifier import GestureClassifier
from jarvis.desktop.gesture.recording import FIXTURE_NAMES, FIXTURES_DIR, load_fixture, save_fixture
from jarvis.desktop.gesture.types import Gesture, GestureHit, HandFrame
from tests.desktop.gesture.synth import Script, pose

OPEN_HAND, FIST_HAND, RELAXED = pose("open"), pose("fist"), pose("relaxed")

ONCE, ONLY = "exactly once", "only this gesture, at least once"

#: fixture name -> (expected gesture or None for noise, how it must appear, replay armed?)
EXPECTATIONS: dict[str, tuple[Gesture | None, str, bool]] = {
    "open_wake": (Gesture.WAKE, ONCE, False),
    "pinch_select": (Gesture.SELECT, ONCE, True),
    "swipe_left": (Gesture.SWIPE_LEFT, ONCE, True),
    "swipe_right": (Gesture.SWIPE_RIGHT, ONCE, True),
    "grab_drag": (Gesture.MOVE, ONLY, True),
    "fist_dismiss": (Gesture.DISMISS, ONCE, True),
    "two_hand_zoom": (Gesture.ZOOM, ONLY, True),
    "point_down": (Gesture.POINT_DOWN, ONCE, True),
    "point_up": (Gesture.POINT_UP, ONCE, True),
    # Noise is replayed armed: the strictest case, where every gesture could fire.
    "noise_typing": (None, "", True),
    "noise_resting": (None, "", True),
    "noise_face_touch": (None, "", True),
    "noise_reach_mouse": (None, "", True),
}


def replay(frames: list[HandFrame], armed: bool) -> list[GestureHit]:
    """Run `frames` through a fresh classifier, after a scripted WAKE when `armed`."""
    clf = GestureClassifier(load_gesture_config())
    prelude = Script().hold(OPEN_HAND, 0.8).empty(0.4).items if armed else []
    for frame in prelude:
        clf.update(frame)
    if armed:
        assert clf.armed, "the scripted WAKE did not arm the classifier"
    start = prelude[-1].t_frame + 1 / 30 if prelude else frames[0].t_frame
    shift = start - frames[0].t_frame
    hits: list[GestureHit] = []
    for frame in frames:
        moved = dataclasses.replace(
            frame, t_frame=frame.t_frame + shift, t_landmarks=frame.t_landmarks + shift if frame.t_landmarks else 0.0
        )
        hits += clf.update(moved)
    return hits


def check(name: str, hits: list[GestureHit]) -> None:
    expected, how, _armed = EXPECTATIONS[name]
    kinds = [hit.gesture for hit in hits]
    if expected is None:
        assert kinds == [], f"{name}: noise fired {kinds}"
    elif how == ONCE:
        assert kinds == [expected], f"{name}: expected one {expected}, got {kinds}"
    else:
        assert kinds and set(kinds) == {expected}, f"{name}: expected only {expected}, got {kinds}"


def test_the_table_covers_every_planned_fixture() -> None:
    assert set(EXPECTATIONS) == set(FIXTURE_NAMES)


RECORDED = sorted(FIXTURES_DIR.glob("*.json"))


@pytest.mark.skipif(not RECORDED, reason="no recorded fixtures yet: run `jarvis desktop --gesture-record NAME`")
@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.stem)
def test_recorded_fixture(path: Path) -> None:
    if path.stem not in EXPECTATIONS:
        pytest.skip(f"{path.stem} has no expectation in EXPECTATIONS")
    _meta, frames = load_fixture(path)
    assert frames, f"{path.name} has no frames"
    check(path.stem, replay(frames, armed=EXPECTATIONS[path.stem][2]))


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("open_wake", Script().empty(0.3).hold(OPEN_HAND, 1.5).empty(0.5)),
        ("fist_dismiss", Script().hold(FIST_HAND, 1.5).empty(0.3)),
        ("noise_resting", Script().hold(RELAXED, 4.0)),
    ],
)
def test_synthetic_fixtures_round_trip_and_replay(tmp_path: Path, name: str, script: Script) -> None:
    """The replay path itself, using fixtures generated from synthetic hands and saved to disk."""
    path = save_fixture(tmp_path / f"{name}.json", name, script.items)
    meta, frames = load_fixture(path)
    assert meta["name"] == name and len(frames) == len(script.items)
    assert frames[0].t_frame == 0.0  # times are rebased to the first frame
    check(name, replay(frames, armed=EXPECTATIONS[name][2]))
