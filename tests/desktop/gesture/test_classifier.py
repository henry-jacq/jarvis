"""The gesture classifier on synthetic hands: each gesture fires once, noise fires nothing."""

from __future__ import annotations

import random

import pytest

from jarvis.desktop.config.gestures import ArmingConfig, GestureConfig, WakeConfig
from jarvis.desktop.gesture.classifier import FIST, NONE, OPEN, PINCH, GestureClassifier, PoseTracker
from jarvis.desktop.gesture.features import HandFeatures
from jarvis.desktop.gesture.types import Gesture, GestureHit, HandFrame
from tests.desktop.gesture.synth import Script, place, pose

OPEN_HAND, FIST_HAND, PINCH_HAND, POINT_HAND, RELAXED = (pose(n) for n in ("open", "fist", "pinch", "point", "relaxed"))


def run(clf: GestureClassifier, frames: list[HandFrame]) -> list[GestureHit]:
    hits: list[GestureHit] = []
    for frame in frames:
        hits += clf.update(frame)
    return hits


def kinds(hits: list[GestureHit]) -> list[Gesture]:
    return [h.gesture for h in hits]


def armed_script(**placement) -> Script:
    """Open palm held still (WAKE), then the hand drops away briefly."""
    return Script().hold(OPEN_HAND, 0.8, **placement).empty(0.3)


def arm(clf: GestureClassifier, **placement) -> Script:
    script = armed_script(**placement)
    assert kinds(run(clf, script.items)) == [Gesture.WAKE]
    assert clf.armed
    return script


def after(script: Script) -> Script:
    """A new script whose timeline continues where `script` ended."""
    nxt = Script()
    nxt.t = script.t
    return nxt


@pytest.fixture
def clf() -> GestureClassifier:
    return GestureClassifier(GestureConfig())


# ── waking and arming ───────────────────────────────────────────────────────


def test_open_palm_held_still_wakes_once(clf: GestureClassifier) -> None:
    hits = run(clf, Script().hold(OPEN_HAND, 2.0).items)
    assert kinds(hits) == [Gesture.WAKE]
    assert 0.3 <= hits[0].t_frame < 0.7  # hold time plus filter settling
    assert clf.armed


def test_wake_needs_the_full_hold_and_a_lost_hand_restarts_it(clf: GestureClassifier) -> None:
    script = Script()
    for _ in range(4):
        script.hold(OPEN_HAND, 0.2).empty(0.1)
    assert run(clf, script.items) == []
    assert not clf.armed


def test_only_wake_works_while_disarmed(clf: GestureClassifier) -> None:
    script = (
        Script()
        .hold(FIST_HAND, 1.0)  # would be DISMISS
        .hold(RELAXED, 0.3)
        .hold(PINCH_HAND, 0.3)
        .hold(RELAXED, 0.3)  # would be SELECT
        .move(OPEN_HAND, (0.75, 0.5), (0.25, 0.5), 0.25)  # would be a swipe
        .empty(0.2)
        .move(FIST_HAND, (0.5, 0.5), (0.3, 0.5), 0.4)  # would be MOVE
        .empty(0.2)
    )
    assert run(clf, script.items) == []
    assert not clf.armed


def test_the_arm_lapses_after_the_timeout(clf: GestureClassifier) -> None:
    script = arm(clf)
    later = after(script).empty(8.5).hold(RELAXED, 0.3).hold(PINCH_HAND, 0.3).hold(RELAXED, 0.3)
    assert run(clf, later.items) == []
    assert not clf.armed


def test_gestures_keep_the_arm_alive(clf: GestureClassifier) -> None:
    script = arm(clf)
    later = after(script)
    for _ in range(3):  # a select every 5 s keeps an 8 s arm alive for 15 s
        later.empty(4.4).hold(PINCH_HAND, 0.3).hold(RELAXED, 0.3)
    hits = run(clf, later.items)
    assert kinds(hits) == [Gesture.SELECT] * 3
    assert clf.armed


