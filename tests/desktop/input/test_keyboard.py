import pytest
from PySide6.QtCore import Qt

from jarvis.kernel.events import PANELS, Command, CommandEvent, InputEvent, InputKind, InputSource
from jarvis.desktop.input.keyboard import MOVE_STEP, map_key

K = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier.value
SHIFT = Qt.KeyboardModifier.ShiftModifier.value
ALT = Qt.KeyboardModifier.AltModifier.value


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        (K.Key_Space, InputKind.WAKE),
        (K.Key_Escape, InputKind.DISMISS),
        (K.Key_Return, InputKind.SELECT),
        (K.Key_Enter, InputKind.SELECT),
        (K.Key_Right, InputKind.NEXT_PANEL),
        (K.Key_Tab, InputKind.NEXT_PANEL),
        (K.Key_Left, InputKind.PREV_PANEL),
        (K.Key_Backtab, InputKind.PREV_PANEL),
        (K.Key_Down, InputKind.FOCUS_NEXT),
        (K.Key_Up, InputKind.FOCUS_PREV),
    ],
)
def test_keys_map_to_the_shared_input_vocabulary(key: Qt.Key, kind: InputKind) -> None:
    event = map_key(key.value, 0)
    assert isinstance(event, InputEvent)
    assert event.kind is kind
    assert event.source is InputSource.KEYBOARD


def test_number_keys_jump_to_panels() -> None:
    for i, panel in enumerate(PANELS):
        event = map_key(K.Key_1.value + i, 0)
        assert isinstance(event, InputEvent)
        assert (event.kind, event.target) == (InputKind.SHOW_PANEL, panel)


def test_ctrl_arrows_move_the_window() -> None:
    event = map_key(K.Key_Left.value, CTRL)
    assert isinstance(event, InputEvent)
    assert (event.kind, event.dx, event.dy) == (InputKind.MOVE, -MOVE_STEP, 0.0)
    event = map_key(K.Key_Down.value, CTRL)
    assert isinstance(event, InputEvent)
    assert (event.dx, event.dy) == (0.0, MOVE_STEP)


@pytest.mark.parametrize(("key", "mods", "steps"), [(K.Key_Plus, 0, 1), (K.Key_Equal, CTRL, 1), (K.Key_Minus, 0, -1)])
def test_zoom_keys(key: Qt.Key, mods: int, steps: int) -> None:
    event = map_key(key.value, mods)
    assert isinstance(event, InputEvent)
    assert (event.kind, event.value) == (InputKind.ZOOM, steps)


@pytest.mark.parametrize(
    ("key", "mods", "command"),
    [
        (K.Key_P, 0, Command.TOGGLE_PIN),
        (K.Key_F3, 0, Command.TOGGLE_FPS),
        (K.Key_M, 0, Command.TOGGLE_MIC),
        (K.Key_O, 0, Command.TOGGLE_OPAQUE),
        (K.Key_T, 0, Command.CYCLE_THEME),
        (K.Key_J, 0, Command.MOCK_JOB),
        (K.Key_N, 0, Command.MOCK_NOTICE),
        (K.Key_C, 0, Command.MOCK_CONNECTOR),
        (K.Key_Q, CTRL, Command.QUIT),
    ],
)
def test_command_keys(key: Qt.Key, mods: int, command: Command) -> None:
    event = map_key(key.value, mods)
    assert isinstance(event, CommandEvent)
    assert event.command is command


def test_holding_a_key_repeats_navigation_but_not_toggles() -> None:
    assert map_key(K.Key_Right.value, 0, auto_repeat=True) is not None
    assert map_key(K.Key_Left.value, CTRL, auto_repeat=True) is not None
    for key in (K.Key_Space, K.Key_Escape, K.Key_Return, K.Key_P, K.Key_J, K.Key_1):
        assert map_key(key.value, 0, auto_repeat=True) is None
    assert map_key(K.Key_Q.value, CTRL, auto_repeat=True) is None


def test_unknown_keys_and_other_apps_shortcuts_are_left_alone() -> None:
    assert map_key(K.Key_Z.value, 0) is None
    assert map_key(K.Key_C.value, CTRL) is None  # Ctrl+C is not ours
    assert map_key(K.Key_Space.value, ALT) is None
    assert map_key(K.Key_Tab.value, ALT) is None


def test_shift_does_not_block_mapping() -> None:
    event = map_key(K.Key_Backtab.value, SHIFT)
    assert isinstance(event, InputEvent)
    assert event.kind is InputKind.PREV_PANEL


def test_ctrl_space_opens_the_command_box_and_plain_space_still_wakes() -> None:
    ctrl = Qt.KeyboardModifier.ControlModifier.value
    event = map_key(Qt.Key.Key_Space.value, ctrl)
    assert isinstance(event, CommandEvent) and event.command is Command.OPEN_COMMAND_BOX
    assert map_key(Qt.Key.Key_Space.value, ctrl, auto_repeat=True) is None
    assert map_key(Qt.Key.Key_Space.value, 0).kind is InputKind.WAKE
    assert map_key(Qt.Key.Key_5.value, 0).target == "usage"
