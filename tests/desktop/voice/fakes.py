"""Scripted stand-ins for the voice engines, so the pipeline is tested without models or a mic."""

from __future__ import annotations

import numpy as np

from jarvis.desktop.voice.pipeline import FRAME_SAMPLES

#: Fake audio uses the first sample of each frame as a marker the fakes read.
WAKE, SPEECH, SILENCE = 3000, 2000, 0


def frame(kind: int) -> np.ndarray:
    f = np.zeros(FRAME_SAMPLES, dtype=np.int16)
    f[:] = kind // 10
    f[0] = kind
    return f


def frames(*spec: tuple[int, int]) -> list[np.ndarray]:
    """frames((WAKE, 1), (SPEECH, 10), (SILENCE, 12)) -> the frames in order."""
    return [frame(kind) for kind, count in spec for _ in range(count)]


class FakeWake:
    def __init__(self) -> None:
        self.resets = 0

    def score(self, f: np.ndarray) -> float:
        return 0.95 if int(f[0]) == WAKE else 0.01

    def reset(self) -> None:
        self.resets += 1


class FakeVad:
    def speech_prob(self, f: np.ndarray) -> float:
        return 0.9 if int(f[0]) in (SPEECH, WAKE) else 0.05

    def reset(self) -> None:
        return None


class FakeStt:
    def __init__(self, text: str = "what is the system status") -> None:
        self.text = text
        self.calls: list[int] = []

    def transcribe(self, audio: np.ndarray) -> str:
        self.calls.append(audio.size)
        return self.text
