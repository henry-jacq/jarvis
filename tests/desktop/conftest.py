"""Shared fixtures.

Qt runs on the offscreen platform: no test needs a display, camera,
microphone or network.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_FORCE_STDERR_LOGGING", "1")

import asyncio  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
from collections.abc import Awaitable, Callable, Iterator  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtQuick import QQuickWindow  # noqa: E402

from jarvis.desktop.app import QML_MAIN  # noqa: E402
from jarvis.desktop.config.settings import SettingsStore, UiSettings  # noqa: E402
from jarvis.desktop.config.theme import DEFAULT_THEME, THEMES_DIR  # noqa: E402
from jarvis.kernel.bus import EventBus  # noqa: E402
from jarvis.desktop.input.mock_source import MockSource  # noqa: E402
from jarvis.desktop.ui.bridge import HudBridge  # noqa: E402
from jarvis.desktop.ui.registry import expose  # noqa: E402
from jarvis.desktop.ui.theme import ThemeController  # noqa: E402


@pytest.fixture(scope="session")
def qapp() -> QGuiApplication:
    app = QGuiApplication.instance() or QGuiApplication([])
    return app  # type: ignore[return-value]


async def _pump(seconds: float = 0.05) -> None:
    """Let Qt run timers, animations and queued signals alongside the asyncio loop."""
    end = time.monotonic() + seconds
    while True:
        QCoreApplication.processEvents()
        await asyncio.sleep(0.005)
        if time.monotonic() >= end:
            return


@pytest.fixture
def pump(qapp: QGuiApplication) -> Callable[[float], Awaitable[None]]:
    return _pump


@pytest.fixture
def themes_dir(tmp_path: Path) -> Path:
    """A writable copy of the shipped themes."""
    target = tmp_path / "themes"
    shutil.copytree(THEMES_DIR, target)
    return target


@dataclass
class Stack:
    bus: EventBus
    store: SettingsStore
    settings: UiSettings
    theme: ThemeController
    hud: HudBridge
    mock: MockSource
    engine: QQmlApplicationEngine
    window: QQuickWindow
    warnings: list[str] = field(default_factory=list)


@pytest.fixture
def make_stack(qapp: QGuiApplication, tmp_path: Path) -> Iterator[Callable[..., Stack]]:
    """Builds the real HUD (bus, theme, bridge, QML) without showing a window."""
    created: list[Stack] = []

    def factory(themes_dir: Path = THEMES_DIR, theme_id: str = DEFAULT_THEME, live: bool = False,
                gestures: object = None, gesture_debug: object = None, voice: object = None,
                speech: object = None) -> Stack:
        bus = EventBus()
        store = SettingsStore(tmp_path / "settings.json")
        settings = store.load()
        theme = ThemeController(theme_id, themes_dir)
        settings.theme = theme.theme_id
        hud = HudBridge(bus, theme, settings, store, live=live, gestures=gestures, voice=voice, speech=speech)
        mock = MockSource(bus)
        expose(theme, hud, gesture_debug)
        engine = QQmlApplicationEngine()
        warnings: list[str] = []
        engine.setOutputWarningsToStandardError(False)
        engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
        engine.load(QML_MAIN.as_uri())
        roots = engine.rootObjects()
        assert roots, f"Main.qml failed to load: {warnings}"
        stack = Stack(bus, store, settings, theme, hud, mock, engine, roots[0], warnings)
        created.append(stack)
        return stack

    yield factory

    for stack in created:
        stack.engine.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
