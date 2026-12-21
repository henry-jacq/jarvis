"""The HUD's handle on Jarvis's voice: a Speaker, created on first use, plus its waveform.

The worker thread never touches Qt or the bus: a QTimer on the GUI thread reads the
speaker's level while it talks and publishes `VoiceLevel(kind="speech")`, and reports a
failure to load or play the voice once, as a notice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer

from jarvis.desktop.voice.events import VoiceLevel
from jarvis.desktop.voice.speech import OutputDevice, Speaker, Synthesizer
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import Notice, NoticeLevel

log = logging.getLogger(__name__)

LEVEL_MS = 33


class SpeechControl(QObject):
    def __init__(self, bus: EventBus, synthesizer: Callable[[], Synthesizer], output: Callable[[], OutputDevice],
                 available: Callable[[], str | None] = lambda: None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._make_synth = synthesizer
        self._make_output = output
        self._available = available
        self._speaker: Speaker | None = None
        self._was_speaking = False
        self._reported_error: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(LEVEL_MS)
        self._timer.timeout.connect(self._tick)

    @property
    def speaker(self) -> Speaker | None:
        return self._speaker

    @property
    def speaking(self) -> bool:
        return self._speaker is not None and self._speaker.speaking

    def _ready(self) -> Speaker | None:
        if self._speaker is None:
            problem = self._available()
            if problem:
                self._report(problem)
                return None
            self._speaker = Speaker(self._make_synth, self._make_output())
        self._timer.start()
        return self._speaker

    def say(self, text: str) -> None:
        speaker = self._ready()
        if speaker is not None:
            speaker.say(text)

    def stream(self, key: str, text: str, final: bool) -> None:
        speaker = self._ready()
        if speaker is not None:
            speaker.stream(key, text, final)

    def stop(self) -> None:
        if self._speaker is not None:
            self._speaker.stop()

    def close(self) -> None:
        self._timer.stop()
        if self._speaker is not None:
            self._speaker.close()
            self._speaker = None

    def _tick(self) -> None:
        speaker = self._speaker
        if speaker is None:
            return
        if speaker.error:
            self._report(f"Jarvis's voice failed: {speaker.error}")
            speaker.error = None
        speaking = speaker.speaking
        if speaking or self._was_speaking:
            self._bus.emit(VoiceLevel(level=min(1.0, max(0.0, speaker.level if speaking else 0.0)), kind="speech"))
        self._was_speaking = speaking
        if not speaking:
            self._timer.stop()

    def _report(self, text: str) -> None:
        if text == self._reported_error:
            return
        self._reported_error = text
        self._bus.emit(Notice(text=text, level=NoticeLevel.WARNING))


def piper_speech(bus: EventBus, models_root: Any = None) -> SpeechControl:
    """The app's speech: the Piper voice from the models folder, played on the default speakers."""
    from jarvis.desktop.voice.models import VoiceModelPaths, missing, models_dir
    from jarvis.desktop.voice.speech import SoundDeviceOutput

    root = models_root or models_dir()

    def synth() -> Synthesizer:
        from jarvis.desktop.voice.engines import PiperSynthesizer

        return PiperSynthesizer(VoiceModelPaths(root).piper)

    def available() -> str | None:
        if missing(root, ("tts",)):
            return "Jarvis's voice isn't installed: run `jarvis desktop --get-voice-models`. Replies stay on screen."
        return None

    return SpeechControl(bus, synth, SoundDeviceOutput, available)


def demo_speech(bus: EventBus) -> SpeechControl:
    """`--demo`: speech-shaped levels on the waveform, and no sound at all."""
    from jarvis.desktop.voice.speech import DemoSynthesizer, SilentOutput

    return SpeechControl(bus, DemoSynthesizer, SilentOutput)
