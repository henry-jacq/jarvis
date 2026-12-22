"""The Windows side of Media, on made-up sessions: no real player is asked or controlled."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

pytest.importorskip("winrt.windows.media.control")
from winrt.windows.foundation import AsyncStatus  # noqa: E402
from winrt.windows.media.control import (  # noqa: E402
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)

from jarvis.engine.connectors.media import windows  # noqa: E402
from jarvis.engine.connectors.media.player import Answer, Track  # noqa: E402

COMMANDS = {"play": "try_play_async", "pause": "try_pause_async",
            "next": "try_skip_next_async", "previous": "try_skip_previous_async"}


@dataclass
class FakeOperation:
    result: object
    status: AsyncStatus = AsyncStatus.COMPLETED
    cancelled: bool = False
    waited_on: list[threading.Thread] = field(default_factory=list)

    def wait(self, seconds: float) -> AsyncStatus:
        assert 0 < seconds <= 10
        self.waited_on.append(threading.current_thread())
        return self.status

    def cancel(self) -> None:
        self.cancelled = True

    def get_results(self) -> object:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeSession:
    """A player: which commands it offers, what it answers and what it has on."""

    def __init__(self, app: str = "Spotify.exe", playing: bool = True, enabled: bool = True,
                 answer: FakeOperation | None = None, details: SimpleNamespace | None = None) -> None:
        self.source_app_user_model_id = app
        self.sent: list[str] = []
        self.answer = answer or FakeOperation(True)
        self._details = FakeOperation(details)
        self._info = SimpleNamespace(
            playback_status=PlaybackStatus.PLAYING if playing else PlaybackStatus.PAUSED,
            controls=SimpleNamespace(**{f"is_{command}_enabled": enabled for command in COMMANDS}))
        for command, method in COMMANDS.items():
            setattr(self, method, lambda command=command: self._take(command))

    def _take(self, command: str) -> FakeOperation:
        self.sent.append(command)
        return self.answer

    def get_playback_info(self) -> SimpleNamespace:
        return self._info

    def try_get_media_properties_async(self) -> FakeOperation:
        return self._details


@pytest.fixture
def running(monkeypatch):
    """Say which players are running; Windows' own choice is the first."""
    def use(*sessions: FakeSession) -> windows.WindowsMediaPlayer:
        manager = SimpleNamespace(get_current_session=lambda: sessions[0] if sessions else None,
                                  get_sessions=lambda: list(sessions))
        monkeypatch.setattr(windows, "_manager", lambda: manager)
        return windows.WindowsMediaPlayer()

    return use


@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_uses_its_own_control(running, command) -> None:
    session = FakeSession()
    assert running(session).send(command) is Answer.ACCEPTED
    assert session.sent == [command]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_switched_off_control_is_not_tried(running, command) -> None:
    session = FakeSession(enabled=False)
    assert running(session).send(command) is Answer.UNSUPPORTED
    assert session.sent == []


def test_a_refusal_and_no_player_are_told_apart(running) -> None:
    assert running(FakeSession(answer=FakeOperation(False))).send("pause") is Answer.REFUSED
    assert running().send("pause") is Answer.NO_PLAYER
    assert running().now_playing() is None


def test_a_slow_answer_is_cancelled_and_a_broken_one_raises(running) -> None:
    slow = FakeOperation(None, AsyncStatus.STARTED)
    with pytest.raises(TimeoutError):
        running(FakeSession(answer=slow)).send("pause")
    assert slow.cancelled
    with pytest.raises(OSError, match="gone"):
        running(FakeSession(answer=FakeOperation(OSError("gone"), AsyncStatus.ERROR))).send("pause")


def test_waiting_happens_off_the_callers_thread(running) -> None:
    session = FakeSession()
    running(session).send("next")
    assert session.answer.waited_on and threading.current_thread() not in session.answer.waited_on


def test_the_player_that_is_playing_is_the_one_meant(running) -> None:
    paused, playing = FakeSession(app="Spotify.exe", playing=False), FakeSession(app="chrome.exe")
    player = running(paused, playing)
    player.send("pause")
    player.send("play")  # resuming is for the one Windows remembers
    assert (playing.sent, paused.sent) == (["pause"], ["play"])
    assert player.now_playing().app == "chrome"
    assert running(paused).now_playing().app == "Spotify"


def test_missing_and_untidy_details(running) -> None:
    assert running(FakeSession()).now_playing() == Track("", "", "Spotify", playing=True)
    untidy = SimpleNamespace(title=" Clair\nde  Lune ", artist="")
    assert running(FakeSession(details=untidy)).now_playing().title == "Clair de Lune"
    endless = SimpleNamespace(title="x" * 5000, artist="y")
    assert len(running(FakeSession(details=endless)).now_playing().title) == windows.MAX_TEXT


@pytest.mark.parametrize(("app_id", "name"), [
    ("Spotify.exe", "Spotify"),
    ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "Spotify"),
    ("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", "Media Player"),
    ("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", "AppleMusicWin"),
    ("308046B0AF4A39CB", "Firefox"),
    ("C:\\Apps\\VLC.EXE", "VLC"),
    ("", "an unnamed app"),
])
def test_app_names_are_readable(app_id, name) -> None:
    assert windows.app_name(app_id) == name
