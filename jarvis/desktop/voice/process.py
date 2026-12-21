"""The voice process: microphone frames in, wake words and transcripts out. Audio never leaves it.

Runs in a child process (spawn), like gesture capture, so wake-word inference, the VAD and
Whisper never hold the app's GIL. It sends only small picklable messages through a bounded
queue that drops the oldest when full: statuses, wake hits, levels and transcripts.

The audio libraries are imported inside `run_voice`, so importing this module (as the app
does to build a `VoiceProcess`) loads none of them. The frame source is injectable: tests
feed a WAV file instead of the microphone.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import queue as queue_mod
import wave
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.desktop.voice.events import VoiceState
from jarvis.desktop.voice.pipeline import (
    FRAME_SAMPLES,
    SAMPLE_RATE,
    Abandoned,
    Heard,
    Level,
    PipelineConfig,
    RecordingStarted,
    Transcribing,
    VoicePipeline,
    Wake,
    frames_from,
)

log = logging.getLogger(__name__)

QUEUE_SIZE = 16
MODELS_HINT = "Run `jarvis desktop --get-voice-models` first."

#: Environment for the voice process: every library stays offline and uses local files only.
OFFLINE_ENV = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
}


@dataclass(frozen=True, slots=True)
class VoiceSettings:
    models_dir: Path
    #: sounddevice input device (None: the system default).
    device: int | str | None = None
    #: Read frames from this WAV file instead of the microphone (tests and the bench).
    wav: Path | None = None
    config: PipelineConfig = field(default_factory=PipelineConfig)
    #: faster-whisper device and precision: "cpu"/"int8" by default; "cuda"/"float16" for a GPU.
    stt_device: str = "cpu"
    stt_compute: str = "int8"


@dataclass(frozen=True, slots=True)
class StatusMsg:
    state: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class WakeMsg:
    score: float


@dataclass(frozen=True, slots=True)
class LevelMsg:
    level: float


@dataclass(frozen=True, slots=True)
class TranscriptMsg:
    text: str
    audio_s: float
    transcribe_ms: int


def put_latest(q: Any, item: object) -> None:
    """Put without blocking; when the queue is full, drop the oldest item first."""
    while True:
        try:
            q.put_nowait(item)
            return
        except queue_mod.Full:
            try:
                q.get_nowait()
            except queue_mod.Empty:
                pass


# --- frame sources ---------------------------------------------------------------------


def read_wav(path: Path) -> np.ndarray:
    """16 kHz mono int16 samples from a WAV file (other formats are refused, not resampled)."""
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != SAMPLE_RATE or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError(f"{path}: need 16 kHz mono 16-bit audio")
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).copy()


class WavFrames:
    """80 ms frames from a WAV file, then the end (no real-time pacing)."""

    def __init__(self, path: Path) -> None:
        self._frames = iter(frames_from(read_wav(path)))

    def __enter__(self) -> WavFrames:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, timeout: float) -> np.ndarray | None:
        return next(self._frames, None)


class MicFrames:
    """80 ms frames from the microphone (sounddevice), through a drop-oldest buffer."""

    def __init__(self, device: int | str | None = None, buffer_frames: int = 50) -> None:
        self._device = device
        self._buffer: queue_mod.Queue[np.ndarray] = queue_mod.Queue(maxsize=buffer_frames)
        self._stream: Any = None

    def __enter__(self) -> MicFrames:
        import sounddevice as sd

        def callback(indata: Any, _frames: int, _time: Any, _status: Any) -> None:
            put_latest(self._buffer, indata[:, 0].copy())

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME_SAMPLES,
                                      device=self._device, callback=callback)
        self._stream.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def read(self, timeout: float) -> np.ndarray | None:
        try:
            return self._buffer.get(timeout=timeout)
        except queue_mod.Empty:
            return np.zeros(0, dtype=np.int16)  # nothing yet; not the end


# --- the process -------------------------------------------------------------------------

EngineFactory = Callable[[VoiceSettings], tuple[Any, Any, Any]]
SourceFactory = Callable[[VoiceSettings], Any]


def _default_engines(settings: VoiceSettings) -> tuple[Any, Any, Any]:
    from jarvis.desktop.voice.engines import OnnxVad, OpenWakeWord, WhisperTranscriber
    from jarvis.desktop.voice.models import VoiceModelPaths

    paths = VoiceModelPaths(settings.models_dir)
    return (OpenWakeWord(paths), OnnxVad(paths.vad),
            WhisperTranscriber(paths.whisper, device=settings.stt_device, compute_type=settings.stt_compute))


def _default_source(settings: VoiceSettings) -> Any:
    return WavFrames(settings.wav) if settings.wav is not None else MicFrames(settings.device)


def _models_missing(settings: VoiceSettings) -> list[str]:
    from jarvis.desktop.voice.models import missing

    return [item.path for item in missing(settings.models_dir, ("wake", "vad", "stt"))]


def run_voice(settings: VoiceSettings, out_queue: Any, stop_event: Any,
              engines: EngineFactory | None = None, source: SourceFactory | None = None,
              check_models: bool = True) -> None:
    """Child-process entry point. Reports problems as StatusMsg and returns; never raises."""
    os.environ.update(OFFLINE_ENV)
    put_latest(out_queue, StatusMsg(VoiceState.STARTING))
    try:
        if check_models:
            absent = _models_missing(settings)
            if absent:
                put_latest(out_queue, StatusMsg(VoiceState.MODELS_MISSING, f"{len(absent)} file(s) missing. {MODELS_HINT}"))
                return
        wake, vad, stt = (engines or _default_engines)(settings)
        pipeline = VoicePipeline(wake, vad, stt, settings.config)
        try:
            frames = (source or _default_source)(settings)
            stream = frames.__enter__()
        except Exception as exc:
            put_latest(out_queue, StatusMsg(VoiceState.NO_MIC, f"No usable microphone: {type(exc).__name__}: {exc}"))
            return
        try:
            put_latest(out_queue, StatusMsg(VoiceState.LISTENING))
            for message in _loop(pipeline, stream, stop_event):
                put_latest(out_queue, message)
        finally:
            frames.__exit__(None, None, None)
    except Exception as exc:  # report, never crash the child noisily
        put_latest(out_queue, StatusMsg(VoiceState.ERROR, f"{type(exc).__name__}: {exc}"))
    finally:
        put_latest(out_queue, StatusMsg(VoiceState.OFF))


def _loop(pipeline: VoicePipeline, stream: Any, stop_event: Any) -> Iterator[object]:
    while not stop_event.is_set():
        frame = stream.read(timeout=0.25)
        if frame is None:
            return  # the source ended (a WAV file)
        if frame.size == 0:
            continue
        for out in pipeline.feed(frame):
            match out:
                case Wake(score):
                    yield WakeMsg(score)
                case RecordingStarted():
                    yield StatusMsg(VoiceState.RECORDING)
                case Level(level):
                    yield LevelMsg(level)
                case Transcribing():
                    yield StatusMsg(VoiceState.TRANSCRIBING)
                case Heard(text, audio_s, took):
                    yield TranscriptMsg(text, audio_s, took)
                    yield StatusMsg(VoiceState.LISTENING)
                case Abandoned(reason):
                    yield StatusMsg(VoiceState.LISTENING, reason)


class VoiceProcess:
    """Owns the child process and its queue (spawn context, so it works the same on every OS)."""

    def __init__(self, settings: VoiceSettings, target: Any = run_voice) -> None:
        self._ctx = mp.get_context("spawn")
        self.settings = settings
        self.queue = self._ctx.Queue(maxsize=QUEUE_SIZE)
        self._stop = self._ctx.Event()
        self._target = target
        self._process: Any = None

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop.clear()
        self._process = self._ctx.Process(
            target=self._target, args=(self.settings, self.queue, self._stop), name="jarvis-voice", daemon=True
        )
        self._process.start()

    def is_alive(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def stop(self, timeout: float = 3.0) -> None:
        if self._process is None:
            return
        self._stop.set()
        self._process.join(timeout)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(1.0)
        self._process = None