# ── each gesture fires once ─────────────────────────────────────────────────


def test_pinch_then_release_selects_once(clf: GestureClassifier) -> None:
    script = arm(clf)
    hits = run(clf, after(script).hold(RELAXED, 0.3).hold(PINCH_HAND, 0.4).hold(RELAXED, 0.6).items)
    assert kinds(hits) == [Gesture.SELECT]


def test_a_pinch_held_too_long_is_not_a_select(clf: GestureClassifier) -> None:
    script = arm(clf)
    hits = run(clf, after(script).hold(RELAXED, 0.3).hold(PINCH_HAND, 2.0).hold(RELAXED, 0.5).items)
    assert Gesture.SELECT not in kinds(hits)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        # Frames are unmirrored: moving toward image left is moving to *your* right.
        ((0.75, 0.5), (0.25, 0.5), Gesture.SWIPE_RIGHT),
        ((0.25, 0.5), (0.75, 0.5), Gesture.SWIPE_LEFT),
    ],
)
def test_swipes_fire_once_in_your_direction(clf: GestureClassifier, start, end, expected) -> None:
    script = arm(clf)
    hits = run(clf, after(script).hold(OPEN_HAND, 0.1, centre=start).move(OPEN_HAND, start, end, 0.25).hold(OPEN_HAND, 0.1, centre=end).empty(0.2).items)
    assert kinds(hits) == [expected]


def test_without_mirroring_swipes_follow_the_image() -> None:
    clf = GestureClassifier(GestureConfig(camera={"mirror_x": False}))
    script = arm(clf)
    hits = run(clf, after(script).hold(OPEN_HAND, 0.1, centre=(0.75, 0.5)).move(OPEN_HAND, (0.75, 0.5), (0.25, 0.5), 0.25).empty(0.2).items)
    assert kinds(hits) == [Gesture.SWIPE_LEFT]


def test_a_slow_drift_is_not_a_swipe(clf: GestureClassifier) -> None:
    script = arm(clf)
    hits = run(clf, after(script).move(RELAXED, (0.8, 0.5), (0.2, 0.5), 3.0).items)
    assert hits == []


def test_fist_held_still_dismisses_once_and_disarms(clf: GestureClassifier) -> None:
    script = arm(clf)
    hits = run(clf, after(script).hold(FIST_HAND, 2.0).items)
    assert kinds(hits) == [Gesture.DISMISS]
    assert not clf.armed


def test_grab_and_drag_moves_and_never_dismisses(clf: GestureClassifier) -> None:
    script = arm(clf)
    # Moving toward image left is moving right from your side: dx comes out positive.
    hits = run(clf, after(script).hold(FIST_HAND, 0.1).move(FIST_HAND, (0.5, 0.5), (0.3, 0.6), 0.5).hold(FIST_HAND, 0.8, centre=(0.3, 0.6)).items)
    assert set(kinds(hits)) == {Gesture.MOVE}
    dx = sum(h.dx for h in hits)
    dy = sum(h.dy for h in hits)
    assert dx == pytest.approx(0.2, abs=0.03)
    assert dy == pytest.approx(0.1, abs=0.03)


@pytest.mark.parametrize(("end_y", "expected"), [(0.6, Gesture.POINT_DOWN), (0.4, Gesture.POINT_UP)])
def test_pointing_moves_focus_once_per_step(clf: GestureClassifier, end_y, expected) -> None:
    script = arm(clf)
    hits = run(clf, after(script).hold(POINT_HAND, 0.3).move(POINT_HAND, (0.5, 0.5), (0.5, end_y), 0.3).hold(POINT_HAND, 0.5, centre=(0.5, end_y)).items)
    assert kinds(hits) == [expected]


