"""The voice process loop, run in-process with fake engines and a WAV file instead of the microphone."""

from __future__ import annotations

import os
import queue
import threading
import wave
from pathlib import Path

import numpy as np
import pytest

from jarvis.desktop.voice.events import VoiceState
from jarvis.desktop.voice.process import (
    MODELS_HINT,
    OFFLINE_ENV,
    LevelMsg,
    StatusMsg,
    TranscriptMsg,
    VoiceSettings,
    WakeMsg,
    WavFrames,
    put_latest,
    read_wav,
    run_voice,
)

from tests.desktop.voice.fakes import SILENCE, SPEECH, WAKE, FakeStt, FakeVad, FakeWake, frames


def write_wav(path: Path, audio: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(np.asarray(audio, dtype=np.int16).tobytes())
    return path


def drain(q: queue.Queue) -> list[object]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def fake_engines(_settings: VoiceSettings):  # noqa: ANN202
    return FakeWake(), FakeVad(), FakeStt("open the jobs panel")


def test_a_wav_turn_produces_wake_levels_and_a_transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in OFFLINE_ENV:
        monkeypatch.delenv(name, raising=False)
    audio = np.concatenate(frames((SILENCE, 5), (WAKE, 1), (SPEECH, 12), (SILENCE, 14)))
    settings = VoiceSettings(models_dir=tmp_path, wav=write_wav(tmp_path / "turn.wav", audio))
    q: queue.Queue = queue.Queue(maxsize=64)
    run_voice(settings, q, threading.Event(), engines=fake_engines, check_models=False)
    messages = drain(q)

    states = [m.state for m in messages if isinstance(m, StatusMsg)]
    assert states == [VoiceState.STARTING, VoiceState.LISTENING, VoiceState.RECORDING, VoiceState.TRANSCRIBING,
                      VoiceState.LISTENING, VoiceState.OFF]
    assert sum(isinstance(m, WakeMsg) for m in messages) == 1
    assert any(isinstance(m, LevelMsg) and m.level > 0 for m in messages)
    transcripts = [m for m in messages if isinstance(m, TranscriptMsg)]
    assert [t.text for t in transcripts] == ["open the jobs panel"]
    assert all(os.environ[name] == value for name, value in OFFLINE_ENV.items())  # nothing may auto-download


def test_missing_models_report_the_hint_and_stop(tmp_path: Path) -> None:
    q: queue.Queue = queue.Queue(maxsize=16)
    run_voice(VoiceSettings(models_dir=tmp_path), q, threading.Event(), engines=fake_engines)
    messages = drain(q)
    missing = [m for m in messages if isinstance(m, StatusMsg) and m.state == VoiceState.MODELS_MISSING]
    assert missing and MODELS_HINT in missing[0].detail
    assert messages[-1] == StatusMsg(VoiceState.OFF)


def test_a_microphone_that_will_not_open_reports_no_mic(tmp_path: Path) -> None:
    def broken(_settings: VoiceSettings):  # noqa: ANN202
        raise OSError("no default input device")

    q: queue.Queue = queue.Queue(maxsize=16)
    run_voice(VoiceSettings(models_dir=tmp_path), q, threading.Event(), engines=fake_engines, source=broken,
              check_models=False)
    states = [m.state for m in drain(q) if isinstance(m, StatusMsg)]
    assert VoiceState.NO_MIC in states and states[-1] == VoiceState.OFF


def test_an_engine_failure_is_reported_not_raised(tmp_path: Path) -> None:
    def failing(_settings: VoiceSettings):  # noqa: ANN202
        raise RuntimeError("model file is corrupt")

    q: queue.Queue = queue.Queue(maxsize=16)
    run_voice(VoiceSettings(models_dir=tmp_path), q, threading.Event(), engines=failing, check_models=False)
    errors = [m for m in drain(q) if isinstance(m, StatusMsg) and m.state == VoiceState.ERROR]
    assert errors and "corrupt" in errors[0].detail


def test_the_stop_event_ends_the_loop(tmp_path: Path) -> None:
    class Endless:
        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def read(self, timeout: float) -> np.ndarray:
            return frames((SILENCE, 1))[0]

    stop = threading.Event()
    stop.set()
    q: queue.Queue = queue.Queue(maxsize=16)
    run_voice(VoiceSettings(models_dir=tmp_path), q, stop, engines=fake_engines, source=lambda _s: Endless(),
              check_models=False)
    assert drain(q)[-1] == StatusMsg(VoiceState.OFF)


def test_put_latest_drops_the_oldest() -> None:
    q: queue.Queue = queue.Queue(maxsize=2)
    for i in range(5):
        put_latest(q, i)
    assert drain(q) == [3, 4]


def test_wav_frames_refuse_other_formats(tmp_path: Path) -> None:
    path = tmp_path / "stereo.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\0" * 400)
    with pytest.raises(ValueError, match="16 kHz mono"):
        read_wav(path)
    ok = write_wav(tmp_path / "ok.wav", np.zeros(3000, np.int16))
    source = WavFrames(ok)
    sizes = []
    while (f := source.read(0.1)) is not None:
        sizes.append(f.size)
    assert sizes == [1280, 1280, 1280]
