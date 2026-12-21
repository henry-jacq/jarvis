"""The real voice engines, all offline and loaded from local files only.

- `OpenWakeWord`: openWakeWord's "hey jarvis" model through ONNX Runtime.
- `OnnxVad`: Silero VAD v5 as an ONNX model, run directly with ONNX Runtime (the
  `silero-vad` package would pull in PyTorch).
- `WhisperTranscriber`: faster-whisper `small.en`, int8 on the CPU by default.
- `PiperSynthesizer`: a Piper voice (British English) for Jarvis's replies.

Each is imported and built only inside the voice process (or the speech worker thread).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from jarvis.desktop.voice.models import VoiceModelPaths
from jarvis.desktop.voice.pipeline import SAMPLE_RATE


class OpenWakeWord:
    """Score 0..1 that the last 80 ms ended the phrase "hey jarvis"."""

    def __init__(self, paths: VoiceModelPaths) -> None:
        from openwakeword.model import Model

        self._model = Model(
            wakeword_models=[str(paths.wake_word)],
            inference_framework="onnx",
            melspec_model_path=str(paths.melspectrogram),
            embedding_model_path=str(paths.embedding),
        )
        self._name = next(iter(self._model.models))

    def score(self, frame: np.ndarray) -> float:
        return float(self._model.predict(np.asarray(frame, dtype=np.int16)).get(self._name, 0.0))

    def reset(self) -> None:
        self._model.reset()


class OnnxVad:
    """Silero VAD v5: speech probability, evaluated on 512-sample windows (32 ms) at 16 kHz."""

    WINDOW = 512
    CONTEXT = 64

    def __init__(self, model: Path) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = 1
        self._session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(self.CONTEXT, dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)

    def _window(self, window: np.ndarray) -> float:
        x = np.concatenate([self._context, window])[None, :]
        out, self._state = self._session.run(None, {"input": x, "state": self._state, "sr": self._sr})
        self._context = window[-self.CONTEXT:]
        return float(out[0][0])

    def speech_prob(self, frame: np.ndarray) -> float:
        """The highest window probability in this frame (leftover samples carry over)."""
        samples = np.concatenate([self._pending, np.asarray(frame, dtype=np.float32) / 32768.0])
        best, start = 0.0, 0
        while samples.size - start >= self.WINDOW:
            best = max(best, self._window(samples[start:start + self.WINDOW]))
            start += self.WINDOW
        self._pending = samples[start:]
        return best


class WhisperTranscriber:
    def __init__(self, model_dir: Path, device: str = "cpu", compute_type: str = "int8") -> None:
        from faster_whisper import WhisperModel

        self._model = WhisperModel(str(model_dir), device=device, compute_type=compute_type, local_files_only=True)
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))  # warm up: the first call is much slower

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _info = self._model.transcribe(
            np.asarray(audio, dtype=np.float32), language="en", beam_size=1, vad_filter=False,
            condition_on_previous_text=False, without_timestamps=True,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()


class PiperSynthesizer:
    def __init__(self, voice: Path) -> None:
        from piper_tts import PiperVoice

        self._voice = PiperVoice.load(str(voice), download_dir=str(voice.parent))
        self.sample_rate = int(self._voice.config.sample_rate)
        for _chunk in self._voice.synthesize("Ready."):  # warm up: the first sentence is much slower
            pass

    def synthesize(self, text: str):  # noqa: ANN201 - yields int16 arrays
        for chunk in self._voice.synthesize(text):
            yield chunk.audio_int16_array
