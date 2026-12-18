import pytest

from jarvis.kernel.events import PANELS, InputEvent, InputKind, InputSource
from jarvis.desktop.ui.state import ZOOM_MAX, ZOOM_MIN, Effect, HudState, reduce


def ev(kind: InputKind, **kw: object) -> InputEvent:
    return InputEvent(kind=kind, source=InputSource.GESTURE, **kw)  # type: ignore[arg-type]


OPEN = HudState(expanded=True)


def test_wake_opens_and_listens() -> None:
    state, effect = reduce(HudState(), ev(InputKind.WAKE))
    assert state.expanded and state.listening
    assert effect == Effect()


def test_dismiss_stops_listening_first_then_collapses() -> None:
    state = HudState(expanded=True, listening=True)
    state, _ = reduce(state, ev(InputKind.DISMISS))
    assert state.expanded and not state.listening
    state, _ = reduce(state, ev(InputKind.DISMISS))
    assert not state.expanded
    again, _ = reduce(state, ev(InputKind.DISMISS))
    assert again == state


def test_select_opens_a_collapsed_orb_without_listening() -> None:
    state, effect = reduce(HudState(), ev(InputKind.SELECT))
    assert state.expanded and not state.listening
    assert not effect.select


def test_select_on_an_open_panel_is_an_effect() -> None:
    state, effect = reduce(OPEN, ev(InputKind.SELECT))
    assert state == OPEN
    assert effect.select


def test_panels_cycle_and_wrap_both_ways() -> None:
    state = OPEN
    visited = []
    for _ in PANELS:
        state, _ = reduce(state, ev(InputKind.NEXT_PANEL))
        visited.append(state.panel)
    assert visited == [*PANELS[1:], PANELS[0]]

    state, _ = reduce(OPEN, ev(InputKind.PREV_PANEL))
    assert state.panel == PANELS[-1]


def test_swipes_are_ignored_while_collapsed() -> None:
    for kind in (InputKind.NEXT_PANEL, InputKind.PREV_PANEL, InputKind.FOCUS_NEXT, InputKind.ZOOM):
        state, effect = reduce(HudState(), ev(kind, value=1))
        assert state == HudState()
        assert effect == Effect()


def test_show_panel_opens_that_panel() -> None:
    state, _ = reduce(HudState(), ev(InputKind.SHOW_PANEL, target="connectors"))
    assert state.expanded and state.panel == "connectors"


def test_show_panel_ignores_unknown_panels() -> None:
    state, _ = reduce(OPEN, ev(InputKind.SHOW_PANEL, target="nope"))
    assert state == OPEN


def test_focus_moves_the_highlight() -> None:
    assert reduce(OPEN, ev(InputKind.FOCUS_NEXT))[1].focus == 1
    assert reduce(OPEN, ev(InputKind.FOCUS_PREV))[1].focus == -1


def test_move_works_open_or_collapsed() -> None:
    for state in (HudState(), OPEN):
        _, effect = reduce(state, ev(InputKind.MOVE, dx=10, dy=-5))
        assert effect.move == (10, -5)


@pytest.mark.parametrize(("steps", "expected"), [(1, 1.05), (-2, 0.9), (50, ZOOM_MAX), (-50, ZOOM_MIN)])
def test_zoom_steps_and_clamps(steps: int, expected: float) -> None:
    state, _ = reduce(OPEN, ev(InputKind.ZOOM, value=steps))
    assert state.zoom == pytest.approx(expected)