def test_two_open_hands_zoom_in_steps(clf: GestureClassifier) -> None:
    script = arm(clf)
    later = after(script)

    def spread(gap_start: float, gap_end: float, duration: float):
        def make(s: float):
            gap = gap_start + (gap_end - gap_start) * min(1.0, s / duration)
            return [
                place(OPEN_HAND, centre=(0.5 + gap / 2, 0.5), handedness="Right"),
                place(OPEN_HAND, centre=(0.5 - gap / 2, 0.5), handedness="Left"),
            ]
        return make

    later.add(spread(0.3, 0.3, 0.3), 0.3).add(spread(0.3, 0.6, 0.6), 0.6).add(spread(0.6, 0.6, 0.5), 0.5)
    hits = run(clf, later.items)
    assert set(kinds(hits)) == {Gesture.ZOOM}
    assert all(h.value > 0 for h in hits)
    # 0.3 -> 0.6 of a 640x480 frame is 0.4 -> 0.8 square units, 2.2 -> 4.4 hand sizes: 4 steps of 0.5.
    assert sum(h.value for h in hits) == 4

    clf2 = GestureClassifier(GestureConfig())
    s2 = arm(clf2)
    back = after(s2).add(spread(0.6, 0.6, 0.3), 0.3).add(spread(0.6, 0.3, 0.6), 0.6).add(spread(0.3, 0.3, 0.5), 0.5)
    assert sum(h.value for h in run(clf2, back.items)) == -4


def test_cooldown_and_no_repeat_while_holding(clf: GestureClassifier) -> None:
    hits = run(clf, Script().hold(OPEN_HAND, 5.0).items)
    assert kinds(hits) == [Gesture.WAKE]  # held for 5 s, fired once


# ── noise fires nothing ─────────────────────────────────────────────────────


def _noise_scripts() -> dict[str, Script]:
    rng = random.Random(7)

    drifting = Script()
    pos = [0.5, 0.5]

    def drift(s: float):
        pos[0] = min(0.85, max(0.15, pos[0] + rng.gauss(0, 0.004)))
        pos[1] = min(0.85, max(0.15, pos[1] + rng.gauss(0, 0.004)))
        return [place(RELAXED, centre=tuple(pos), angle=10 * rng.random())]

    drifting.add(drift, 30.0)

    entering = Script()
    for i in range(10):
        entering.hold(RELAXED, 0.5, centre=(0.3 + 0.04 * i, 0.55)).empty(0.5)

    jitter = Script().add(lambda s: [place(RELAXED, jitter=0.006, rng=rng)], 20.0)

    typing = Script()
    curls = [0.4, 0.4, 0.4, 0.4]

    def type_(s: float):
        if rng.random() < 0.3:  # a finger twitches about every 100 ms
            curls[rng.randrange(4)] = rng.uniform(0.3, 0.5)
        return [place(pose("relaxed", curls=curls), centre=(0.5, 0.7), angle=-20, jitter=0.002, rng=rng)]

    typing.add(type_, 30.0)
    return {"drifting": drifting, "entering": entering, "jitter": jitter, "typing": typing}


@pytest.mark.parametrize("name", ["drifting", "entering", "jitter", "typing"])
def test_noise_fires_nothing_while_disarmed(name: str) -> None:
    clf = GestureClassifier(GestureConfig())
    assert run(clf, _noise_scripts()[name].items) == []


@pytest.mark.parametrize("name", ["drifting", "entering", "jitter", "typing"])
def test_noise_fires_nothing_even_while_armed(name: str) -> None:
    clf = GestureClassifier(GestureConfig(arming=ArmingConfig(armed_timeout=1000)))
    script = arm(clf)
    noise = _noise_scripts()[name]
    frames = [HandFrame(f.t_frame + script.t, f.hands, f.t_landmarks + script.t, f.width, f.height) for f in noise.items]
    assert run(clf, frames) == []
    assert clf.armed


# ── hysteresis ──────────────────────────────────────────────────────────────


