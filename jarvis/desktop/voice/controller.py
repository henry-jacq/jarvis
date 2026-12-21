"""Turns voice input on and off for the app, creating the source only when first needed.

`jarvis.desktop.voice.source` (and through it the process code) is imported only when voice
is switched on, so a HUD with voice off loads no voice code. The factory is injectable:
`--demo` uses a scripted source that never opens the microphone.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from jarvis.kernel.bus import EventBus

log = logging.getLogger(__name__)


def _default_factory(bus: EventBus) -> Any:
    from jarvis.desktop.voice.source import make_voice_source

    return make_voice_source(bus)


class VoiceController:
    def __init__(self, bus: EventBus, factory: Callable[[EventBus], Any] = _default_factory) -> None:
        self._bus = bus
        self._factory = factory
        self._source: Any = None

    @property
    def source(self) -> Any:
        return self._source

    @property
    def enabled(self) -> bool:
        return self._source is not None and self._source.running

    def set_enabled(self, enabled: bool) -> bool:
        """Start or stop voice; returns whether it is now on (it may still report a problem)."""
        if not enabled:
            self.stop()
            return False
        try:
            if self._source is None:
                self._source = self._factory(self._bus)
            self._source.start()
        except Exception:
            log.exception("Could not start voice input")
            return False
        return self._source.running

    def stop(self) -> None:
        if self._source is not None:
            self._source.stop()
