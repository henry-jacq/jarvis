"""Spoken replies: sentence chunking while a reply streams, barge-in, and a captured (never played) output."""

from __future__ import annotations

import threading
import time

import numpy as np

from jarvis.desktop.voice.speech import (
    CaptureOutput,
    DemoSynthesizer,
    SentenceStream,
    SilentOutput,
    Speaker,
    split_sentences,
)


class ToneSynth:
    """0.1 s of tone per word, at 16 kHz."""

    sample_rate = 16_000

    def __init__(self) -> None:
        self.texts: list[str] = []

    def synthesize(self, text: str):  # noqa: ANN201
        self.texts.append(text)
        n = 1600 * max(1, len(text.split()))
        yield (np.sin(np.arange(n) * 0.2) * 8000).astype(np.int16)


def test_split_sentences() -> None:
    assert split_sentences("All systems nominal, sir. Two jobs run", final=False) == (
        ["All systems nominal, sir."], "Two jobs run")
    assert split_sentences("Done! Anything else? Yes", final=True) == (["Done!", "Anything else?", "Yes"], "")
    assert split_sentences("Version 3.12 is", final=False) == ([], "Version 3.12 is")  # no space after the dot
    assert split_sentences("First line\nSecond", final=True) == (["First line", "Second"], "")


def test_a_streamed_reply_yields_each_sentence_once() -> None:
    stream = SentenceStream()
    assert stream.update("All systems", False) == []
    assert stream.update("All systems nominal. Two", False) == ["All systems nominal."]
    assert stream.update("All systems nominal. Two jobs running.", False) == []  # no space yet after the dot
    assert stream.update("All systems nominal. Two jobs running. ", False) == ["Two jobs running."]
    assert stream.update("All systems nominal. Two jobs running. Sir.", True) == ["Sir."]
    assert stream.update("anything", True) == []


def test_the_speaker_plays_sentences_into_the_output() -> None:
    synth, out = ToneSynth(), CaptureOutput()
    speaker = Speaker(lambda: synth, out)
    try:
        speaker.say("Good evening, sir. All systems nominal.")
        assert speaker.wait_idle()
        assert synth.texts == ["Good evening, sir.", "All systems nominal."]
        assert speaker.spoken == synth.texts
        assert out.sample_rate == 16_000 and out.audio.size == 1600 * (3 + 3)
        assert not speaker.speaking and speaker.level == 0.0
    finally:
        speaker.close()


def test_speaking_starts_at_the_first_sentence_while_the_reply_streams() -> None:
    synth, out = ToneSynth(), CaptureOutput()
    speaker = Speaker(lambda: synth, out)
    try:
        speaker.stream("r1", "Fetching your jobs, sir. There", final=False)
        assert speaker.wait_idle()
        assert synth.texts == ["Fetching your jobs, sir."]  # before the reply finished
        speaker.stream("r1", "Fetching your jobs, sir. There are two.", final=True)
        assert speaker.wait_idle()
        assert synth.texts == ["Fetching your jobs, sir.", "There are two."]
    finally:
        speaker.close()


def test_barge_in_stops_speech_at_once() -> None:
    synth, out = ToneSynth(), CaptureOutput(realtime=True)
    speaker = Speaker(lambda: synth, out)
    try:
        speaker.say("One two three four five six seven eight nine ten. Second sentence here. Third one.")
        deadline = time.monotonic() + 2.0
        while not out.samples and time.monotonic() < deadline:
            time.sleep(0.005)
        assert speaker.speaking and speaker.level > 0
        started = time.monotonic()
        speaker.stop()
        assert speaker.wait_idle(2.0)
        assert time.monotonic() - started < 0.3  # one block (~64 ms here) at most
        assert out.aborts >= 1
        assert speaker.spoken == []  # the first sentence was cut off, the rest dropped
        assert out.audio.size < 1600 * 10
    finally:
        speaker.close()


def test_a_voice_that_fails_to_load_is_reported_not_raised() -> None:
    def broken():  # noqa: ANN202
        raise FileNotFoundError("en_GB-alan-medium.onnx")

    speaker = Speaker(broken, CaptureOutput())
    try:
        speaker.say("Hello.")
        assert speaker.wait_idle()
        assert speaker.error and "alan" in speaker.error
    finally:
        speaker.close()


def test_the_synthesiser_is_built_on_the_worker_thread() -> None:
    threads: list[str] = []

    def make():  # noqa: ANN202
        threads.append(threading.current_thread().name)
        return ToneSynth()

    speaker = Speaker(make, CaptureOutput())
    try:
        assert threads == []  # nothing loads until there is something to say
        speaker.say("Hello.")
        assert speaker.wait_idle()
        assert threads == ["jarvis-speech"]
    finally:
        speaker.close()


def test_demo_speech_is_silent_but_takes_time() -> None:
    out = SilentOutput()
    speaker = Speaker(DemoSynthesizer, out)
    try:
        started = time.monotonic()
        speaker.say("Demo.")
        assert speaker.wait_idle()
        assert time.monotonic() - started > 0.3
        assert out.samples == []  # nothing kept, nothing played
    finally:
        speaker.close()
