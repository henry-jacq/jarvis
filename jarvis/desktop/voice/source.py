"""Voice source: reads the voice process's queue on the GUI loop and publishes events.

A wake word becomes the shared `InputEvent(kind=WAKE, source=VOICE)`, the same event the
palm and the hotkey produce; a transcript becomes `VoiceTranscript`, which the HUD sends to
the assistant like typed text. The queue is polled with a QTimer (non-blocking), so nothing
here waits on the child process.
"""

from __future__ import annotations

import logging
import queue as queue_mod
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer

from jarvis.desktop.voice.events import VoiceLevel, VoiceState, VoiceStatus, VoiceTranscript
from jarvis.desktop.voice.process import LevelMsg, StatusMsg, TranscriptMsg, VoiceProcess, VoiceSettings, WakeMsg
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import InputEvent, InputKind, InputSource, Notice, NoticeLevel

log = logging.getLogger(__name__)

POLL_MS = 30

#: Voice states worth a one-line notice.
_STATUS_NOTICES: dict[VoiceState, tuple[str, NoticeLevel]] = {
    VoiceState.LISTENING: ("Voice on. Say \"hey Jarvis\"; audio stays on this machine.", NoticeLevel.INFO),
    VoiceState.MODELS_MISSING: (
        "Voice models aren't installed: run `jarvis desktop --get-voice-models`. Keyboard still works.",
        NoticeLevel.WARNING,
    ),
    VoiceState.NO_MIC: ("No usable microphone; voice is off. Keyboard still works.", NoticeLevel.WARNING),
    VoiceState.ERROR: ("Voice stopped.", NoticeLevel.ERROR),
}


class ProcessControl(Protocol):
    queue: Any

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def is_alive(self) -> bool: ...


class VoiceSource(QObject):
    def __init__(self, bus: EventBus, process: ProcessControl, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._process = process
        self._state = VoiceState.OFF
        self._announced_listening = False
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.poll)

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def start(self) -> None:
        if self.running:
            return
        self._announced_listening = False
        try:
            self._process.start()
        except Exception as exc:
            log.exception("Could not start the voice process")
            self._report(VoiceState.ERROR, str(exc))
            return
        self._report(VoiceState.STARTING)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        try:
            self._process.stop()
        except Exception:
            log.exception("Could not stop the voice process")
        if self._state is not VoiceState.OFF:
            self._report(VoiceState.OFF)

    def poll(self) -> None:
        try:
            for _ in range(32):  # bounded per tick
                try:
                    message = self._process.queue.get_nowait()
                except queue_mod.Empty:
                    break
                self._handle(message)
            if self.running and self._state in (VoiceState.LISTENING, VoiceState.RECORDING) \
                    and not self._process.is_alive():
                self._timer.stop()
                self._report(VoiceState.ERROR, "The voice process exited.")
        except Exception as exc:  # never let a bad message kill the timer
            log.exception("Voice poll failed")
            self._report(VoiceState.ERROR, str(exc))

    def _handle(self, message: object) -> None:
        match message:
            case WakeMsg():
                self._bus.emit(InputEvent(kind=InputKind.WAKE, source=InputSource.VOICE))
            case LevelMsg(level):
                self._bus.emit(VoiceLevel(level=min(1.0, max(0.0, level)), kind="mic"))
            case TranscriptMsg(text, audio_s, took):
                log.info("Heard %.1f s of speech, transcribed in %d ms", audio_s, took)
                self._bus.emit(VoiceTranscript(text=text, audio_s=audio_s, transcribe_ms=took))
            case StatusMsg(state, detail):
                state = VoiceState(state)
                if state is VoiceState.OFF and not self.running:
                    return
                if state is not VoiceState.OFF and state not in (VoiceState.STARTING, VoiceState.LISTENING,
                                                                 VoiceState.RECORDING, VoiceState.TRANSCRIBING):
                    self._timer.stop()  # a terminal problem: the child has returned
                self._report(state, detail)

    def _report(self, state: VoiceState, detail: str = "") -> None:
        changed = state is not self._state
        self._state = state
        self._bus.emit(VoiceStatus(state=state, detail=detail))
        if not changed:
            return
        notice = _STATUS_NOTICES.get(state)
        if state is VoiceState.LISTENING:
            if self._announced_listening:
                return
            self._announced_listening = True
        if notice is not None:
            text, level = notice
            if state is VoiceState.ERROR and detail:
                text = f"{text} {detail}"
            self._bus.emit(Notice(text=text, level=level))


def make_voice_source(bus: EventBus, parent: QObject | None = None) -> VoiceSource:
    from jarvis.desktop.voice.models import models_dir

    return VoiceSource(bus, VoiceProcess(VoiceSettings(models_dir=models_dir())), parent)
