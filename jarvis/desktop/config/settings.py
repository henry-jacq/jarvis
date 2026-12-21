"""User settings for the desktop HUD, kept as JSON in the Jarvis app-data folder.

Holds preferences only. Secrets never go here: API keys live in the OS
keyring (Phase 6).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from jarvis.desktop.config.theme import DEFAULT_THEME

log = logging.getLogger(__name__)


class UiSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    theme: str = DEFAULT_THEME
    always_on_top: bool = False
    show_fps: bool = False
    #: "fake" draws a synthetic waveform; "mic" reads the microphone level locally.
    audio_source: Literal["fake", "mic"] = "fake"
    #: Hand gestures through the webcam (off by default; `--gestures` or G turns them on).
    gestures_enabled: bool = False
    #: Opaque panel instead of a translucent window, for systems without compositing.
    opaque: bool = False
    #: Show the assistant's replies in the HUD.
    show_replies: bool = True
    #: Voice input: wake word, speech-to-text (off by default; `--voice` or V turns it on).
    voice_enabled: bool = False
    #: Speak the assistant's replies while voice is on.
    speak_replies: bool = True
    #: Last screen position of the collapsed orb (top-left, logical pixels).
    orb_x: int | None = None
    orb_y: int | None = None

    @field_validator("theme")
    @classmethod
    def _rename_legacy_theme(cls, value: str) -> str:
        # Themes were called holodesk-* before the desktop app took the Jarvis name.
        return "jarvis-" + value.removeprefix("holodesk-") if value.startswith("holodesk-") else value


class SettingsStore:
    def __init__(self, path: Path | None, *, persist: bool = True) -> None:
        self.path = path
        self.persist = persist and path is not None

    def load(self) -> UiSettings:
        if self.path is None or not self.path.exists():
            return UiSettings()
        try:
            return UiSettings.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError) as exc:
            log.warning("Ignoring unreadable settings file %s: %s", self.path, exc)
            return UiSettings()

    def save(self, settings: UiSettings) -> None:
        if not self.persist or self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
