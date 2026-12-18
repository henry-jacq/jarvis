"""Window geometry: the orb stays put on screen while the window grows into the panel.

The window is small (just the orb) when collapsed and panel-sized when open,
so the empty desktop around the orb never swallows clicks. On expand the
window grows around the orb's current position, clamped to the screen; on
collapse it shrinks back to wherever the orb is.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QPoint, QRect, QSize, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickWindow

from jarvis.desktop.config.settings import UiSettings
from jarvis.desktop.ui.bridge import HudBridge
from jarvis.desktop.ui.theme import ThemeController

EDGE_GAP = 24


class WindowController(QObject):
    def __init__(
        self,
        window: QQuickWindow,
        hud: HudBridge,
        theme: ThemeController,
        settings: UiSettings,
        save: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._win = window
        self._hud = hud
        self._theme = theme
        self._settings = settings
        self._save = save
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._remember_orb)

        hud.expandedChanged.connect(self._on_expanded)
        hud.collapseDone.connect(self._on_collapsed)
        hud.zoomChanged.connect(self._refit)
        hud.moveRequested.connect(self.move_by)
        theme.changed.connect(self._refit)
        window.xChanged.connect(self._on_moved)
        window.yChanged.connect(self._on_moved)

    # --- geometry helpers ---------------------------------------------------

    def _orb(self) -> int:
        return self._theme.theme.size.orb

    def _expanded_size(self) -> QSize:
        t = self._theme.theme
        zoom = self._hud.state.zoom
        m = t.glow.margin
        return QSize(round(t.size.panel_width * zoom + 2 * m), round(t.size.panel_height * zoom + 2 * m))

    def _orb_center_offset(self) -> QPoint:
        """Where the orb's centre sits inside the open window (QML computes the layout)."""
        return QPoint(round(float(self._win.property("orbCenterX"))), round(float(self._win.property("orbCenterY"))))

    def _clamp(self, pos: QPoint, size: QSize) -> QPoint:
        probe = pos + QPoint(size.width() // 2, size.height() // 2)
        screen = QGuiApplication.screenAt(probe) or self._win.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(pos.x(), area.left()), area.left() + area.width() - size.width())
        y = min(max(pos.y(), area.top()), area.top() + area.height() - size.height())
        return QPoint(x, y)

    def _default_orb_pos(self) -> QPoint:
        area = QGuiApplication.primaryScreen().availableGeometry()
        orb = self._orb()
        return QPoint(area.right() - orb - EDGE_GAP, area.bottom() - orb - EDGE_GAP)

    def _saved_orb_pos(self) -> QPoint | None:
        s = self._settings
        if s.orb_x is None or s.orb_y is None:
            return None
        orb = self._orb()
        center = QPoint(s.orb_x + orb // 2, s.orb_y + orb // 2)
        if not any(scr.availableGeometry().contains(center) for scr in QGuiApplication.screens()):
            return None
        return QPoint(s.orb_x, s.orb_y)

    # --- actions ------------------------------------------------------------

    def show(self) -> None:
        orb = self._orb()
        pos = self._saved_orb_pos() or self._default_orb_pos()
        self._win.setGeometry(QRect(self._clamp(pos, QSize(orb, orb)), QSize(orb, orb)))
        self._win.show()
        self._win.requestActivate()

    def move_by(self, dx: float, dy: float) -> None:
        size = self._win.size()
        self._win.setPosition(self._clamp(self._win.position() + QPoint(round(dx), round(dy)), size))

    def _on_expanded(self) -> None:
        if not self._hud.state.expanded:
            return  # shrinking waits for the collapse animation (collapseDone)
        orb = self._orb()
        center = self._win.position() + QPoint(orb // 2, orb // 2)
        size = self._expanded_size()
        pos = self._clamp(center - self._orb_center_offset(), size)
        self._win.setGeometry(QRect(pos, size))
        self._win.requestActivate()

    def _on_collapsed(self) -> None:
        orb = self._orb()
        center = self._win.position() + self._orb_center_offset()
        size = QSize(orb, orb)
        pos = self._clamp(center - QPoint(orb // 2, orb // 2), size)
        self._win.setGeometry(QRect(pos, size))
        self._remember_orb()

    def _refit(self) -> None:
        if self._hud.state.expanded:
            size = self._expanded_size()
        else:
            orb = self._orb()
            size = QSize(orb, orb)
        if size != self._win.size():
            self._win.setGeometry(QRect(self._clamp(self._win.position(), size), size))

    def _on_moved(self) -> None:
        if not self._hud.state.expanded:
            self._save_timer.start()

    def _remember_orb(self) -> None:
        if self._hud.state.expanded:
            return
        pos = self._win.position()
        if (self._settings.orb_x, self._settings.orb_y) != (pos.x(), pos.y()):
            self._settings.orb_x, self._settings.orb_y = pos.x(), pos.y()
            self._save()
