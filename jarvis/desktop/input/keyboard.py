"""Keyboard input: maps key presses to the same events gestures and voice produce.

Phase 1 handles keys while the HUD window has focus; global hotkeys come later
and will reuse this mapping.
"""

from __future__ import annotations

from PySide6.QtCore import Qt

from jarvis.kernel.events import (
    PANELS,
    Command,
    CommandEvent,
    Event,
    InputEvent,
    InputKind,
    InputSource,
)

MOVE_STEP = 24.0

_K = Qt.Key
_CTRL = Qt.KeyboardModifier.ControlModifier.value
_ALT = Qt.KeyboardModifier.AltModifier.value
_META = Qt.KeyboardModifier.MetaModifier.value

_INPUT: dict[int, InputKind] = {
    _K.Key_Space.value: InputKind.WAKE,
    _K.Key_Escape.value: InputKind.DISMISS,
    _K.Key_Return.value: InputKind.SELECT,
    _K.Key_Enter.value: InputKind.SELECT,
    _K.Key_Right.value: InputKind.NEXT_PANEL,
    _K.Key_Tab.value: InputKind.NEXT_PANEL,
    _K.Key_Left.value: InputKind.PREV_PANEL,
    _K.Key_Backtab.value: InputKind.PREV_PANEL,
    _K.Key_Down.value: InputKind.FOCUS_NEXT,
    _K.Key_Up.value: InputKind.FOCUS_PREV,
}

_COMMANDS: dict[int, Command] = {
    _K.Key_P.value: Command.TOGGLE_PIN,
    _K.Key_F3.value: Command.TOGGLE_FPS,
    _K.Key_M.value: Command.TOGGLE_MIC,
    _K.Key_G.value: Command.TOGGLE_CAMERA,
    _K.Key_V.value: Command.TOGGLE_VOICE,
    _K.Key_O.value: Command.TOGGLE_OPAQUE,
    _K.Key_T.value: Command.CYCLE_THEME,
    _K.Key_J.value: Command.MOCK_JOB,
    _K.Key_N.value: Command.MOCK_NOTICE,
    _K.Key_C.value: Command.MOCK_CONNECTOR,
}

_ZOOM: dict[int, float] = {
    _K.Key_Plus.value: 1.0,
    _K.Key_Equal.value: 1.0,
    _K.Key_Minus.value: -1.0,
    _K.Key_Underscore.value: -1.0,
}

_ARROWS: dict[int, tuple[float, float]] = {
    _K.Key_Left.value: (-MOVE_STEP, 0.0),
    _K.Key_Right.value: (MOVE_STEP, 0.0),
    _K.Key_Up.value: (0.0, -MOVE_STEP),
    _K.Key_Down.value: (0.0, MOVE_STEP),
}

_PANEL_KEYS: dict[int, str] = {_K.Key_1.value + i: panel for i, panel in enumerate(PANELS)}

#: Holding a key repeats only these; toggles and wake/select fire once per press.
_REPEATABLE = {
    InputKind.NEXT_PANEL,
    InputKind.PREV_PANEL,
    InputKind.FOCUS_NEXT,
    InputKind.FOCUS_PREV,
    InputKind.MOVE,
    InputKind.ZOOM,
}

KEY_HELP: tuple[tuple[str, str], ...] = (
    ("Space", "Wake / listen"),
    ("Ctrl + Space", "Ask Jarvis (or just start typing)"),
    ("Esc", "Stop listening, then collapse"),
    ("← →  Tab", "Switch panel"),
    ("1 – 5", "Jump to panel"),
    ("↑ ↓", "Move highlight"),
    ("Enter", "Select"),
    ("Ctrl + arrows", "Move window"),
    ("+  −", "Zoom"),
    ("P", "Pin on top"),
    ("T", "Next theme"),
    ("M", "Microphone off (also stops voice)"),
    ("V", "Voice: say \"hey Jarvis\""),
    ("G", "Gesture camera"),
    ("O", "Opaque panel"),
    ("F3", "Frame-rate meter"),
    ("J  N  C", "Mock job, notice, connector"),
    ("Ctrl + Q", "Quit"),
)


def map_key(key: int, modifiers: int, auto_repeat: bool = False) -> Event | None:
    """Translate one key press into a bus event, or None if the key is not ours."""
    ctrl = bool(modifiers & _CTRL)
    if modifiers & (_ALT | _META):
        return None

    if ctrl:
        if key == _K.Key_Q.value and not auto_repeat:
            return CommandEvent(command=Command.QUIT, source=InputSource.KEYBOARD)
        if key == _K.Key_Space.value:
            return None if auto_repeat else CommandEvent(command=Command.OPEN_COMMAND_BOX, source=InputSource.KEYBOARD)
        if key in _ARROWS:
            dx, dy = _ARROWS[key]
            return InputEvent(kind=InputKind.MOVE, source=InputSource.KEYBOARD, dx=dx, dy=dy)
        if key in _ZOOM:
            return InputEvent(kind=InputKind.ZOOM, source=InputSource.KEYBOARD, value=_ZOOM[key])
        return None

    if key in _ZOOM:
        return InputEvent(kind=InputKind.ZOOM, source=InputSource.KEYBOARD, value=_ZOOM[key])
    if key in _PANEL_KEYS:
        if auto_repeat:
            return None
        return InputEvent(kind=InputKind.SHOW_PANEL, source=InputSource.KEYBOARD, target=_PANEL_KEYS[key])
    if key in _INPUT:
        kind = _INPUT[key]
        if auto_repeat and kind not in _REPEATABLE:
            return None
        return InputEvent(kind=kind, source=InputSource.KEYBOARD)
    if key in _COMMANDS:
        if auto_repeat:
            return None
        return CommandEvent(command=_COMMANDS[key], source=InputSource.KEYBOARD)
    return None
