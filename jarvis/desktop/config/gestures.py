"""Gesture recognition settings: thresholds, hold times, cooldowns and camera options.

Defaults live here and in ``gestures.toml`` next to this module; a user copy can override
them. Every distance is either relative to hand size (wrist to middle-finger knuckle) or
a fraction of the frame, so the numbers don't depend on how far you sit from the camera.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

DEFAULT_GESTURES_FILE = Path(__file__).with_name("gestures.toml")


class GestureConfigError(ValueError):
    pass


class _Group(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CameraConfig(_Group):
    index: int = Field(0, ge=0)
    target_fps: int = Field(60, ge=1, le=240)
    max_hands: int = Field(2, ge=1, le=2)
    #: Frames arrive unmirrored from the camera. True flips x so SWIPE_LEFT and MOVE dx follow
    #: your own left and right, the way a mirror would.
    mirror_x: bool = True
    #: Hands MediaPipe is less sure of than this are ignored.
    min_hand_score: float = Field(0.5, ge=0.0, le=1.0)


class ArmingConfig(_Group):
    #: Seconds without a gesture before only WAKE works again.
    armed_timeout: float = Field(8.0, gt=0)


class FilterConfig(_Group):
    """One Euro filter on landmark positions (see filters.py)."""

    min_cutoff: float = Field(1.5, gt=0)
    beta: float = Field(8.0, ge=0)
    d_cutoff: float = Field(1.0, gt=0)


class PoseConfig(_Group):
    """Enter and exit thresholds (hysteresis) for each hand pose. Scores are 0..1."""

    open_enter: float = Field(0.75, ge=0, le=1)
    open_exit: float = Field(0.55, ge=0, le=1)
    fist_enter: float = Field(0.75, ge=0, le=1)
    fist_exit: float = Field(0.55, ge=0, le=1)
    point_enter: float = Field(0.7, ge=0, le=1)
    point_exit: float = Field(0.5, ge=0, le=1)
    #: Thumb tip to index tip, in hand sizes: closer than enter starts a pinch, farther than exit ends it.
    pinch_enter: float = Field(0.25, gt=0)
    pinch_exit: float = Field(0.40, gt=0)
    #: Finger ratio (wrist-to-tip over wrist-to-pip) that counts as fully curled (0) and fully extended (1).
    curled_ratio: float = Field(0.75, gt=0)
    extended_ratio: float = Field(1.25, gt=0)

    @model_validator(mode="after")
    def _hysteresis(self) -> PoseConfig:
        for name in ("open", "fist", "point"):
            if getattr(self, f"{name}_exit") >= getattr(self, f"{name}_enter"):
                raise ValueError(f"{name}_exit must be below {name}_enter")
        if self.pinch_exit <= self.pinch_enter:
            raise ValueError("pinch_exit must be above pinch_enter")
        if self.curled_ratio >= self.extended_ratio:
            raise ValueError("curled_ratio must be below extended_ratio")
        return self


class WakeConfig(_Group):
    hold: float = Field(0.30, gt=0)
    #: The wrist may move at most this far (fraction of the frame) during the hold.
    max_motion: float = Field(0.05, gt=0)
    #: Also require the palm to face the camera. Off until calibration confirms the sign.
    require_palm_facing: bool = False
    #: +1 or -1: flips palm_facing if the camera's handedness labels turn out reversed.
    palm_sign: int = Field(1)
    cooldown: float = Field(1.0, ge=0)

    @model_validator(mode="after")
    def _sign(self) -> WakeConfig:
        if self.palm_sign not in (1, -1):
            raise ValueError("palm_sign must be 1 or -1")
        return self


class SwipeConfig(_Group):
    #: Wrist travel, as a fraction of the frame width, within `window` seconds.
    distance: float = Field(0.25, gt=0, le=1)
    window: float = Field(0.40, gt=0)
    #: Vertical travel may be at most this share of the horizontal travel.
    max_slope: float = Field(0.5, gt=0)
    cooldown: float = Field(0.6, ge=0)


class PinchConfig(_Group):
    #: A pinch must last this long before its release counts as SELECT.
    min_hold: float = Field(0.08, ge=0)
    #: Pinches held longer than this are ignored on release.
    max_hold: float = Field(1.5, gt=0)
    cooldown: float = Field(0.3, ge=0)


class FistConfig(_Group):
    dismiss_hold: float = Field(0.50, gt=0)
    #: Moving the fist farther than this (fraction of the frame) turns it into a drag.
    drag_start: float = Field(0.03, gt=0)
    #: MOVE deltas smaller than this (fraction of the frame) are not sent.
    move_deadzone: float = Field(0.002, ge=0)
    cooldown: float = Field(1.0, ge=0)


class PointConfig(_Group):
    #: Index-tip travel up or down (fraction of the frame height) for one focus step.
    distance: float = Field(0.08, gt=0)
    window: float = Field(0.40, gt=0)
    cooldown: float = Field(0.25, ge=0)


class ZoomConfig(_Group):
    #: Change in the distance between two open hands, in hand sizes, for one zoom step.
    step: float = Field(0.5, gt=0)


class GestureConfig(_Group):
    enabled: bool = False
    camera: CameraConfig = CameraConfig()
    arming: ArmingConfig = ArmingConfig()
    filter: FilterConfig = FilterConfig()
    pose: PoseConfig = PoseConfig()
    wake: WakeConfig = WakeConfig()
    swipe: SwipeConfig = SwipeConfig()
    pinch: PinchConfig = PinchConfig()
    fist: FistConfig = FistConfig()
    point: PointConfig = PointConfig()
    zoom: ZoomConfig = ZoomConfig()


def load_gesture_config(path: Path | None = None) -> GestureConfig:
    """Read and validate a gestures file (the bundled defaults if `path` is None).

    Raises GestureConfigError with a readable reason.
    """
    path = path or DEFAULT_GESTURES_FILE
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise GestureConfigError(f"Gestures file not found: {path.name}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise GestureConfigError(f"{path.name} is not valid TOML: {exc}") from exc
    try:
        return GestureConfig.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "(file)"
        raise GestureConfigError(f"{path.name}: {where}: {first['msg']}") from exc
