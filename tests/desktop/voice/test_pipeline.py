"""The wake → record → endpoint → transcript state machine, with fake engines."""

from __future__ import annotations

from jarvis.desktop.voice.pipeline import (
    FRAME_S,
    LISTENING,
    RECORDING,
    Abandoned,
    Heard,
    Level,
    PipelineConfig,
    RecordingStarted,
    Transcribing,
    VoicePipeline,
    Wake,
    frame_level,
    frames_from,
)

from tests.desktop.voice.fakes import SILENCE, SPEECH, WAKE, FakeStt, FakeVad, FakeWake, frame, frames


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def run(pipeline: VoicePipeline, audio: list, clock: Clock | None = None) -> list:
    out = []
    for f in audio:
        out.extend(o for o in pipeline.feed(f) if not isinstance(o, Level))
        if clock is not None:
            clock.t += FRAME_S
    return out


def make(config: PipelineConfig | None = None, stt: FakeStt | None = None, clock: Clock | None = None):
    return VoicePipeline(FakeWake(), FakeVad(), stt or FakeStt(), config or PipelineConfig(),
                         clock=clock or Clock())


def test_wake_then_speech_then_silence_gives_a_transcript() -> None:
    stt = FakeStt()
    pipe = make(stt=stt)
    out = run(pipe, frames((SILENCE, 5), (WAKE, 1), (SILENCE, 3), (SPEECH, 15), (SILENCE, 12)))
    kinds = [type(o) for o in out]
    assert kinds == [Wake, RecordingStarted, Transcribing, Heard]
    heard = out[-1]
    assert heard.text == "what is the system status"
    assert 1.0 < heard.audio_s < 2.5  # pre-roll + speech + trailing silence
    assert len(stt.calls) == 1 and pipe.state == LISTENING


def test_nothing_happens_without_the_wake_word() -> None:
    pipe = make()
    assert run(pipe, frames((SPEECH, 40), (SILENCE, 20))) == []
    assert pipe.state == LISTENING


def test_no_speech_after_the_wake_word_times_out() -> None:
    pipe = make(PipelineConfig(no_speech_timeout_s=1.0))
    out = run(pipe, frames((WAKE, 1), (SILENCE, 20)))
    assert [type(o) for o in out] == [Wake, RecordingStarted, Abandoned]
    assert out[-1].reason == "no_speech" and pipe.state == LISTENING


def test_a_blip_is_too_short_to_transcribe() -> None:
    stt = FakeStt()
    pipe = make(PipelineConfig(min_speech_s=0.5), stt=stt)
    out = run(pipe, frames((WAKE, 1), (SPEECH, 2), (SILENCE, 15)))
    assert out[-1] == Abandoned("too_short") and stt.calls == []


def test_recording_stops_at_the_maximum_length() -> None:
    pipe = make(PipelineConfig(max_record_s=2.0))
    out = run(pipe, frames((WAKE, 1), (SPEECH, 100)))
    assert isinstance(out[-1], Heard)
    assert out[-1].audio_s <= 2.0 + 0.3 + FRAME_S


def test_an_empty_transcript_is_abandoned() -> None:
    pipe = make(stt=FakeStt(""))
    out = run(pipe, frames((WAKE, 1), (SPEECH, 10), (SILENCE, 12)))
    assert out[-1] == Abandoned("empty")


def test_the_wake_word_is_ignored_during_the_cooldown() -> None:
    clock = Clock()
    pipe = make(PipelineConfig(wake_cooldown_s=2.0), clock=clock)
    run(pipe, frames((WAKE, 1), (SPEECH, 10), (SILENCE, 12)), clock)
    assert run(pipe, frames((WAKE, 1)), clock) == []  # right after the turn: its own echo
    clock.t += 3.0
    assert [type(o) for o in run(pipe, frames((WAKE, 1)), clock)] == [Wake, RecordingStarted]


def test_wake_frames_needs_consecutive_hits() -> None:
    pipe = make(PipelineConfig(wake_frames=2))
    assert run(pipe, [frame(WAKE), frame(SILENCE), frame(WAKE)]) == []
    assert [type(o) for o in run(pipe, [frame(WAKE)])] == [Wake, RecordingStarted]


def test_levels_flow_only_while_recording() -> None:
    pipe = make()
    assert pipe.feed(frame(SPEECH)) == []
    pipe.feed(frame(WAKE))
    assert pipe.state == RECORDING
    out = pipe.feed(frame(SPEECH))
    assert isinstance(out[0], Level) and out[0].level > 0


def test_reset_returns_to_listening() -> None:
    pipe = make()
    pipe.feed(frame(WAKE))
    pipe.reset()
    assert pipe.state == LISTENING


def test_frame_helpers() -> None:
    import numpy as np

    assert frame_level(np.zeros(1280, np.int16)) == 0.0
    assert frame_level(np.full(1280, 32767, np.int16)) > 0.99
    chunks = frames_from(np.ones(3000, np.int16))
    assert [c.size for c in chunks] == [1280, 1280, 1280] and chunks[-1][-1] == 0
