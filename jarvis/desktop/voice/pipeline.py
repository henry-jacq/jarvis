"""The voice pipeline: wake word, then record until the speech ends, then transcribe.

Pure logic, no audio devices: it is fed 80 ms frames of 16 kHz mono int16 audio and calls
three injected engines (a wake-word detector, a VAD and a transcriber), so it is tested with
fakes and WAV files. The voice process runs it on the live microphone.

States: LISTENING (only the wake-word model hears the mic) → RECORDING (after the wake word,
until the VAD hears the speech end, the maximum length passes, or no speech starts in time)
→ TRANSCRIBING → back to LISTENING.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

SAMPLE_RATE = 16_000
#: openWakeWord's native chunk: 1280 samples = 80 ms.
FRAME_SAMPLES = 1280
FRAME_S = FRAME_SAMPLES / SAMPLE_RATE


class WakeDetector(Protocol):
    def score(self, frame: np.ndarray) -> float:
        """Wake-word score 0..1 for one 80 ms int16 frame."""

    def reset(self) -> None: ...


class Vad(Protocol):
    def speech_prob(self, frame: np.ndarray) -> float:
        """Speech probability 0..1 for one 80 ms int16 frame."""

    def reset(self) -> None: ...


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray) -> str:
        """Text for float32 audio at 16 kHz in -1..1."""


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    wake_threshold: float = 0.5
    #: Frames in a row above the threshold that count as the wake word (1 = the first).
    wake_frames: int = 1
    #: Ignore the wake word this long after a turn (its own echo, Jarvis speaking it back).
    wake_cooldown_s: float = 1.5
    speech_threshold: float = 0.5
    #: After the wake word, give up if no speech starts within this time.
    no_speech_timeout_s: float = 5.0
    #: The speech has ended after this much silence.
    end_silence_s: float = 0.8
    #: Shorter speech is treated as noise (no transcript).
    min_speech_s: float = 0.3
    #: Recording stops here even if the speaker keeps talking.
    max_record_s: float = 12.0
    #: Audio kept from just before speech starts, so the first syllable isn't clipped.
    pre_roll_s: float = 0.3


@dataclass(frozen=True, slots=True)
class Wake:
    score: float


@dataclass(frozen=True, slots=True)
class RecordingStarted:
    pass


@dataclass(frozen=True, slots=True)
class Transcribing:
    audio_s: float


@dataclass(frozen=True, slots=True)
class Heard:
    text: str
    audio_s: float
    transcribe_ms: int


@dataclass(frozen=True, slots=True)
class Abandoned:
    """The turn ended without a transcript."""

    reason: str  # "no_speech", "too_short", "empty"


@dataclass(frozen=True, slots=True)
class Level:
    level: float


Output = Wake | RecordingStarted | Transcribing | Heard | Abandoned | Level

LISTENING, RECORDING = "listening", "recording"


def frame_level(frame: np.ndarray) -> float:
    """RMS loudness mapped from -60..0 dBFS onto 0..1 (as the HUD's level meter does)."""
    if frame.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(frame.astype(np.float32) / 32768.0))))
    if rms <= 1e-6:
        return 0.0
    return min(1.0, max(0.0, (20.0 * math.log10(rms) + 60.0) / 60.0))


@dataclass
class VoicePipeline:
    wake: WakeDetector
    vad: Vad
    stt: Transcriber
    config: PipelineConfig = field(default_factory=PipelineConfig)
    clock: Callable[[], float] = time.perf_counter

    state: str = LISTENING
    _wake_run: int = 0
    _cooldown_until: float = 0.0
    _frames: list[np.ndarray] = field(default_factory=list)
    _pre_roll: list[np.ndarray] = field(default_factory=list)
    _recorded_s: float = 0.0
    _speech_s: float = 0.0
    _silence_s: float = 0.0
    _heard_speech: bool = False

    def feed(self, frame: np.ndarray) -> list[Output]:
        """Process one 80 ms frame; returns what happened (often nothing)."""
        if self.state == LISTENING:
            return self._listen(frame)
        return self._record(frame)

    def reset(self) -> None:
        self.state = LISTENING
        self._wake_run = 0
        self._frames, self._pre_roll = [], []
        self.wake.reset()
        self.vad.reset()

    # --- listening for the wake word -----------------------------------------

    def _listen(self, frame: np.ndarray) -> list[Output]:
        score = float(self.wake.score(frame))
        if self.clock() < self._cooldown_until:
            self._wake_run = 0
            return []
        self._wake_run = self._wake_run + 1 if score >= self.config.wake_threshold else 0
        if self._wake_run < self.config.wake_frames:
            return []
        self._wake_run = 0
        self.state = RECORDING
        self._frames, self._pre_roll = [], []
        self._recorded_s = self._speech_s = self._silence_s = 0.0
        self._heard_speech = False
        self.vad.reset()
        return [Wake(score), RecordingStarted()]

    # --- recording the request -----------------------------------------------------

    def _record(self, frame: np.ndarray) -> list[Output]:
        cfg = self.config
        out: list[Output] = [Level(frame_level(frame))]
        self._recorded_s += FRAME_S
        speech = float(self.vad.speech_prob(frame)) >= cfg.speech_threshold
        if not self._heard_speech:
            if speech:
                self._heard_speech = True
                self._frames = [*self._pre_roll, frame]
                self._speech_s = FRAME_S
            else:
                self._pre_roll.append(frame)
                keep = max(1, round(cfg.pre_roll_s / FRAME_S))
                del self._pre_roll[:-keep]
                if self._recorded_s >= cfg.no_speech_timeout_s:
                    return [*out, *self._finish_without("no_speech")]
            return out
        self._frames.append(frame)
        if speech:
            self._speech_s += FRAME_S
            self._silence_s = 0.0
        else:
            self._silence_s += FRAME_S
        if self._silence_s >= cfg.end_silence_s or self._recorded_s >= cfg.max_record_s:
            return [*out, *self._transcribe()]
        return out

    def _transcribe(self) -> list[Output]:
        if self._speech_s < self.config.min_speech_s:
            return self._finish_without("too_short")
        audio = np.concatenate(self._frames).astype(np.float32) / 32768.0
        audio_s = audio.size / SAMPLE_RATE
        started = time.perf_counter()
        text = " ".join(self.stt.transcribe(audio).split())
        took = int((time.perf_counter() - started) * 1000)
        self._end_turn()
        if not text:
            return [Transcribing(audio_s), Abandoned("empty")]
        return [Transcribing(audio_s), Heard(text, audio_s, took)]

    def _finish_without(self, reason: str) -> list[Output]:
        self._end_turn()
        return [Abandoned(reason)]

    def _end_turn(self) -> None:
        self.state = LISTENING
        self._frames, self._pre_roll = [], []
        self._cooldown_until = self.clock() + self.config.wake_cooldown_s
        self.wake.reset()


def frames_from(audio: np.ndarray) -> list[np.ndarray]:
    """Split int16 audio into whole 80 ms frames (the tail is padded with silence)."""
    audio = np.asarray(audio, dtype=np.int16)
    pad = (-audio.size) % FRAME_SAMPLES
    if pad:
        audio = np.concatenate([audio, np.zeros(pad, dtype=np.int16)])
    return [audio[i:i + FRAME_SAMPLES] for i in range(0, audio.size, FRAME_SAMPLES)]
