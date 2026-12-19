"""Expose the Python singletons to QML as ``import Jarvis`` (``Theme``, ``Hud`` and ``GestureDebug``).

The types are registered once per process; each engine asks the provider for
the instances current at load time, so tests can build fresh stacks.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlEngine, qmlRegisterSingletonType

from jarvis.desktop.ui.bridge import HudBridge
from jarvis.desktop.ui.gesture_debug import GestureDebug
from jarvis.desktop.ui.theme import ThemeController

QML_URI = "Jarvis"

_current: dict[str, QObject] = {}
_registered = False


def _owned(name: str) -> QObject:
    obj = _current[name]
    # Python owns these objects; QML must never delete them with the engine.
    QQmlEngine.setObjectOwnership(obj, QQmlEngine.ObjectOwnership.CppOwnership)
    return obj


# PySide6 needs plain functions here (it inspects their code), not partials or lambdas.
def _provide_theme(_engine: QQmlEngine) -> QObject:
    return _owned("Theme")


def _provide_hud(_engine: QQmlEngine) -> QObject:
    return _owned("Hud")


def _provide_gesture_debug(_engine: QQmlEngine) -> QObject:
    return _owned("GestureDebug")


def expose(theme: ThemeController, hud: HudBridge, gesture_debug: GestureDebug | None = None) -> None:
    """Make ``theme``, ``hud`` and ``gesture_debug`` the singletons for the next engine that loads.

    Without a ``gesture_debug`` an inactive one is used, so the overlay simply stays hidden.
    """
    global _registered
    _current["Theme"] = theme
    _current["Hud"] = hud
    _current["GestureDebug"] = gesture_debug if gesture_debug is not None else GestureDebug(parent=hud)
    if not _registered:
        qmlRegisterSingletonType(ThemeController, QML_URI, 1, 0, "Theme", _provide_theme)
        qmlRegisterSingletonType(HudBridge, QML_URI, 1, 0, "Hud", _provide_hud)
        qmlRegisterSingletonType(GestureDebug, QML_URI, 1, 0, "GestureDebug", _provide_gesture_debug)
        _registered = True
