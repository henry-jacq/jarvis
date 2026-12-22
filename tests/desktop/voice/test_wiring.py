"""Voice in the real HUD (offscreen): V, the wake word, transcripts, MIC LIVE, spoken replies and barge-in."""

from __future__ import annotations

from PySide6.QtCore import Qt

from jarvis.desktop.assistant import AskAccepted, AskRequested
from jarvis.desktop.voice.events import VoiceLevel, VoiceState, VoiceStatus, VoiceTranscript
from jarvis.kernel.events import (
    Command,
    CommandEvent,
    ConnectorResult,
    InputEvent,
    InputKind,
    InputSource,
    Notice,
    ResultItem,
)

from tests.desktop.ui.test_command_box import asks, engine_only, find, reply

K = InputSource.KEYBOARD


class FakeVoice:
    """The voice controller: records toggles and reports states on the bus like the real source."""

    def __init__(self, bus, start_state: VoiceState = VoiceState.LISTENING) -> None:  # noqa: ANN001
        self.bus = bus
        self.start_state = start_state
        self.calls: list[bool] = []

    def set_enabled(self, enabled: bool) -> bool:
        self.calls.append(enabled)
        self.bus.emit(VoiceStatus(state=self.start_state if enabled else VoiceState.OFF))
        return enabled


class FakeSpeech:
    def __init__(self) -> None:
        self.streams: list[tuple[str, str, bool]] = []
        self.said: list[str] = []
        self.stops = 0
        self.speaking = False

    def say(self, text: str) -> None:
        self.said.append(text)

    def stream(self, key: str, text: str, final: bool) -> None:
        self.streams.append((key, text, final))

    def stop(self) -> None:
        self.stops += 1
        self.speaking = False


def build(make_stack, start_state: VoiceState = VoiceState.LISTENING):  # noqa: ANN001, ANN201
    voice, speech = FakeVoice(None, start_state), FakeSpeech()
    stack = make_stack(voice=voice, speech=speech)
    voice.bus = stack.bus
    return engine_only(stack), voice, speech


async def expand(stack, pump) -> None:  # noqa: ANN001
    """Open the panel, so the header (and its chips) is visible."""
    stack.bus.emit(InputEvent(kind=InputKind.SELECT, source=K))
    await stack.bus.drain()
    await pump(0.05)
    assert stack.hud.property("expanded") is True


async def voice_on(stack, pump) -> None:  # noqa: ANN001
    stack.bus.emit(CommandEvent(command=Command.TOGGLE_VOICE, source=K))
    await stack.bus.drain()
    await pump(0.02)


async def test_v_turns_voice_on_and_off_and_is_remembered(make_stack, pump) -> None:  # noqa: ANN001
    stack, voice, _ = build(make_stack)
    await expand(stack, pump)
    assert stack.hud.key(Qt.Key.Key_V.value, 0, False)
    await stack.bus.drain()
    await pump(0.02)
    assert voice.calls == [True] and stack.settings.voice_enabled
    assert stack.hud.property("voiceState") == "listening"
    assert stack.store.load().voice_enabled is True
    assert find(stack, "listeningChip").property("visible") is True
    assert find(stack, "micChip").property("visible") is False  # waiting for the wake word isn't recording

    await voice_on(stack, pump)  # V again
    assert voice.calls == [True, False] and not stack.settings.voice_enabled
    assert stack.hud.property("voiceState") == "off"


