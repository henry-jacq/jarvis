"""The GUI side of voice: queue messages become bus events (WAKE, transcripts, statuses, notices)."""

from __future__ import annotations

import queue

from jarvis.desktop.voice.events import VoiceLevel, VoiceState, VoiceStatus, VoiceTranscript
from jarvis.desktop.voice.process import LevelMsg, StatusMsg, TranscriptMsg, WakeMsg
from jarvis.desktop.voice.source import VoiceSource
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import InputEvent, InputKind, InputSource, Notice


class FakeProcess:
    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue()
        self.alive = False
        self.starts = self.stops = 0

    def start(self) -> None:
        self.alive = True
        self.starts += 1

    def stop(self) -> None:
        self.alive = False
        self.stops += 1

    def is_alive(self) -> bool:
        return self.alive


def collect(bus: EventBus, *types: type) -> list:
    seen: list = []
    for t in types:
        bus.subscribe(t, seen.append)
    return seen


async def test_wake_and_transcript_reach_the_bus(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    seen = collect(bus, InputEvent, VoiceTranscript, VoiceLevel, VoiceStatus)
    process = FakeProcess()
    source = VoiceSource(bus, process)
    source.start()
    for message in (StatusMsg(VoiceState.LISTENING), WakeMsg(0.97), StatusMsg(VoiceState.RECORDING), LevelMsg(0.6),
                    StatusMsg(VoiceState.TRANSCRIBING), TranscriptMsg("show my jobs", 1.4, 900),
                    StatusMsg(VoiceState.LISTENING)):
        process.queue.put(message)
    source.poll()
    await bus.drain()

    wakes = [e for e in seen if isinstance(e, InputEvent)]
    assert [(w.kind, w.source) for w in wakes] == [(InputKind.WAKE, InputSource.VOICE)]
    assert [e.text for e in seen if isinstance(e, VoiceTranscript)] == ["show my jobs"]
    assert [e.level for e in seen if isinstance(e, VoiceLevel)] == [0.6]
    states = [e.state for e in seen if isinstance(e, VoiceStatus)]
    assert states == [VoiceState.STARTING, VoiceState.LISTENING, VoiceState.RECORDING, VoiceState.TRANSCRIBING,
                      VoiceState.LISTENING]
    assert source.running and source.state is VoiceState.LISTENING
    source.stop()
    await bus.drain()
    assert not source.running and process.stops == 1 and source.state is VoiceState.OFF


async def test_missing_models_give_one_hint_and_stop_polling(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    notices = collect(bus, Notice)
    process = FakeProcess()
    source = VoiceSource(bus, process)
    source.start()
    process.queue.put(StatusMsg(VoiceState.MODELS_MISSING, "3 file(s) missing."))
    process.queue.put(StatusMsg(VoiceState.OFF))
    source.poll()
    await bus.drain()
    assert not source.running and source.state is VoiceState.MODELS_MISSING
    assert len(notices) == 1 and "--get-voice-models" in notices[0].text


async def test_a_dead_process_is_reported(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    statuses = collect(bus, VoiceStatus)
    process = FakeProcess()
    source = VoiceSource(bus, process)
    source.start()
    process.queue.put(StatusMsg(VoiceState.LISTENING))
    source.poll()
    process.alive = False
    source.poll()
    await bus.drain()
    assert statuses[-1].state is VoiceState.ERROR and not source.running


async def test_listening_is_announced_once_per_start(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    notices = collect(bus, Notice)
    process = FakeProcess()
    source = VoiceSource(bus, process)
    source.start()
    for state in (VoiceState.LISTENING, VoiceState.RECORDING, VoiceState.LISTENING):
        process.queue.put(StatusMsg(state))
    source.poll()
    await bus.drain()
    assert sum("hey Jarvis" in n.text for n in notices) == 1
