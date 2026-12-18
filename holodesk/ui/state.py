"""HUD state and the pure reducer that applies input events to it.

No Qt here, so every transition is testable without a display.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from holodesk.core.events import PANELS, InputEvent, InputKind

ZOOM_MIN = 0.8
ZOOM_MAX = 1.3
ZOOM_STEP = 0.05


@dataclass(frozen=True)
class HudState:
    expanded: bool = False
    listening: bool = False
    panel: str = PANELS[0]
    zoom: float = 1.0

    @property
    def panel_index(self) -> int:
        return PANELS.index(self.panel)


@dataclass(frozen=True)
class Effect:
    """Side effects the HUD should perform; the reducer itself stays pure."""

    select: bool = False
    focus: int = 0
    move: tuple[float, float] | None = None


NO_EFFECT = Effect()


def reduce(state: HudState, event: InputEvent) -> tuple[HudState, Effect]:
    kind = event.kind
    if kind is InputKind.WAKE:
        return replace(state, expanded=True, listening=True), NO_EFFECT

    if kind is InputKind.DISMISS:
        if state.listening:
            return replace(state, listening=False), NO_EFFECT
        if state.expanded:
            return replace(state, expanded=False), NO_EFFECT
        return state, NO_EFFECT

    if kind is InputKind.SELECT:
        if not state.expanded:
            return replace(state, expanded=True), NO_EFFECT
        return state, Effect(select=True)

    if kind is InputKind.SHOW_PANEL:
        if event.target not in PANELS:
            return state, NO_EFFECT
        return replace(state, panel=event.target, expanded=True), NO_EFFECT

    if kind is InputKind.MOVE:
        return state, Effect(move=(event.dx, event.dy))

    # Everything below only applies while the panel is open.
    if not state.expanded:
        return state, NO_EFFECT

    if kind in (InputKind.NEXT_PANEL, InputKind.PREV_PANEL):
        step = 1 if kind is InputKind.NEXT_PANEL else -1
        panel = PANELS[(state.panel_index + step) % len(PANELS)]
        return replace(state, panel=panel), NO_EFFECT

    if kind in (InputKind.FOCUS_NEXT, InputKind.FOCUS_PREV):
        return state, Effect(focus=1 if kind is InputKind.FOCUS_NEXT else -1)

    if kind is InputKind.ZOOM:
        zoom = min(ZOOM_MAX, max(ZOOM_MIN, state.zoom + event.value * ZOOM_STEP))
        return replace(state, zoom=round(zoom, 3)), NO_EFFECT

    return state, NO_EFFECT
