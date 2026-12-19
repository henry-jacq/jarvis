"""Landmark features, the One Euro filter and the gesture config."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from jarvis.desktop.config.gestures import GestureConfig, GestureConfigError, load_gesture_config
from jarvis.desktop.gesture.features import hand_features
from jarvis.desktop.gesture.filters import OneEuroFilter, PointsFilter
from tests.desktop.gesture.synth import HEIGHT, WIDTH, place, pose

ASPECT = WIDTH / HEIGHT


def feats(name: str, **placement):
    return hand_features(place(pose(name), **placement), ASPECT)


def test_poses_score_as_expected() -> None:
    open_, fist, pinch, point, relaxed = (feats(n) for n in ("open", "fist", "pinch", "point", "relaxed"))
    assert open_.extension == pytest.approx((1, 1, 1, 1, 1), abs=0.05)
    assert max(fist.extension[1:]) < 0.1
    assert open_.open_score > 0.9 and fist.fist_score > 0.9
    assert pinch.pinch < 0.1 and open_.pinch > 1.0
    assert point.pointing > 0.9 and open_.pointing < 0.1 and fist.pointing < 0.1
    # A relaxed hand is none of them.
    cfg = GestureConfig().pose
    assert relaxed.open_score < cfg.open_enter and relaxed.fist_score < cfg.fist_enter
    assert relaxed.pinch > cfg.pinch_enter and relaxed.pointing < cfg.point_enter


@pytest.mark.parametrize("size", [0.08, 0.18, 0.35])
@pytest.mark.parametrize("angle", [-25.0, 0.0, 25.0])
def test_features_do_not_depend_on_size_position_or_tilt(size: float, angle: float) -> None:
    ref = feats("pinch")
    other = feats("pinch", size=size, angle=angle, centre=(0.3, 0.65))
    assert other.extension == pytest.approx(ref.extension, abs=0.03)
    assert other.pinch == pytest.approx(ref.pinch, abs=0.02)
    assert other.size == pytest.approx(ref.size * size / 0.18, rel=0.02)


def test_palm_facing_flips_with_the_back_of_the_hand_and_the_sign() -> None:
    front = feats("open")
    back = feats("open", palm="back")
    assert front.palm_facing > 0.5 and back.palm_facing < -0.5
    assert feats("open", handedness="Left").palm_facing > 0.5  # a left palm is the mirror image
    flipped = hand_features(place(pose("open")), ASPECT, palm_sign=-1)
    assert flipped.palm_facing == pytest.approx(-front.palm_facing)


def test_one_euro_filter_smooths_still_signals_and_follows_motion() -> None:
    rng = random.Random(1)
    f = OneEuroFilter(min_cutoff=1.5, beta=8.0)
    raw = [0.5 + rng.gauss(0, 0.01) for _ in range(120)]
    out = [f(x, i / 30) for i, x in enumerate(raw)]
    spread = lambda xs: max(xs) - min(xs)  # noqa: E731
    assert spread(out[30:]) < spread(raw[30:]) / 2

    f.reset()
    step = [f(0.0 if i < 10 else 1.0, i / 30) for i in range(40)]
    assert step[-1] == pytest.approx(1.0, abs=0.02)  # caught up within a second
    assert f(5.0, 39 / 30) == step[-1]  # a repeated timestamp keeps the estimate


def test_points_filter_keeps_shape() -> None:
    pf = PointsFilter()
    pts = [(0.1, 0.2, 0.0), (0.3, 0.4, 0.0)]
    assert pf(pts, 0.0) == tuple(tuple(p) for p in pts)
    assert len(pf([(0.0, 0.0)], 0.1)) == 1  # a new shape restarts the filters


def test_default_config_file_matches_the_model_defaults() -> None:
    assert load_gesture_config() == GestureConfig()
    cfg = GestureConfig()
    assert cfg.enabled is False
    assert cfg.arming.armed_timeout == 8.0
    assert (cfg.camera.index, cfg.camera.target_fps, cfg.camera.max_hands) == (0, 60, 2)
    assert (cfg.wake.hold, cfg.fist.dismiss_hold, cfg.swipe.distance, cfg.swipe.window) == (0.3, 0.5, 0.25, 0.4)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[pose]\nopen_enter = 0.5\nopen_exit = 0.6\n", "open_exit must be below open_enter"),
        ("[pose]\npinch_enter = 0.5\npinch_exit = 0.4\n", "pinch_exit must be above pinch_enter"),
        ("[swipe]\ndistance = -1\n", "swipe.distance"),
        ("[camera]\nmax_hands = 3\n", "camera.max_hands"),
        ("[wake]\npalm_sign = 2\n", "palm_sign must be 1 or -1"),
        ("[mystery]\nx = 1\n", "mystery"),
        ("enabled = [", "not valid TOML"),
    ],
)
def test_bad_config_is_rejected_with_a_reason(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "gestures.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(GestureConfigError, match=message.replace("[", r"\[")):
        load_gesture_config(path)


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(GestureConfigError, match="not found"):
        load_gesture_config(tmp_path / "nope.toml")


def test_partial_config_keeps_other_defaults(tmp_path: Path) -> None:
    path = tmp_path / "gestures.toml"
    path.write_text("enabled = true\n[arming]\narmed_timeout = 5\n", encoding="utf-8")
    cfg = load_gesture_config(path)
    assert cfg.enabled and cfg.arming.armed_timeout == 5 and cfg.wake.hold == 0.3
