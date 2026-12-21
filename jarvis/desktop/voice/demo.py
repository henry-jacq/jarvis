"""A scripted voice turn for `--demo`: no microphone, no models.

Turning voice on (V) plays one turn: listening, the wake word, a second of fake speech
levels, transcribing, then a transcript labelled plainly as demo text, which goes to the
(mock) assistant like any voice request. Each later V press that turns voice on plays it again.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QObject, QTimer

from jarvis.desktop.voice.events import VoiceLevel, VoiceState, VoiceStatus, VoiceTranscript
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import InputEvent, InputKind, InputSource, Notice

DEMO_TRANSCRIPT = "Demo voice: show me the jobs panel"
TICK_MS = 40
#: Ticks spent in each step: listening, recording, transcribing.
_LISTEN, _RECORD, _TRANSCRIBE = 20, 30, 10


class DemoVoiceSource(QObject):
    def __init__(self, bus: EventBus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._state = VoiceState.OFF
        self._tick = 0
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._step)
        self._on = False

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def running(self) -> bool:
        return self._on

    def start(self) -> None:
        self._on = True
        self._tick = 0
        self._report(VoiceState.LISTENING)
        self._bus.emit(Notice(text="Demo voice: no microphone; playing a scripted voice turn."))
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        if self._on:
            self._on = False
            self._report(VoiceState.OFF)

    def _step(self) -> None:
        self._tick += 1
        t = self._tick
        if t == _LISTEN:
            self._bus.emit(InputEvent(kind=InputKind.WAKE, source=InputSource.VOICE))
            self._report(VoiceState.RECORDING)
        elif _LISTEN < t < _LISTEN + _RECORD:
            level = 0.35 + 0.35 * abs(math.sin(t * 0.9)) * abs(math.sin(t * 0.23 + 0.5))
            self._bus.emit(VoiceLevel(level=round(level, 4), kind="mic"))
        elif t == _LISTEN + _RECORD:
            self._report(VoiceState.TRANSCRIBING)
        elif t >= _LISTEN + _RECORD + _TRANSCRIBE:
            self._timer.stop()
            self._bus.emit(VoiceTranscript(text=DEMO_TRANSCRIPT, audio_s=1.2, transcribe_ms=0))
            self._report(VoiceState.LISTENING)

    def _report(self, state: VoiceState) -> None:
        self._state = state
        self._bus.emit(VoiceStatus(state=state))


def make_demo_voice_source(bus: EventBus) -> DemoVoiceSource:
    return DemoVoiceSource(bus)
