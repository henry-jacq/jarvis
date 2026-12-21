"""`--demo` plays a scripted voice turn with no mic; the app's voice flags and parts."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from jarvis.desktop.app import _voice_parts, get_voice_models, parse_args
from jarvis.desktop.voice.controller import VoiceController
from jarvis.desktop.voice.demo import DEMO_TRANSCRIPT, DemoVoiceSource
from jarvis.desktop.voice.events import VoiceState, VoiceStatus, VoiceTranscript
from jarvis.desktop.voice.speech_control import SpeechControl
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import InputEvent, InputKind, InputSource


async def test_the_demo_turn_wakes_and_transcribes(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    seen: list = []
    for t in (InputEvent, VoiceTranscript, VoiceStatus):
        bus.subscribe(t, seen.append)
    source = DemoVoiceSource(bus)
    source.start()
    for _ in range(200):
        QCoreApplication.processEvents()
        await asyncio.sleep(0.02)
        if any(isinstance(e, VoiceTranscript) for e in seen):
            break
    await bus.drain()
    assert [(e.kind, e.source) for e in seen if isinstance(e, InputEvent)] == [(InputKind.WAKE, InputSource.VOICE)]
    transcripts = [e.text for e in seen if isinstance(e, VoiceTranscript)]
    assert transcripts == [DEMO_TRANSCRIPT] and DEMO_TRANSCRIPT.startswith("Demo voice:")
    states = [e.state for e in seen if isinstance(e, VoiceStatus)]
    assert states[:2] == [VoiceState.LISTENING, VoiceState.RECORDING] and states[-1] is VoiceState.LISTENING
    source.stop()


def test_voice_flags() -> None:
    args = parse_args(["--voice"])
    assert args.voice and not args.get_voice_models
    assert parse_args(["--get-voice-models"]).get_voice_models


def test_voice_parts_per_mode(qapp) -> None:  # noqa: ANN001
    bus = EventBus()
    assert _voice_parts(bus, parse_args(["--benchmark", "3"]), live=False) == (None, None)
    voice, speech = _voice_parts(bus, parse_args(["--demo"]), live=False)
    assert isinstance(voice, VoiceController) and isinstance(speech, SpeechControl)
    voice, speech = _voice_parts(bus, parse_args([]), live=True)
    assert isinstance(voice, VoiceController) and voice.source is None  # nothing built (or opened) until asked
    speech.close()


def test_get_voice_models_reports_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    from jarvis.desktop.voice import models

    monkeypatch.setattr(models, "models_dir", lambda: tmp_path)

    def refuse(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise models.ModelError("whisper-small.en/model.bin: SHA-256 is wrong")

    monkeypatch.setattr(models, "download_models", refuse)
    assert get_voice_models() == 1
    assert "model.bin" in capsys.readouterr().err
