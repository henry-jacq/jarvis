"""Turns gesture input on and off for the app, creating the source only when first needed.

`jarvis.desktop.gesture.source` (and through it the capture code) is imported only
when gestures are switched on, so a HUD with gestures off loads no gesture code at all.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from jarvis.kernel.bus import EventBus

log = logging.getLogger(__name__)


def _default_factory(bus: EventBus) -> Any:
    from jarvis.desktop.gesture.source import make_gesture_source

    return make_gesture_source(bus)


class GestureController:
    def __init__(self, bus: EventBus, factory: Callable[[EventBus], Any] = _default_factory) -> None:
        self._bus = bus
        self._factory = factory
        self._source: Any = None
        self._hooks: list[Callable[[Any], None]] = []

    @property
    def source(self) -> Any:
        return self._source

    def on_source(self, hook: Callable[[Any], None]) -> None:
        """Call `hook(source)` once the source exists (now, if it already does)."""
        self._hooks.append(hook)
        if self._source is not None:
            hook(self._source)

    @property
    def enabled(self) -> bool:
        return self._source is not None and self._source.running

    def set_enabled(self, enabled: bool) -> bool:
        """Start or stop the camera; returns whether gestures are now on."""
        if not enabled:
            self.stop()
            return False
        try:
            if self._source is None:
                self._source = self._factory(self._bus)
                for hook in self._hooks:
                    hook(self._source)
            self._source.start()
        except Exception:
            log.exception("Could not start gesture input")
            return False
        return self._source.running

    def stop(self) -> None:
        if self._source is not None:
            self._source.stop()
