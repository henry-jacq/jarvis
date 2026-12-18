"""Window geometry: the orb stays put while the window grows and shrinks around it."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication

from jarvis.kernel.events import InputEvent, InputKind, InputSource
from jarvis.desktop.ui.window import WindowController

S = InputSource.MOCK


@pytest.fixture
def small_theme(themes_dir: Path) -> Path:
    """The offscreen screen is 800x600, so use a panel that fits on it."""
    path = themes_dir / "holodesk-blue.toml"
    text = path.read_text(encoding="utf-8")
    text = text.replace("orb          = 132", "orb          = 100")
    text = text.replace("panel_width  = 980", "panel_width  = 560")
    text = text.replace("panel_height = 620", "panel_height = 380")
    path.write_text(text, encoding="utf-8")
    return themes_dir


def controller(stack, saves: list[bool]) -> WindowController:  # noqa: ANN001
    return WindowController(stack.window, stack.hud, stack.theme, stack.settings, save=lambda: saves.append(True))


def orb_center(stack) -> QPoint:  # noqa: ANN001
    """Screen position of the orb's centre in the current layout."""
    win = stack.window
    if stack.hud.property("expanded"):
        return win.position() + QPoint(round(win.property("orbCenterX")), round(win.property("orbCenterY")))
    orb = stack.theme.theme.size.orb
    return win.position() + QPoint(orb // 2, orb // 2)


async def test_expand_and_collapse_keep_the_orb_in_place(make_stack, small_theme) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=small_theme)
    saves: list[bool] = []
    ctl = controller(stack, saves)
    orb = stack.theme.theme.size.orb
    stack.window.setGeometry(QRect(150, 120, orb, orb))
    start = orb_center(stack)

    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    t = stack.theme.theme
    assert stack.window.width() == t.size.panel_width + 2 * t.glow.margin
    assert orb_center(stack) == start

    await stack.bus.publish(InputEvent(kind=InputKind.DISMISS, source=S))
    stack.hud.collapseFinished()  # QML calls this when its animation ends
    assert (stack.window.width(), stack.window.height()) == (orb, orb)
    assert orb_center(stack) == start
    assert (stack.settings.orb_x, stack.settings.orb_y) == (150, 120)
    assert saves
    del ctl


async def test_expanding_near_the_edge_stays_on_screen(make_stack, small_theme) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=small_theme)
    ctl = controller(stack, [])
    area = QGuiApplication.primaryScreen().availableGeometry()
    orb = stack.theme.theme.size.orb
    stack.window.setGeometry(QRect(area.right() - orb, area.bottom() - orb, orb, orb))

    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))

    geo = stack.window.geometry()
    assert area.contains(geo), (geo, area)
    del ctl


async def test_zoom_resizes_the_open_window(make_stack, small_theme) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=small_theme)
    ctl = controller(stack, [])
    orb = stack.theme.theme.size.orb
    stack.window.setGeometry(QRect(10, 10, orb, orb))
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    width = stack.window.width()

    await stack.bus.publish(InputEvent(kind=InputKind.ZOOM, source=S, value=-2))

    assert stack.window.width() < width
    del ctl


async def test_move_requests_are_clamped_to_the_screen(make_stack, small_theme) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=small_theme)
    ctl = controller(stack, [])
    orb = stack.theme.theme.size.orb
    stack.window.setGeometry(QRect(100, 100, orb, orb))

    await stack.bus.publish(InputEvent(kind=InputKind.MOVE, source=S, dx=24, dy=-24))
    assert stack.window.position() == QPoint(124, 76)

    await stack.bus.publish(InputEvent(kind=InputKind.MOVE, source=S, dx=-10_000, dy=-10_000))
    area = QGuiApplication.primaryScreen().availableGeometry()
    assert stack.window.position() == area.topLeft()
    del ctl


async def test_saved_orb_position_is_used_only_if_on_a_screen(make_stack, small_theme) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=small_theme)
    ctl = controller(stack, [])
    stack.settings.orb_x, stack.settings.orb_y = 40, 50
    assert ctl._saved_orb_pos() == QPoint(40, 50)
    stack.settings.orb_x, stack.settings.orb_y = 50_000, 50_000
    assert ctl._saved_orb_pos() is None
