"""Audio level for the HUD waveform: the microphone (opt-in) or a synthetic signal.

Only a 0..1 level leaves this module. Audio is never stored or sent anywhere,
and the microphone stays closed unless the user turns it on.
"""

from __future__ import annotations

import array
import logging
import math
import struct
import time

from PySide6.QtCore import QObject, QTimer

from holodesk.core.bus import EventBus
from holodesk.core.events import AudioLevel, Notice, NoticeLevel, UiStateChanged

log = logging.getLogger(__name__)

FLOOR_DB = -60.0


def rms_level(pcm: bytes, sample_format: str = "int16") -> float:
    """Loudness of a PCM chunk mapped from -60..0 dBFS onto 0..1."""
    if sample_format == "float32":
        n = len(pcm) // 4
        samples = struct.unpack(f"<{n}f", pcm[: n * 4]) if n else ()
        scale = 1.0
    else:
        n = len(pcm) // 2
        buf = array.array("h")
        buf.frombytes(pcm[: n * 2])
        samples = buf
        scale = 32768.0
    if n == 0:
        return 0.0
    rms = math.sqrt(sum(float(s) * float(s) for s in samples) / n) / scale
    if rms <= 1e-6:
        return 0.0
    db = 20.0 * math.log10(rms)
    return min(1.0, max(0.0, (db - FLOOR_DB) / -FLOOR_DB))


def fake_level(t: float, listening: bool) -> float:
    """Deterministic speech-like level: slow breathing when idle, syllable bursts when listening."""
    breath = 0.10 + 0.05 * math.sin(t * 1.3) + 0.03 * math.sin(t * 3.1 + 1.0)
    if not listening:
        return min(1.0, max(0.0, breath))
    syllables = 0.5 + 0.5 * math.sin(t * 9.0) * math.sin(t * 2.3 + 0.7)
    words = 0.5 + 0.5 * math.sin(t * 0.9 + 2.0)
    jitter = 0.08 * math.sin(t * 37.0) * math.sin(t * 23.0)
    return min(1.0, max(0.0, 0.15 + 0.75 * syllables * words + jitter))


class LevelMeter(QObject):
    """Publishes ``AudioLevel`` events about 30 times a second."""

    def __init__(self, bus: EventBus, rate_hz: int = 30, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._source = "fake"
        self._listening = False
        self._mic_level = 0.0
        self._smoothed = 0.0
        self._t0 = time.perf_counter()
        self._audio_in = None
        self._io = None
        self._sample_format = "int16"
        self._timer = QTimer(self)
        self._timer.setInterval(round(1000 / rate_hz))
        self._timer.timeout.connect(self._tick)
        bus.subscribe(UiStateChanged, self._on_ui_state)

    @property
    def source(self) -> str:
        return self._source

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._close_mic()

    def set_source(self, source: str) -> str:
        """Switch between "mic" and "fake"; returns the source actually in use."""
        if source == "mic":
            if self._source == "mic" or self._open_mic():
                self._source = "mic"
                return self._source
            self._notify("No usable microphone found; showing a synthetic waveform.", NoticeLevel.WARNING)
        self._close_mic()
        self._source = "fake"
        return self._source

    def _on_ui_state(self, event: UiStateChanged) -> None:
        self._listening = event.listening

    def _open_mic(self) -> bool:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(16_000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        if fmt.sampleFormat() == QAudioFormat.SampleFormat.Float:
            self._sample_format = "float32"
        elif fmt.sampleFormat() == QAudioFormat.SampleFormat.Int16:
            self._sample_format = "int16"
        else:
            log.warning("Unsupported microphone sample format %s", fmt.sampleFormat())
            return False
        self._audio_in = QAudioSource(device, fmt, self)
        self._io = self._audio_in.start()
        if self._io is None:
            self._close_mic()
            return False
        self._io.readyRead.connect(self._on_audio)
        log.info("Microphone level meter on (%s)", device.description())
        return True

    def _close_mic(self) -> None:
        if self._audio_in is not None:
            self._audio_in.stop()
            self._audio_in.deleteLater()
        self._audio_in = None
        self._io = None
        self._mic_level = 0.0

    def _on_audio(self) -> None:
        if self._io is None:
            return
        data = bytes(self._io.readAll().data())
        if data:
            self._mic_level = rms_level(data, self._sample_format)

    def _tick(self) -> None:
        if self._source == "mic":
            target = self._mic_level
        else:
            target = fake_level(time.perf_counter() - self._t0, self._listening)
        rate = 0.6 if target > self._smoothed else 0.22  # fast attack, slower release
        self._smoothed += (target - self._smoothed) * rate
        level = min(1.0, max(0.0, self._smoothed))
        self._bus.emit(AudioLevel(level=round(level, 4), live=self._source == "mic"))

    def _notify(self, text: str, level: NoticeLevel) -> None:
        try:
            self._bus.emit(Notice(text=text, level=level))
        except RuntimeError:  # no running loop (e.g. during shutdown)
            log.info(text)

