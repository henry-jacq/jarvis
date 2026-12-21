"""Jarvis's voice: text to speech in a worker thread, sentence by sentence, stoppable at once.

A streamed reply starts speaking at its first sentence boundary: `stream()` is called with
the text so far and queues each sentence as soon as it is complete. `stop()` (barge-in: Esc,
a new wake word or a new question) drops everything queued and aborts playback.

No Qt here. The synthesiser and the output device are injected: the app uses Piper and
sounddevice; tests capture the samples instead of playing them; `--demo` uses a silent
output that only drives the waveform. The synthesiser is built in the worker thread on first
use, so loading the voice never blocks the GUI.
"""

from __future__ import annotations

import logging
import queue as queue_mod
import re
import threading
import time
from collections.abc import Callable, Iterable
from typing import Protocol

import numpy as np

from jarvis.desktop.voice.pipeline import frame_level

log = logging.getLogger(__name__)

#: Samples written to the device at a time (about 50 ms at 22 kHz): the barge-in granularity.
BLOCK = 1024

_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+|\n+")


class Synthesizer(Protocol):
    sample_rate: int

    def synthesize(self, text: str) -> Iterable[np.ndarray]:
        """int16 mono audio chunks for `text`."""


class OutputDevice(Protocol):
    def open(self, sample_rate: int) -> None: ...

    def write(self, samples: np.ndarray) -> None:
        """Play int16 samples (may block for about their duration)."""

    def abort(self) -> None:
        """Stop playing at once, dropping anything buffered (may be called from another thread)."""

    def close(self) -> None: ...


def split_sentences(text: str, final: bool) -> tuple[list[str], str]:
    """Complete sentences in `text`, and the unfinished rest (all of it becomes a sentence if final)."""
    sentences, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        piece = text[start:match.end()].strip()
        if piece:
            sentences.append(piece)
        start = match.end()
    rest = text[start:]
    if final and rest.strip():
        sentences.append(rest.strip())
        rest = ""
    return sentences, rest


class SentenceStream:
    """Turns a growing reply into sentences, each handed out once."""

    def __init__(self) -> None:
        self._taken = 0
        self.finished = False

    def update(self, text: str, final: bool) -> list[str]:
        if self.finished or len(text) < self._taken:
            return []
        sentences, rest = split_sentences(text[self._taken:], final)
        self._taken = len(text) - len(rest)
        self.finished = final
        return sentences


class Speaker:
    """Speaks queued sentences on a worker thread."""

    def __init__(self, synthesizer: Callable[[], Synthesizer], output: OutputDevice) -> None:
        self._make_synth = synthesizer
        self._synth: Synthesizer | None = None
        self._output = output
        self._queue: queue_mod.Queue[tuple[int, str] | None] = queue_mod.Queue()
        self._generation = 0
        self._lock = threading.Lock()
        self._streams: dict[str, SentenceStream] = {}
        self._opened_rate = 0
        self.level = 0.0
        self.speaking = False
        #: Set when the voice can't be loaded or played (reported once by the caller).
        self.error: str | None = None
        #: Sentences finished speaking (for tests and the log).
        self.spoken: list[str] = []
        self._thread = threading.Thread(target=self._run, name="jarvis-speech", daemon=True)
        self._thread.start()

    # --- called from the GUI thread ----------------------------------------------

    def say(self, text: str) -> None:
        sentences, _ = split_sentences(text, final=True)
        self._enqueue(sentences)

    def stream(self, key: str, text: str, final: bool) -> None:
        """A reply's text so far; complete sentences are spoken as they arrive."""
        stream = self._streams.setdefault(key, SentenceStream())
        self._enqueue(stream.update(text, final))
        if final:
            self._streams.pop(key, None)

    def stop(self) -> None:
        """Barge-in: drop what is queued and stop the sentence being spoken."""
        with self._lock:
            self._generation += 1
        self._streams.clear()
        try:
            while True:
                self._queue.get_nowait()
        except queue_mod.Empty:
            pass
        self._output.abort()
        self.level = 0.0

    def close(self) -> None:
        self.stop()
        self._queue.put(None)
        self._thread.join(2.0)
        self._output.close()

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until nothing is queued or playing (tests)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._queue.empty() and not self.speaking:
                return True
            time.sleep(0.01)
        return False

    def _enqueue(self, sentences: list[str]) -> None:
        if not sentences:
            return
        with self._lock:
            generation = self._generation
        for sentence in sentences:
            self.speaking = True
            self._queue.put((generation, sentence))

    # --- the worker thread -------------------------------------------------------------

    def _current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            generation, sentence = item
            if self._current(generation):
                try:
                    self._speak(generation, sentence)
                except Exception as exc:  # never kill the worker
                    log.exception("Speech failed")
                    self.error = f"{type(exc).__name__}: {exc}"
            if self._queue.empty():
                self.speaking = False
                self.level = 0.0

    def _speak(self, generation: int, sentence: str) -> None:
        if self._synth is None:
            self._synth = self._make_synth()
        synth = self._synth
        if self._opened_rate != synth.sample_rate:
            self._output.open(synth.sample_rate)
            self._opened_rate = synth.sample_rate
        for chunk in synth.synthesize(sentence):
            chunk = np.asarray(chunk, dtype=np.int16)
            for start in range(0, chunk.size, BLOCK):
                if not self._current(generation):
                    return
                block = chunk[start:start + BLOCK]
                self.level = frame_level(block)
                self._output.write(block)
        if self._current(generation):
            self.spoken.append(sentence)


