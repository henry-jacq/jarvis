"""The real Main.qml, loaded offscreen and driven through every panel."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtQuick import QQuickItem

import jarvis.desktop
from jarvis.kernel.events import PANELS, Command, CommandEvent, InputEvent, InputKind, InputSource

QML_DIR = Path(jarvis.desktop.__file__).resolve().parent / "ui" / "qml"

S = InputSource.MOCK


async def test_main_qml_loads_without_warnings(make_stack) -> None:  # noqa: ANN001
    stack = make_stack()
    assert stack.window.property("orbCenterX") > 0
    assert stack.warnings == []


async def test_the_hud_is_branded_jarvis(make_stack) -> None:  # noqa: ANN001
    stack = make_stack()
    assert stack.window.title() == "Jarvis"
    assert stack.window.findChild(QQuickItem, "title").property("text") == "JARVIS"
    assert stack.window.findChild(QQuickItem, "subtitle").property("text") == "HOLODESK"


async def test_every_panel_and_transition_runs_clean(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    await stack.mock.seed()
    script = [
        InputEvent(kind=InputKind.WAKE, source=S),
        CommandEvent(command=Command.MOCK_JOB, source=S),
        *[InputEvent(kind=InputKind.NEXT_PANEL, source=S) for _ in PANELS],
        InputEvent(kind=InputKind.FOCUS_NEXT, source=S),
        InputEvent(kind=InputKind.SELECT, source=S),
        InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="jobs"),
        InputEvent(kind=InputKind.SELECT, source=S),
        InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="connectors"),
        InputEvent(kind=InputKind.SELECT, source=S),
        InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="settings"),
        InputEvent(kind=InputKind.FOCUS_NEXT, source=S),
        InputEvent(kind=InputKind.SELECT, source=S),  # toggles the fps meter
        InputEvent(kind=InputKind.ZOOM, source=S, value=2),
        CommandEvent(command=Command.CYCLE_THEME, source=S),
        CommandEvent(command=Command.TOGGLE_OPAQUE, source=S),
    ]
    for event in script:
        await stack.bus.publish(event)
        await pump(0.03)
    await stack.bus.drain()
    await stack.mock.stop()

    assert stack.hud.property("panel") == "settings"
    assert stack.hud.property("showFps") is True
    assert stack.theme.theme_id == "jarvis-ember"
    assert stack.warnings == []


async def test_collapse_animation_reports_back(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    done: list[bool] = []
    stack.hud.collapseDone.connect(lambda: done.append(True))

    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    await pump(0.1)
    assert stack.window.property("open") is True
    await stack.bus.publish(InputEvent(kind=InputKind.DISMISS, source=S))
    for _ in range(60):
        await pump(0.05)
        if done:
            break

    assert done == [True]
    assert stack.window.property("open") is False


async def test_select_activates_the_highlighted_home_action(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    commands: list[CommandEvent] = []
    stack.bus.subscribe(CommandEvent, commands.append)

    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))  # open on Home
    await stack.bus.publish(InputEvent(kind=InputKind.FOCUS_NEXT, source=S))  # "Show a mock notice"
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    await stack.bus.drain()

    assert [c.command for c in commands] == [Command.MOCK_NOTICE]
    assert commands[0].source is InputSource.POINTER


async def test_theme_swap_restyles_bound_items(make_stack, themes_dir, pump) -> None:  # noqa: ANN001
    stack = make_stack(themes_dir=themes_dir)
    glass = stack.window.findChild(QQuickItem, "glass")
    assert glass is not None
    blue_border = glass.property("borderColor").name()
    assert stack.theme.use("jarvis-ember")
    await pump(0.02)
    assert glass.property("borderColor").name() != blue_border
    assert glass.property("borderColor").name().lower() == "#ff9f43"


async def test_key_presses_in_qml_reach_the_bus(make_stack) -> None:  # noqa: ANN001
    stack = make_stack()
    keys = stack.window.findChild(QQuickItem, "keys")
    assert keys is not None
    seen: list[InputEvent] = []
    stack.bus.subscribe(InputEvent, seen.append)

    for key in (Qt.Key.Key_Space, Qt.Key.Key_Right, Qt.Key.Key_Z):
        event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        QCoreApplication.sendEvent(keys, event)
    await stack.bus.drain()

    assert [e.kind for e in seen] == [InputKind.WAKE, InputKind.NEXT_PANEL]
    assert stack.hud.property("panel") == "jobs"


HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
NAMED = re.compile(r"""["'](white|black|red|green|blue|yellow|cyan|magenta|gray|grey|orange|purple|pink|navy)["']""")
RAW = re.compile(r"Qt\.(rgba|rgb|hsla|hsva|tint)\s*\(")


def test_qml_has_no_hard_coded_colours() -> None:
    offenders = []
    for path in sorted(QML_DIR.rglob("*")):
        if path.suffix not in {".qml", ".js"}:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("//", 1)[0]
            if HEX.search(code) or NAMED.search(code) or RAW.search(code):
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert offenders == [], "colours must come from Theme tokens:\n" + "\n".join(offenders)
