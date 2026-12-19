"""Composition root: builds the bus, wires every layer and runs the Qt + asyncio loop."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import signal
import sys
from pathlib import Path

import qasync
from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from jarvis.desktop import __version__
from jarvis.desktop.config.settings import SettingsStore
from jarvis.desktop.config.theme import available_themes
from jarvis.kernel.bus import EventBus
from jarvis.kernel.config import HOME_ENV, jarvis_home
from jarvis.kernel.events import InputEvent, InputKind, InputSource
from jarvis.desktop.gesture.controller import GestureController
from jarvis.desktop.input.audio import LevelMeter
from jarvis.desktop.input.mock_source import MockSource
from jarvis.desktop.service_bridge import ServiceBridge
from jarvis.desktop.ui.benchmark import Benchmark
from jarvis.desktop.ui.bridge import HudBridge
from jarvis.desktop.ui.frame_stats import FrameStats
from jarvis.desktop.ui.registry import expose
from jarvis.desktop.ui.theme import ThemeController
from jarvis.desktop.ui.window import WindowController

log = logging.getLogger("jarvis.desktop")

SETTINGS_FILE = "desktop.json"

QML_MAIN = Path(__file__).parent / "ui" / "qml" / "Main.qml"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="jarvis desktop", description="Jarvis desktop: the holographic HUD (Holodesk).")
    p.add_argument("--theme", choices=available_themes(), help="theme to use (default: the last one used)")
    p.add_argument("--on-top", action="store_true", help="keep the window above other windows")
    p.add_argument("--opaque", action="store_true", help="opaque panel, for systems without transparency")
    p.add_argument("--mic", action="store_true", help="drive the waveform from the microphone level")
    p.add_argument("--expanded", action="store_true", help="start with the panel open")
    p.add_argument("--gestures", action="store_true",
                   help="turn on hand gestures through the webcam (remembered; G toggles them)")
    p.add_argument("--get-gesture-model", action="store_true",
                   help="download and verify the hand model for gestures (about 8 MB), then exit")
    p.add_argument("--demo", action="store_true",
                   help="offline demo data instead of the engine service (benchmarks always use it)")
    p.add_argument("--config-dir", type=Path, help=f"where {SETTINGS_FILE} lives (default: the Jarvis app-data folder)")
    p.add_argument("--benchmark", type=float, metavar="SECONDS",
                   help="run a scripted tour of the HUD, print frame timing as JSON and exit")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    p.add_argument("--version", action="version", version=f"jarvis {__version__}")
    return p.parse_args(argv)


def _config_dir(args: argparse.Namespace) -> Path:
    if args.config_dir:
        return args.config_dir
    return jarvis_home()


def _adopt_legacy_settings(path: Path) -> None:
    """Copy settings saved before the rename (``<app data>/Holodesk/settings.json``) once."""
    legacy = path.parent.parent / "Holodesk" / "settings.json"
    if path.exists() or not legacy.is_file():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, path)
        log.info("Adopted settings from %s", legacy)
    except OSError as exc:  # never block start-up on this
        log.warning("Could not adopt legacy settings from %s: %s", legacy, exc)


class _FrameTicker(QObject):
    """Receives frameSwapped on the GUI thread.

    The signal comes from Qt's render thread. Running Python there can deadlock
    when the GUI thread holds the GIL while it waits for the render thread (for
    example during show() or a resize), so the tick is queued instead.
    """

    def __init__(self, stats: FrameStats) -> None:
        super().__init__()
        self._stats = stats

    @Slot()
    def tick(self) -> None:
        self._stats.tick()


class DesktopApp:
    """Owns every long-lived object; everything is built inside the running loop."""

    def __init__(self, app: QGuiApplication, args: argparse.Namespace) -> None:
        self.app = app
        self.args = args
        self.exit_code = 0
        self._quit = asyncio.Event()

    def quit(self, code: int | None = None) -> None:
        if code is not None:
            self.exit_code = code
        self._quit.set()

    def _build(self) -> None:
        args = self.args
        self.bus = EventBus()
        settings_path = _config_dir(args) / SETTINGS_FILE
        if not args.config_dir and not os.environ.get(HOME_ENV):
            _adopt_legacy_settings(settings_path)
        self.store = SettingsStore(settings_path, persist=args.benchmark is None)
        self.settings = self.store.load()
        if args.theme:
            self.settings.theme = args.theme
        if args.on_top:
            self.settings.always_on_top = True
        if args.opaque:
            self.settings.opaque = True
        if args.mic:
            self.settings.audio_source = "mic"
        if args.gestures:
            self.settings.gestures_enabled = True

        self.theme = ThemeController(self.settings.theme)
        self.settings.theme = self.theme.theme_id
        self.audio = LevelMeter(self.bus)
        # Live mode follows the engine service; --demo and benchmarks use the offline mock.
        self.live = not (args.demo or args.benchmark)
        # The camera never opens in --demo or benchmark runs.
        self.gestures = GestureController(self.bus) if self.live else None
        self.hud = HudBridge(self.bus, self.theme, self.settings, self.store, audio=self.audio, live=self.live,
                             gestures=self.gestures)
        self.mock = None if self.live else MockSource(self.bus)
        self.service = ServiceBridge(self.bus) if self.live else None
        self.stats = FrameStats()

        expose(self.theme, self.hud)
        self.engine = QQmlApplicationEngine()
        self.engine.setOutputWarningsToStandardError(False)
        self.engine.warnings.connect(lambda warnings: [log.warning("QML: %s", w.toString()) for w in warnings])
        self.engine.load(QML_MAIN.as_uri())
        roots = self.engine.rootObjects()
        if not roots:
            raise RuntimeError(f"Could not load {QML_MAIN}")
        self.window: QQuickWindow = roots[0]
        self.window_ctl = WindowController(
            self.window, self.hud, self.theme, self.settings, save=lambda: self.store.save(self.settings)
        )

        self.hud.quitRequested.connect(self.quit)
        self.window.closing.connect(lambda *_: self.quit())
        self._ticker = _FrameTicker(self.stats)
        self.window.frameSwapped.connect(self._ticker.tick, Qt.ConnectionType.QueuedConnection)
        self._fps_timer = QTimer()
        self._fps_timer.setInterval(500)
        self._fps_timer.timeout.connect(lambda: self.hud.set_fps(self.stats.fps()))
        self._fps_timer.start()

    async def run(self) -> int:
        self._build()
        loop = asyncio.get_running_loop()
        signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(self.quit))

        self.settings.audio_source = self.audio.set_source(self.settings.audio_source)
        self.audio.start()
        if self.mock is not None:
            await self.mock.seed()
        self.window_ctl.show()
        if self.service is not None:
            self.service.start()  # connects in the background; the HUD shows its state
        if self.gestures is not None and self.settings.gestures_enabled:
            self.settings.gestures_enabled = self.gestures.set_enabled(True)
        if self.args.expanded:
            self.bus.emit(InputEvent(kind=InputKind.SELECT, source=InputSource.KEYBOARD))
        if self.args.benchmark:
            self._benchmark = Benchmark(self.bus, self.stats, self.args.benchmark, self._benchmark_done)
            self._benchmark.start()

        await self._quit.wait()

        self._fps_timer.stop()
        self.audio.stop()
        if self.gestures is not None:
            enabled = self.settings.gestures_enabled
            self.gestures.stop()
            self.settings.gestures_enabled = enabled  # remembered for next start
        if self.mock is not None:
            await self.mock.stop()
        if self.service is not None:
            await self.service.stop()
        await self.bus.drain()
        self.store.save(self.settings)
        self.window.hide()
        return self.exit_code

    def _benchmark_done(self, summary: dict[str, float]) -> None:
        screen = self.window.screen()
        summary = {
            **summary,
            "refresh_hz": round(screen.refreshRate(), 1) if screen else 0.0,
            "graphics_api": str(self.window.rendererInterface().graphicsApi()).rsplit(".", 1)[-1],
        }
        passed = summary["avg_fps"] >= 58.0 and summary["p95_ms"] <= 1000.0 / 60.0 * 1.2
        summary["meets_60fps"] = passed
        print(json.dumps(summary, indent=2))
        self.quit(0 if passed else 1)


def get_gesture_model() -> int:
    from jarvis.desktop.gesture.model import ModelError, ensure_model, model_path

    try:
        path = ensure_model(download=True)
    except (ModelError, OSError) as exc:
        print(f"Gesture model not installed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # network errors from httpx
        print(f"Gesture model not installed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Gesture model ready (SHA-256 verified): {path or model_path()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.get_gesture_model:
        return get_gesture_model()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Qt logs to the Windows debugger when there is no console (e.g. Git Bash); keep it on stderr.
    os.environ.setdefault("QT_FORCE_STDERR_LOGGING", "1")
    if args.benchmark:
        os.environ.setdefault("QSG_INFO", "1")  # logs the GPU adapter Qt picked
    QQuickWindow.setDefaultAlphaBuffer(True)
    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName("Jarvis")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    desktop = DesktopApp(app, args)
    try:
        return asyncio.run(desktop.run(), loop_factory=qasync.QEventLoop)
    finally:
        engine = getattr(desktop, "engine", None)
        if engine is not None:
            engine.deleteLater()
            del desktop.engine


if __name__ == "__main__":
    sys.exit(main())
