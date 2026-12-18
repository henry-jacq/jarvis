"""Expose the Python singletons to QML as ``import Holodesk`` (``Theme`` and ``Hud``).

The types are registered once per process; each engine asks the provider for
the instances current at load time, so tests can build fresh stacks.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlEngine, qmlRegisterSingletonType

from jarvis.desktop.ui.bridge import HudBridge
from jarvis.desktop.ui.theme import ThemeController

QML_URI = "Holodesk"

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


def expose(theme: ThemeController, hud: HudBridge) -> None:
    """Make ``theme`` and ``hud`` the singletons for the next engine that loads."""
    global _registered
    _current["Theme"] = theme
    _current["Hud"] = hud
    if not _registered:
        qmlRegisterSingletonType(ThemeController, QML_URI, 1, 0, "Theme", _provide_theme)
        qmlRegisterSingletonType(HudBridge, QML_URI, 1, 0, "Hud", _provide_hud)
        _registered = True