async def test_recording_lights_mic_live_and_drives_the_waveform(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, _ = build(make_stack)
    await expand(stack, pump)
    await voice_on(stack, pump)
    stack.bus.emit(VoiceStatus(state=VoiceState.RECORDING))
    stack.bus.emit(VoiceLevel(level=0.77, kind="mic"))
    await stack.bus.drain()
    await pump(0.02)
    assert stack.hud.property("micLive") is True and stack.hud.property("sensorLive") is True
    assert stack.hud.property("level") == 0.77
    assert find(stack, "micChip").property("visible") is True


async def test_a_wake_word_wakes_the_hud_like_the_palm(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, _ = build(make_stack)
    stack.bus.emit(InputEvent(kind=InputKind.WAKE, source=InputSource.VOICE))
    await stack.bus.drain()
    await pump(0.02)
    assert stack.hud.property("expanded") is True and stack.hud.property("listening") is True


async def test_a_transcript_is_asked_like_typed_text(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, _ = build(make_stack)
    sent = asks(stack)
    stack.bus.emit(VoiceTranscript(text="show my jobs", audio_s=1.2, transcribe_ms=700))
    await stack.bus.drain()
    await pump(0.02)
    assert [(a.text, a.source) for a in sent] == [("show my jobs", "voice")]
    assert stack.hud.property("commandBoxOpen") is True
    assert stack.hud.exchanges.rows()[-1]["prompt"] == "show my jobs"


async def test_missing_models_turn_voice_back_off(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, _ = build(make_stack, start_state=VoiceState.MODELS_MISSING)
    await voice_on(stack, pump)
    assert stack.hud.property("voiceState") == "models_missing"
    assert stack.settings.voice_enabled is False and stack.store.load().voice_enabled is False


async def test_m_is_the_hard_mic_switch_and_stops_voice(make_stack, pump) -> None:  # noqa: ANN001
    stack, voice, speech = build(make_stack)
    await voice_on(stack, pump)
    notices: list[Notice] = []
    stack.bus.subscribe(Notice, notices.append)
    stack.bus.emit(CommandEvent(command=Command.TOGGLE_MIC, source=K))
    await stack.bus.drain()
    await pump(0.02)
    assert voice.calls == [True, False] and stack.hud.property("voiceState") == "off"
    assert stack.settings.audio_source == "fake" and speech.stops >= 1
    assert any("Voice stopped" in n.text for n in notices)


async def accept(stack, pump, sent, reply_id: str = "r1") -> None:  # noqa: ANN001
    await stack.bus.publish(AskAccepted(ask_id=sent[-1].ask_id, conversation_id="c1", reply_id=reply_id))
    await pump(0.02)


async def test_replies_are_spoken_as_they_stream_while_voice_is_on(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    await voice_on(stack, pump)
    sent = asks(stack)
    stack.hud.submit("status")
    await stack.bus.drain()
    await accept(stack, pump, sent)
    spoken_hook: list[str] = []
    stack.hud.speak = spoken_hook.append
    await stack.bus.publish(reply("r1", 0, "All systems nominal, sir. "))
    await stack.bus.publish(reply("r1", 1, "Two jobs", ))
    await stack.bus.publish(reply("r1", 2, " running.", done=True, intent="system.status"))
    await pump(0.02)
    texts = [(text, final) for _key, text, final in speech.streams]
    assert texts[0] == ("All systems nominal, sir. ", False)  # speaking starts before the reply ends
    assert texts[-1] == ("All systems nominal, sir. Two jobs running.", True)
    assert spoken_hook == []  # already spoken while streaming: not spoken again at the end


async def test_replies_stay_silent_when_voice_is_off_or_speech_is_off(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    sent = asks(stack)
    stack.hud.submit("status")
    await stack.bus.drain()
    await accept(stack, pump, sent)
    await stack.bus.publish(reply("r1", 0, "Nominal, sir.", done=True))
    await pump(0.02)
    assert speech.streams == [] and speech.said == []  # voice is off

    await voice_on(stack, pump)
    stack.hud.toggleSpeech()
    assert stack.settings.speak_replies is False
    stack.hud.submit("again")
    await stack.bus.drain()
    await accept(stack, pump, sent, "r2")
    await stack.bus.publish(reply("r2", 0, "Still nominal.", done=True))
    await pump(0.02)
    assert speech.streams == [] and speech.said == []


async def test_barge_in_esc_wake_and_a_new_question_stop_speech(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    await voice_on(stack, pump)
    await expand(stack, pump)

    speech.speaking = True
    stack.bus.emit(InputEvent(kind=InputKind.DISMISS, source=K))
    await stack.bus.drain()
    assert speech.stops == 1
    assert stack.hud.property("expanded") is True  # Esc only silenced Jarvis

    speech.speaking = True
    stack.bus.emit(InputEvent(kind=InputKind.WAKE, source=InputSource.VOICE))
    await stack.bus.drain()
    assert speech.stops == 2

    sent: list[AskRequested] = asks(stack)
    stack.hud.submit("next question")
    await stack.bus.drain()
    assert speech.stops == 3 and sent


async def test_an_outcome_is_spoken_after_the_reply(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    await voice_on(stack, pump)
    sent = asks(stack)
    stack.hud.submit("what's on today")
    await stack.bus.drain()
    await accept(stack, pump, sent)
    await stack.bus.publish(reply("r1", 0, "Your day, sir. "))
    # The engine's private outcome, and the card that carries the same line.
    await stack.bus.publish(ConnectorResult(connector_id="calendar", action="calendar_list", title="Today",
                                            text="Dentist at three.", items=[ResultItem(title="Dentist")], private=True))
    await stack.bus.publish(reply("r1", 1, "", done=True, outcome="Dentist at three.", private=True))
    await stack.bus.publish(reply("r1", 1, "", done=True, outcome="Dentist at three.", private=True))  # repeated
    await pump(0.02)
    assert speech.streams[-1][1:] == ("Your day, sir. ", True)
    assert speech.said == ["Dentist at three."]  # once, after the text


async def test_the_same_line_is_not_spoken_twice(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    await voice_on(stack, pump)
    sent = asks(stack)
    stack.hud.submit("volume forty")
    await stack.bus.drain()
    await accept(stack, pump, sent)
    await stack.bus.publish(reply("r1", 0, "Volume at 40, sir.", done=True, outcome="Volume at 40, sir."))
    await pump(0.02)
    assert [t for _key, t, _final in speech.streams] == ["Volume at 40, sir."] and speech.said == []


async def test_an_approved_action_is_spoken_only_while_voice_is_on(make_stack, pump) -> None:  # noqa: ANN001
    stack, _voice, speech = build(make_stack)
    done = ConnectorResult(connector_id="email", action="email_send", title="Email", text="Sent, sir.",
                           execution_id="ex1", private=True)
    await stack.bus.publish(done)
    assert speech.said == []
    await voice_on(stack, pump)
    await stack.bus.publish(done)
    await stack.bus.publish(done.model_copy(update={"execution_id": None}))  # a reply says this one
    assert speech.said == ["Sent, sir."]
