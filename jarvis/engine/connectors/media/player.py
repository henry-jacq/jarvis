"""What the Media connector needs from whichever player is running. Tests put a fake one here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

Command = Literal["play", "pause", "next", "previous"]


class Answer(StrEnum):
    """What came of a command."""

    ACCEPTED = "accepted"
    REFUSED = "refused"
    #: The player has this control switched off, for good or just now (no next track, already paused).
    UNSUPPORTED = "unsupported"
    NO_PLAYER = "no player"


@dataclass(frozen=True)
class Track:
    """What a player says it has on. `title` and `artist` are empty when it doesn't say."""

    title: str
    artist: str
    app: str
    playing: bool


class MediaPlayer(Protocol):
    """Both calls wait a few seconds at most, then raise `TimeoutError`."""

    def send(self, command: Command) -> Answer: ...

    def now_playing(self) -> Track | None:
        """None when no player is running."""
