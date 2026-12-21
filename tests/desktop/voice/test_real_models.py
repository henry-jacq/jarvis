"""The real offline models end to end, on synthesised speech (no microphone, no speakers).

Skipped unless JARVIS_VOICE_MODELS names a folder holding the voice models (what
`jarvis desktop --get-voice-models` downloads; e.g. %LOCALAPPDATA%\\Jarvis\\models\\voice).
Piper speaks the test phrases, so nothing is recorded and nothing is played.
"""

from __future__ import annotations

import os
import queue
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from jarvis.desktop.voice.models import VoiceModelPaths, missing

ROOT = Path(os.environ["JARVIS_VOICE_MODELS"]) if os.environ.get("JARVIS_VOICE_MODELS") else None

pytestmark = pytest.mark.skipif(ROOT is None or bool(ROOT and missing(ROOT)),
                                reason="set JARVIS_VOICE_MODELS to a folder with the voice models")


@pytest.fixture(scope="module")
def paths() -> VoiceModelPaths:
    assert ROOT is not None
    return VoiceModelPaths(ROOT)


@pytest.fixture(scope="module")
def piper(paths: VoiceModelPaths):  # noqa: ANN201
    from jarvis.desktop.voice.engines import PiperSynthesizer

    return PiperSynthesizer(paths.piper)


def speak16k(piper, text: str) -> np.ndarray:  # noqa: ANN001
    """Piper's speech for `text`, resampled to 16 kHz int16."""
    from scipy.signal import resample_poly

    audio = np.concatenate(list(piper.synthesize(text))).astype(np.float32)
    return resample_poly(audio, 16_000, piper.sample_rate).clip(-32767, 32767).astype(np.int16)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * 16_000), dtype=np.int16)


def words(text: str) -> list[str]:
    return [w.strip(".,?!").lower() for w in text.split()]


def test_tts_then_stt_round_trip(paths: VoiceModelPaths, piper) -> None:  # noqa: ANN001
    from jarvis.desktop.voice.engines import WhisperTranscriber

    audio = speak16k(piper, "What is the system status?")
    stt = WhisperTranscriber(paths.whisper)
    started = time.perf_counter()
    text = stt.transcribe(audio.astype(np.float32) / 32768.0)
    took = time.perf_counter() - started
    print(f"\nSTT: {audio.size / 16000:.2f} s of speech -> {text!r} in {took * 1000:.0f} ms")
    assert words(text) == ["what", "is", "the", "system", "status"]


@pytest.mark.parametrize("phrase", ["Hey Jarvis.", "Hey, Jarvis!"])
def test_the_wake_word_hears_hey_jarvis(paths: VoiceModelPaths, piper, phrase: str) -> None:  # noqa: ANN001
    from jarvis.desktop.voice.engines import OpenWakeWord
    from jarvis.desktop.voice.pipeline import frames_from

    wake = OpenWakeWord(paths)
    audio = np.concatenate([silence(1.0), speak16k(piper, phrase), silence(1.0)])
    best = max(wake.score(f) for f in frames_from(audio))
    print(f"\nwake {phrase!r}: best score {best:.3f}")
    assert best > 0.5


def test_the_wake_word_ignores_other_speech(paths: VoiceModelPaths, piper) -> None:  # noqa: ANN001
    from jarvis.desktop.voice.engines import OpenWakeWord
    from jarvis.desktop.voice.pipeline import frames_from

    wake = OpenWakeWord(paths)
    audio = np.concatenate([silence(1.0), speak16k(piper, "What is the weather like in Chennai today?"),
                            silence(1.0)])
    assert max(wake.score(f) for f in frames_from(audio)) < 0.5


def test_the_vad_finds_speech_and_its_end(paths: VoiceModelPaths, piper) -> None:  # noqa: ANN001
    from jarvis.desktop.voice.engines import OnnxVad
    from jarvis.desktop.voice.pipeline import FRAME_S, frames_from

    vad = OnnxVad(paths.vad)
    speech = speak16k(piper, "Open the usage panel please.")
    audio = np.concatenate([silence(0.8), speech, silence(1.2)])
    probs = [vad.speech_prob(f) for f in frames_from(audio)]
    voiced = [i for i, p in enumerate(probs) if p >= 0.5]
    start, end = voiced[0] * FRAME_S, (voiced[-1] + 1) * FRAME_S
    print(f"\nVAD: speech from {start:.2f} s to {end:.2f} s (true: 0.80 to {0.8 + speech.size / 16000:.2f})")
    assert abs(start - 0.8) < 0.35
    assert abs(end - (0.8 + speech.size / 16000)) < 0.5
    assert max(probs[-8:]) < 0.5  # the trailing silence is silence


def test_a_whole_voice_turn_from_a_wav_file(paths: VoiceModelPaths, piper, tmp_path: Path) -> None:  # noqa: ANN001
    """Wake word, request, silence: the real voice process loop gives the request's transcript."""
    from jarvis.desktop.voice.process import StatusMsg, TranscriptMsg, VoiceSettings, WakeMsg, run_voice

    audio = np.concatenate([silence(1.0), speak16k(piper, "Hey Jarvis."), silence(0.4),
                            speak16k(piper, "Show me the jobs panel."), silence(2.0)])
    wav_path = tmp_path / "turn.wav"
    with wave.open(str(wav_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(audio.tobytes())
    q: queue.Queue = queue.Queue(maxsize=512)
    started = time.perf_counter()
    run_voice(VoiceSettings(models_dir=paths.root, wav=wav_path), q, threading.Event())
    took = time.perf_counter() - started
    messages = []
    while not q.empty():
        messages.append(q.get_nowait())
    problems = [m for m in messages if isinstance(m, StatusMsg) and m.state in ("error", "models_missing")]
    assert not problems, problems
    assert any(isinstance(m, WakeMsg) for m in messages)
    transcripts = [m for m in messages if isinstance(m, TranscriptMsg)]
    print(f"\nturn: {[t.text for t in transcripts]} (load + {audio.size / 16000:.1f} s of audio in {took:.1f} s; "
          f"transcribed in {transcripts[0].transcribe_ms if transcripts else '-'} ms)")
    assert len(transcripts) == 1
    assert {"jobs", "panel"} <= set(words(transcripts[0].text))


def test_piper_speaks_into_a_captured_output(piper) -> None:  # noqa: ANN001
    from jarvis.desktop.voice.speech import CaptureOutput, Speaker

    out = CaptureOutput()
    speaker = Speaker(lambda: piper, out)
    try:
        started = time.perf_counter()
        speaker.say("All systems nominal, sir. Two jobs are running.")
        assert speaker.wait_idle(30.0)
        took = time.perf_counter() - started
        seconds = out.audio.size / out.sample_rate
        print(f"\nTTS: {seconds:.2f} s of speech synthesised in {took * 1000:.0f} ms")
        assert speaker.spoken == ["All systems nominal, sir.", "Two jobs are running."]
        assert seconds > 1.5 and out.sample_rate == piper.sample_rate
    finally:
        speaker.close()
