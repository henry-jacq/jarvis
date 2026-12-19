"""Gestures in the app: off by default, G toggles them, CAM LIVE shows, no gesture code loads while off."""

from __future__ import annotations

import subprocess
import sys

from PySide6.QtQuick import QQuickItem

from jarvis.desktop import app as desktop_app
from jarvis.desktop.gesture.controller import GestureController
from jarvis.kernel.events import (
    CameraState, CameraStatus, Command, CommandEvent, InputEvent, InputKind, InputSource, Notice,
)


class FakeGestures:
    def __init__(self, works: bool = True) -> None:
        self.works = works
        self.calls: list[bool] = []

    def set_enabled(self, enabled: bool) -> bool:
        self.calls.append(enabled)
        return enabled and self.works


def test_flags_parse() -> None:
    args = desktop_app.parse_args(["--gestures"])
    assert args.gestures and not args.get_gesture_model
    assert desktop_app.parse_args(["--get-gesture-model"]).get_gesture_model


def test_get_gesture_model_flag_runs_the_download_and_exits(monkeypatch, capsys) -> None:  # noqa: ANN001
    from jarvis.desktop.gesture import model

    monkeypatch.setattr(model, "ensure_model", lambda download=False: model.model_path() if download else None)
    assert desktop_app.main(["--get-gesture-model"]) == 0
    assert "SHA-256 verified" in capsys.readouterr().out


async def test_g_toggles_the_camera_and_cam_live_shows(make_stack, pump) -> None:  # noqa: ANN001
    gestures = FakeGestures()
    stack = make_stack(live=True, gestures=gestures)
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=InputSource.KEYBOARD))  # open the HUD
    await pump(0.4)
    chip = stack.window.findChild(QQuickItem, "camChip")
    assert chip is not None and not chip.isVisible()

    await stack.bus.publish(CommandEvent(command=Command.TOGGLE_CAMERA, source=InputSource.KEYBOARD))
    assert gestures.calls == [True] and stack.settings.gestures_enabled
    await stack.bus.publish(CameraStatus(state=CameraState.LIVE))
    await pump(0.02)
    assert chip.isVisible() and stack.hud.property("sensorLive")

    await stack.bus.publish(CommandEvent(command=Command.TOGGLE_CAMERA, source=InputSource.KEYBOARD))
    await stack.bus.publish(CameraStatus(state=CameraState.OFF))
    await pump(0.02)
    assert gestures.calls == [True, False] and not stack.settings.gestures_enabled
    assert not chip.isVisible() and not stack.hud.property("sensorLive")
    assert stack.warnings == []


async def test_after_no_camera_g_retries(make_stack) -> None:  # noqa: ANN001
    gestures = FakeGestures()
    stack = make_stack(live=True, gestures=gestures)
    await stack.bus.publish(CommandEvent(command=Command.TOGGLE_CAMERA, source=InputSource.KEYBOARD))
    await stack.bus.publish(CameraStatus(state=CameraState.NO_CAMERA))
    await stack.bus.publish(CommandEvent(command=Command.TOGGLE_CAMERA, source=InputSource.KEYBOARD))
    assert gestures.calls == [True, True]


async def test_demo_mode_has_no_camera(make_stack) -> None:  # noqa: ANN001
    stack = make_stack()
    await stack.bus.publish(CommandEvent(command=Command.TOGGLE_CAMERA, source=InputSource.KEYBOARD))
    await stack.bus.drain()
    assert any("aren't available" in e.text for e in stack.bus.history if isinstance(e, Notice))
    assert not stack.settings.gestures_enabled


def test_controller_builds_the_source_only_when_turned_on(qapp) -> None:  # noqa: ANN001
    built = []

    class Source:
        running = False

        def start(self) -> None:
            self.running = True

        def stop(self) -> None:
            self.running = False

    def factory(_bus: object) -> Source:
        built.append(Source())
        return built[-1]

    ctl = GestureController(object(), factory=factory)  # type: ignore[arg-type]
    assert built == [] and not ctl.enabled
    assert ctl.set_enabled(True) and ctl.enabled and len(built) == 1
    assert not ctl.set_enabled(False) and not ctl.enabled
    assert ctl.set_enabled(True) and len(built) == 1  # reused


def test_gestures_off_loads_no_camera_or_model_code() -> None:
    code = (
        "import sys, os; os.environ['QT_QPA_PLATFORM']='offscreen';"
        "import jarvis.desktop.app, jarvis.desktop.gesture.controller, jarvis.desktop.gesture.source;"
        "bad = [m for m in ('cv2', 'mediapipe') if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_real_source_builds_from_step_one_config(monkeypatch) -> None:  # noqa: ANN001
    """make_gesture_source wires the real classifier and config into the capture settings (no camera opened)."""
    from jarvis.desktop.gesture import model, source
    from jarvis.desktop.gesture.classifier import GestureClassifier
    from jarvis.kernel.bus import EventBus

    monkeypatch.setattr(model, "ensure_model", lambda download=False: None)
    built = source.make_gesture_source(EventBus())
    assert isinstance(built._classifier, GestureClassifier)
    settings = built._process.settings
    assert (settings.camera_index, settings.target_fps, settings.max_hands) == (0, 60, 2)
    assert not built._process.is_alive()


async def test_a_held_open_palm_reaches_the_bus_as_wake() -> None:
    """End to end without a camera: synthetic frames -> real classifier -> source -> InputEvent(WAKE, gesture)."""
    import asyncio

    from jarvis.desktop.config.gestures import load_gesture_config
    from jarvis.desktop.gesture.classifier import GestureClassifier
    from jarvis.desktop.gesture.source import GestureSource
    from jarvis.kernel.bus import EventBus
    from jarvis.kernel.events import InputEvent, InputKind, InputSource
    from tests.desktop.gesture.test_classifier import OPEN_HAND
    from tests.desktop.gesture.synth import Script

    class _NoProcess:
        settings = None

        def is_alive(self) -> bool:
            return False

    bus = EventBus()
    got: list[InputEvent] = []
    bus.subscribe(InputEvent, got.append)
    source = GestureSource(bus, GestureClassifier(load_gesture_config()), _NoProcess())
    for item in Script().hold(OPEN_HAND, 2.0).items:
        source._on_frame(item)
    await asyncio.sleep(0)
    await bus.drain()
    assert [(e.kind, e.source) for e in got] == [(InputKind.WAKE, InputSource.GESTURE)]