def _features(open_=0.0, fist=0.0, pinch=1.0, pointing=0.0) -> HandFeatures:
    return HandFeatures(0.2, (0.5,) * 5, open_, fist, pinch, pointing, 0.5, (0.5, 0.5), (0.5, 0.6), (0.5, 0.3))


def test_pose_hysteresis_rides_out_jitter_around_the_enter_threshold() -> None:
    poses = PoseTracker(GestureConfig())
    assert poses.update(_features(pinch=0.2)) == PINCH
    for d in (0.3, 0.22, 0.35, 0.27, 0.38):  # above enter (0.25) but below exit (0.40)
        assert poses.update(_features(pinch=d)) == PINCH
    assert poses.update(_features(pinch=0.45)) == NONE

    assert poses.update(_features(open_=0.8)) == OPEN
    for score in (0.6, 0.72, 0.58, 0.7):
        assert poses.update(_features(open_=score)) == OPEN
    assert poses.update(_features(open_=0.5)) == NONE
    assert poses.update(_features(open_=0.7)) == NONE  # below enter: stays out

    assert poses.update(_features(fist=0.9, pinch=0.1)) == FIST  # fist wins over pinch


def test_a_jittery_open_palm_still_wakes_exactly_once() -> None:
    clf = GestureClassifier(GestureConfig())
    rng = random.Random(3)
    hits = run(clf, Script().add(lambda s: [place(OPEN_HAND, jitter=0.004, rng=rng)], 4.0).items)
    assert kinds(hits) == [Gesture.WAKE]


def test_a_jittery_pinch_selects_exactly_once() -> None:
    clf = GestureClassifier(GestureConfig())
    script = arm(clf)
    rng = random.Random(5)
    later = after(script).hold(RELAXED, 0.3)
    later.add(lambda s: [place(PINCH_HAND, jitter=0.004, rng=rng)], 0.6).hold(RELAXED, 0.5)
    assert kinds(run(clf, later.items)) == [Gesture.SELECT]


# ── scale, position, rotation and handedness don't matter ─────────────────────


@pytest.mark.parametrize("size", [0.1, 0.18, 0.3])
@pytest.mark.parametrize("centre", [(0.3, 0.4), (0.6, 0.6)])
@pytest.mark.parametrize("handedness", ["Right", "Left"])
def test_results_do_not_depend_on_scale_or_position(size, centre, handedness) -> None:
    placement = {"size": size, "centre": centre, "handedness": handedness, "angle": 12.0}
    clf = GestureClassifier(GestureConfig())
    script = arm(clf, **placement)
    later = after(script).hold(RELAXED, 0.3, **placement).hold(PINCH_HAND, 0.4, **placement).hold(RELAXED, 0.4, **placement).hold(FIST_HAND, 1.0, **placement)
    assert kinds(run(clf, later.items)) == [Gesture.SELECT, Gesture.DISMISS]


def test_palm_facing_can_be_required() -> None:
    clf = GestureClassifier(GestureConfig(wake=WakeConfig(require_palm_facing=True)))
    assert run(clf, Script().hold(OPEN_HAND, 1.0, palm="back").items) == []
    assert kinds(run(clf, after(Script().hold(OPEN_HAND, 1.0)).empty(0.2).hold(OPEN_HAND, 1.0).items)) == [Gesture.WAKE]


def test_reset_and_detail(clf: GestureClassifier) -> None:
    arm(clf)
    assert clf.detail["armed"] is True
    clf.reset()
    assert not clf.armed
    detail = clf.detail
    assert detail["hands"] == 0 and detail["pose"] == NONE
    clf.update(Script().hold(OPEN_HAND, 0.1).items[-1])
    assert {"open", "fist", "pinch", "pointing", "palm"} <= set(clf.detail)


def test_low_confidence_hands_are_ignored(clf: GestureClassifier) -> None:
    hits = run(clf, Script().add(lambda s: [place(OPEN_HAND, score=0.2)], 2.0).items)
    assert hits == []
