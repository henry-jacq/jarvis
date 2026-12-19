"""Rule-based gesture classifier: HandFrames in, GestureHits out.

A small state machine, deterministic because it only uses ``frame.t_frame``:

- **Smoothing:** a One Euro filter on every landmark, per hand.
- **Poses with hysteresis:** each pose (open, fist, pinch, point) has an enter and an exit
  threshold, so jitter around one threshold can't flicker the pose.
- **Gestures from poses over time:**
  - WAKE: open palm held still for ``wake.hold``.
  - DISMISS: fist held still for ``fist.dismiss_hold``.
  - SELECT: pinch, then release.
  - SWIPE_LEFT / SWIPE_RIGHT: an open hand travelling sideways.
  - MOVE: a fist that moves (grab and drag).
  - POINT_DOWN / POINT_UP: index-only pointing moved down or up.
  - ZOOM: two open hands moving apart or together.
- **Arming:** while disarmed only WAKE fires. WAKE arms; every gesture keeps the arm alive;
  it lapses after ``arming.armed_timeout`` seconds without a gesture, or after DISMISS. This
  is the main guard against triggers while typing or resting.
- **No repeats:** WAKE and DISMISS fire once per pose; every gesture has a cooldown.

Swipe direction: the camera delivers unmirrored frames, so a hand moving to *your* left moves
right in the image. With ``camera.mirror_x`` (the default) x is flipped first, so SWIPE_LEFT
means your hand moved to your own left, and MOVE dx is positive when you move right. With
``mirror_x = false`` directions are in raw camera coordinates (SWIPE_LEFT = towards image left).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from jarvis.desktop.config.gestures import GestureConfig
from jarvis.desktop.gesture.features import HandFeatures, hand_features
from jarvis.desktop.gesture.filters import PointsFilter
from jarvis.desktop.gesture.types import Gesture, GestureHit, Hand, HandFrame

NONE, OPEN, FIST, PINCH, POINT = "none", "open", "fist", "pinch", "point"


class PoseTracker:
    """Picks the current pose from features, with hysteresis."""

    def __init__(self, config: GestureConfig) -> None:
        self.config = config
        self.pose = NONE

    def reset(self) -> None:
        self.pose = NONE

    def _holds(self, pose: str, f: HandFeatures) -> bool:
        p = self.config.pose
        return {
            OPEN: f.open_score >= p.open_exit,
            FIST: f.fist_score >= p.fist_exit,
            PINCH: f.pinch <= p.pinch_exit,
            POINT: f.pointing >= p.point_exit,
        }.get(pose, False)

    def _enters(self, pose: str, f: HandFeatures) -> bool:
        p = self.config.pose
        return {
            OPEN: f.open_score >= p.open_enter,
            FIST: f.fist_score >= p.fist_enter,
            PINCH: f.pinch <= p.pinch_enter,
            POINT: f.pointing >= p.point_enter,
        }[pose]

    def update(self, f: HandFeatures) -> str:
        if self.pose != NONE and self._holds(self.pose, f):
            return self.pose
        # A curled hand can bring the thumb near the index tip, so fist wins over pinch.
        for pose in (FIST, PINCH, POINT, OPEN):
            if self._enters(pose, f):
                self.pose = pose
                return pose
        self.pose = NONE
        return NONE


@dataclass
class _HandState:
    filter: PointsFilter
    poses: PoseTracker
    pose: str = NONE
    pose_since: float = 0.0
    fired: bool = False  # WAKE or DISMISS already fired for this pose
    history: deque[tuple[float, float, float]] = field(default_factory=lambda: deque(maxlen=120))  # t, x, y
    anchor: tuple[float, float] | None = None  # fist start (frame fractions)
    last: tuple[float, float] | None = None  # last fist position, for MOVE deltas
    dragging: bool = False
    released_pinch: bool = False  # a pinch just ended after a valid hold: SELECT
    features: HandFeatures | None = None


class GestureClassifier:
    def __init__(self, config: GestureConfig) -> None:
        self.config = config
        self._hands: dict[str, _HandState] = {}
        self._armed = False
        self._last_activity = 0.0
        self._cooldown_until: dict[Gesture, float] = {}
        self._zoom_base: float | None = None
        self._t = 0.0
        self._aspect = 1.0

    # ── public API ──────────────────────────────────────────────────────────

    @property
    def armed(self) -> bool:
        return self._armed

    def reset(self) -> None:
        self._hands.clear()
        self._armed = False
        self._cooldown_until.clear()
        self._zoom_base = None

    @property
    def detail(self) -> dict[str, Any]:
        """Live state for the debug overlay."""
        primary = next(iter(self._hands.values()), None)
        info: dict[str, Any] = {
            "armed": self._armed,
            "armed_left": max(0.0, self.config.arming.armed_timeout - (self._t - self._last_activity)) if self._armed else 0.0,
            "hands": len(self._hands),
            "pose": primary.pose if primary else NONE,
            "pose_for": (self._t - primary.pose_since) if primary else 0.0,
            "dragging": bool(primary and primary.dragging),
            "zooming": self._zoom_base is not None,
        }
        if primary and primary.features:
            f = primary.features
            info.update(open=f.open_score, fist=f.fist_score, pinch=f.pinch, pointing=f.pointing, palm=f.palm_facing)
        return info

    def update(self, frame: HandFrame) -> list[GestureHit]:
        t = frame.t_frame
        self._t = t
        if self._armed and t - self._last_activity > self.config.arming.armed_timeout:
            self._armed = False

        hands = [h for h in frame.hands if h.score >= self.config.camera.min_hand_score][: self.config.camera.max_hands]
        aspect = frame.width / frame.height if frame.width and frame.height else 1.0
        self._aspect = aspect
        states = self._track(hands, t, aspect)

        if not states:  # no hand: every pose timer starts over
            self._zoom_base = None
            return []

        hits: list[GestureHit] = []
        if len(states) == 2:
            hits += self._zoom(states, t)
        else:
            self._zoom_base = None
            hits += self._single(states[0], t)
        return self._gate(hits, t)

    # ── tracking and smoothing ──────────────────────────────────────────────

    def _track(self, hands: list[Hand], t: float, aspect: float) -> list[_HandState]:
        keys = []
        for index, hand in enumerate(hands):
            key = hand.handedness
            if key in keys:  # both hands labelled the same: fall back to order
                key = f"{key}#{index}"
            keys.append(key)
        for gone in set(self._hands) - set(keys):
            del self._hands[gone]
        f = self.config.filter
        p = self.config.pose
        states = []
        for key, hand in zip(keys, hands):
            state = self._hands.get(key)
            if state is None:
                state = self._hands[key] = _HandState(PointsFilter(f.min_cutoff, f.beta, f.d_cutoff), PoseTracker(self.config))
            smooth = Hand(state.filter(hand.landmarks, t), hand.handedness, hand.score)  # type: ignore[arg-type]
            feats = hand_features(smooth, aspect, p.curled_ratio, p.extended_ratio, self.config.wake.palm_sign)
            state.features = feats
            pose = state.poses.update(feats)
            if pose != state.pose:
                self._leave_pose(state, t)
                state.pose, state.pose_since, state.fired = pose, t, False
                state.history.clear()
                state.anchor = state.last = None
                state.dragging = False
            state.history.append((t, feats.wrist[0], feats.wrist[1]) if pose != POINT else (t, feats.index_tip[0], feats.index_tip[1]))
            states.append(state)
        return states

    def _leave_pose(self, state: _HandState, t: float) -> None:
        """Pose ended: a pinch released after a valid hold becomes SELECT (sent by _single)."""
        held = t - state.pose_since
        pc = self.config.pinch
        state.released_pinch = state.pose == PINCH and pc.min_hold <= held <= pc.max_hold

    # ── single-hand gestures ────────────────────────────────────────────────

    def _x(self, x: float) -> float:
        return 1.0 - x if self.config.camera.mirror_x else x

    def _single(self, s: _HandState, t: float) -> list[GestureHit]:
        hits: list[GestureHit] = []
        if s.released_pinch:
            s.released_pinch = False
            hits.append(GestureHit(Gesture.SELECT, t))
        f = s.features
        assert f is not None
        held = t - s.pose_since

        if s.pose == OPEN:
            hits += self._open(s, f, t, held)
        elif s.pose == FIST:
            hits += self._fist(s, f, t, held)
        elif s.pose == POINT:
            hits += self._point(s, t)
        return hits

    def _window(self, s: _HandState, t: float, seconds: float) -> list[tuple[float, float, float]]:
        return [h for h in s.history if t - h[0] <= seconds]

    def _open(self, s: _HandState, f: HandFeatures, t: float, held: float) -> list[GestureHit]:
        hits: list[GestureHit] = []
        sw = self.config.swipe
        recent = self._window(s, t, sw.window)
        if len(recent) >= 2:
            dx = self._x(recent[-1][1]) - self._x(recent[0][1])
            dy = recent[-1][2] - recent[0][2]
            if abs(dx) >= sw.distance and abs(dy) <= sw.max_slope * abs(dx):
                gesture = Gesture.SWIPE_RIGHT if dx > 0 else Gesture.SWIPE_LEFT
                hits.append(GestureHit(gesture, t, detail={"dx": dx, "dy": dy}))
                s.history.clear()
                s.fired = True  # a swiping hand is not a wake
                return hits
        wk = self.config.wake
        if not s.fired and held >= wk.hold:
            still = self._window(s, t, wk.hold)
            xs = [h[1] for h in still]
            ys = [h[2] for h in still]
            motion = max(max(xs) - min(xs), max(ys) - min(ys)) if still else 0.0
            facing = f.palm_facing > 0 or not wk.require_palm_facing
            if motion <= wk.max_motion and facing:
                s.fired = True
                hits.append(GestureHit(Gesture.WAKE, t, detail={"motion": motion}))
        return hits

    def _fist(self, s: _HandState, f: HandFeatures, t: float, held: float) -> list[GestureHit]:
        fc = self.config.fist
        pos = (self._x(f.centre[0]), f.centre[1])
        if s.anchor is None:
            s.anchor = s.last = pos
            return []
        assert s.last is not None
        if not s.dragging and max(abs(pos[0] - s.anchor[0]), abs(pos[1] - s.anchor[1])) > fc.drag_start:
            s.dragging = True
            s.fired = True  # a drag never turns into DISMISS
            s.last = s.anchor
        if s.dragging:
            dx, dy = pos[0] - s.last[0], pos[1] - s.last[1]
            if max(abs(dx), abs(dy)) >= fc.move_deadzone:
                s.last = pos
                return [GestureHit(Gesture.MOVE, t, dx=dx, dy=dy)]
            return []
        if not s.fired and held >= fc.dismiss_hold:
            s.fired = True
            return [GestureHit(Gesture.DISMISS, t)]
        return []

    def _point(self, s: _HandState, t: float) -> list[GestureHit]:
        pc = self.config.point
        recent = self._window(s, t, pc.window)
        if len(recent) < 2:
            return []
        dy = recent[-1][2] - recent[0][2]
        if abs(dy) >= pc.distance:
            s.history.clear()
            s.history.append(recent[-1])
            return [GestureHit(Gesture.POINT_DOWN if dy > 0 else Gesture.POINT_UP, t, detail={"dy": dy})]
        return []

    # ── two hands ───────────────────────────────────────────────────────────

    def _zoom(self, states: list[_HandState], t: float) -> list[GestureHit]:
        a, b = (s.features for s in states)
        assert a is not None and b is not None
        for s in states:
            if s.pose != OPEN:
                s.released_pinch = False
        if not all(s.pose == OPEN for s in states):
            self._zoom_base = None
            return []
        for s in states:
            s.fired = True  # two open hands are a zoom, not a wake
            s.released_pinch = False
        size = (a.size + b.size) / 2
        dx = (a.centre[0] - b.centre[0]) * self._aspect  # hand size is in aspect-corrected units
        dy = a.centre[1] - b.centre[1]
        spread = (dx * dx + dy * dy) ** 0.5 / max(size, 1e-6)
        if self._zoom_base is None:
            self._zoom_base = spread
            return []
        step = self.config.zoom.step
        steps = int((spread - self._zoom_base) / step)
        if steps == 0:
            return []
        self._zoom_base += steps * step
        return [GestureHit(Gesture.ZOOM, t, value=float(steps), detail={"spread": spread})]

    # ── arming and cooldowns ────────────────────────────────────────────────

    def _cooldown(self, gesture: Gesture) -> float:
        c = self.config
        return {
            Gesture.WAKE: c.wake.cooldown,
            Gesture.SELECT: c.pinch.cooldown,
            Gesture.SWIPE_LEFT: c.swipe.cooldown,
            Gesture.SWIPE_RIGHT: c.swipe.cooldown,
            Gesture.DISMISS: c.fist.cooldown,
            Gesture.POINT_DOWN: c.point.cooldown,
            Gesture.POINT_UP: c.point.cooldown,
        }.get(gesture, 0.0)

    def _gate(self, hits: list[GestureHit], t: float) -> list[GestureHit]:
        out: list[GestureHit] = []
        for hit in hits:
            g = hit.gesture
            if not self._armed and g is not Gesture.WAKE:
                continue
            group = Gesture.SWIPE_LEFT if g is Gesture.SWIPE_RIGHT else Gesture.POINT_DOWN if g is Gesture.POINT_UP else g
            if t < self._cooldown_until.get(group, float("-inf")):
                continue
            self._cooldown_until[group] = t + self._cooldown(g)
            out.append(hit)
            self._last_activity = t
            if g is Gesture.WAKE:
                self._armed = True
            elif g is Gesture.DISMISS:
                self._armed = False
        return out