# --- output devices --------------------------------------------------------------------


class SoundDeviceOutput:
    """The default speakers, through sounddevice (opened on first use)."""

    def __init__(self, device: int | str | None = None) -> None:
        self._device = device
        self._stream = None

    def open(self, sample_rate: int) -> None:
        import sounddevice as sd

        self.close()
        self._stream = sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16", device=self._device)
        self._stream.start()

    def write(self, samples: np.ndarray) -> None:
        stream = self._stream
        if stream is None:
            return
        if not stream.active:  # aborted by a barge-in: start again for the next sentence
            stream.start()
        stream.write(samples.reshape(-1, 1))

    def abort(self) -> None:
        stream = self._stream
        if stream is not None and stream.active:
            stream.abort()

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None


class CaptureOutput:
    """Collects the samples instead of playing them (tests). `realtime` paces writes like a device."""

    def __init__(self, realtime: bool = False) -> None:
        self.sample_rate = 0
        self.samples: list[np.ndarray] = []
        self.aborts = 0
        self.realtime = realtime

    def open(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate

    def write(self, samples: np.ndarray) -> None:
        self.samples.append(samples.copy())
        if self.realtime and self.sample_rate:
            time.sleep(samples.size / self.sample_rate)

    def abort(self) -> None:
        self.aborts += 1

    def close(self) -> None:
        return None

    @property
    def audio(self) -> np.ndarray:
        return np.concatenate(self.samples) if self.samples else np.zeros(0, dtype=np.int16)


class SilentOutput(CaptureOutput):
    """Plays nothing but takes real time, so the waveform follows the 'speech' (`--demo`)."""

    def __init__(self) -> None:
        super().__init__(realtime=True)

    def write(self, samples: np.ndarray) -> None:
        if self.sample_rate:
            time.sleep(samples.size / self.sample_rate)


class DemoSynthesizer:
    """Speech-shaped noise, never played (`--demo` drives the waveform with it)."""

    sample_rate = 16_000

    def synthesize(self, text: str) -> Iterable[np.ndarray]:
        rng = np.random.default_rng(len(text))
        seconds = min(6.0, 0.06 * len(text) + 0.2)
        n = int(seconds * self.sample_rate)
        t = np.arange(n) / self.sample_rate
        envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 3.0 * t) * np.sin(2 * np.pi * 0.7 * t + 1.0)
        yield (rng.standard_normal(n) * 6000 * envelope).clip(-32767, 32767).astype(np.int16)
