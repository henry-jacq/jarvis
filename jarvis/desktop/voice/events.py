"""Desktop-local voice events.

They live here, not in `jarvis.kernel.events`, so they can never arrive from the network
(the wire codec decodes only kernel events). A wake word still reaches the rest of the app
as the shared `InputEvent(kind=WAKE)`, and a transcript as an `AskRequested` with
``source="voice"``, exactly like the palm, the hotkey and typed text.
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar, Literal

from pydantic import Field

from jarvis.kernel.events import Event


class VoiceState(StrEnum):
    OFF = "off"
    STARTING = "starting"
    #: The mic is open and only the wake-word model hears it.
    LISTENING = "listening"
    #: Recording what was said after the wake word (MIC LIVE).
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    MODELS_MISSING = "models_missing"
    NO_MIC = "no_mic"
    ERROR = "error"


#: States in which the microphone is open.
MIC_OPEN = frozenset({VoiceState.LISTENING, VoiceState.RECORDING, VoiceState.TRANSCRIBING})


class VoiceStatus(Event):
    state: VoiceState
    detail: str = ""


class VoiceLevel(Event):
    """Loudness for the waveform while recording (``mic``) or while Jarvis speaks (``speech``)."""

    record: ClassVar[bool] = False

    level: float = Field(ge=0.0, le=1.0)
    kind: Literal["mic", "speech"] = "mic"


class VoiceTranscript(Event):
    """What the owner said after the wake word (sent to the assistant like typed text)."""

    text: str
    #: Seconds of speech and how long transcription took (for the log and the bench).
    audio_s: float = 0.0
    transcribe_ms: int = 0
