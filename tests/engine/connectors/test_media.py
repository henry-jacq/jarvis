"""The Media connector: commands, what's on, and saved playlists, all on a fake player."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

import pytest

from jarvis.engine.connectors import runtime
from jarvis.engine.connectors.media.player import Answer, Command, Track
from jarvis.engine.connectors.media.playlists import find_playlists
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from tests.engine.connectors.conftest import MARKER

FOCUS = "https://open.spotify.com/playlist/focus1"


@dataclass
class FakePlayer:
    answer: Answer = Answer.ACCEPTED
    track: Track | None = None
    slow: bool = False
    sent: list[Command] = field(default_factory=list)

    def send(self, command: Command) -> Answer:
        self.sent.append(command)
        if self.slow:
            raise TimeoutError
        return self.answer

    def now_playing(self) -> Track | None:
        if self.slow:
            raise TimeoutError
        return self.track


@pytest.fixture
def player(monkeypatch) -> FakePlayer:
    fake = FakePlayer()
    monkeypatch.setattr(runtime, "current", replace(runtime.current, media_player=fake))
    return fake


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    links: list[str] = []
    monkeypatch.setattr(runtime, "current", replace(runtime.current, open_link=links.append))
    return links


def control(jarvis, command: str):
    return jarvis.run_connector_action("media_control", {"command": command}, source="assistant")


def now_playing(jarvis, source: str = "assistant"):
    return jarvis.run_connector_action("media_now_playing", source=source)


def open_playlist(jarvis, name: str):
    return jarvis.run_connector_action("media_open_playlist", {"playlist": name}, source="assistant")


def remember(jarvis, **memories: str) -> None:
    for key, content in memories.items():
        jarvis.propose_memory(MemoryCandidateCreate(scope="global", key=key, content=content))


# ── commands ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["play", "pause", "next", "previous"])
def test_each_command_reaches_the_player(jarvis, player, command) -> None:
    done = control(jarvis, command)
    assert (done.status, done.text, player.sent) == ("done", "Done, sir.", [command])


@pytest.mark.parametrize(("answer", "phrase"), [
    (Answer.UNSUPPORTED, "isn't offering that"),
    (Answer.REFUSED, "refused"),
    (Answer.NO_PLAYER, "no player is running"),
])
def test_a_command_that_did_nothing_never_reads_as_done(jarvis, player, answer, phrase) -> None:
    player.answer = answer
    failed = control(jarvis, "next")
    assert failed.status == "failed" and phrase in failed.text


def test_a_command_without_an_answer_is_uncertain_and_not_repeated(jarvis, player) -> None:
    player.slow = True
    unsure = control(jarvis, "pause")
    assert unsure.status == "failed" and "can't be certain" in unsure.text and player.sent == ["pause"]


@pytest.mark.parametrize("args", [{}, {"command": ""}, {"command": "record"}])
def test_unknown_commands_never_reach_the_player(jarvis, player, args) -> None:
    assert jarvis.run_connector_action("media_control", args).status == "failed"
    assert player.sent == []


# ── what's playing ───────────────────────────────────────────────────────

@pytest.mark.parametrize(("track", "line"), [
    (Track("Clair de Lune", "Debussy", "Spotify", playing=True), "Clair de Lune by Debussy, sir, in Spotify."),
    (Track("A talk", "", "Edge", playing=True), "A talk, sir, in Edge."),
    (Track("A talk", "", "Edge", playing=False), "Nothing's playing, sir; Edge has A talk lined up."),
    (Track("", "Debussy", "VLC", playing=True), "VLC isn't saying what's on, sir."),
    (Track("{address} {0}", "", "VLC", playing=True), "{address} {0}, sir, in VLC."),
    (None, "Nothing's playing, sir."),
])
def test_what_is_playing(jarvis, player, track, line) -> None:
    player.track = track
    shown = now_playing(jarvis)
    assert (shown.status, shown.text) == ("done", line)


def test_a_player_that_does_not_answer_is_reported(jarvis, player) -> None:
    player.slow = True
    failed = now_playing(jarvis)
    assert failed.status == "failed" and "didn't answer in time" in failed.text


def test_titles_stay_out_of_the_audit_log_the_logs_and_models(jarvis, player, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    player.track = Track(MARKER, MARKER, "Spotify", playing=True)
    shown = now_playing(jarvis)
    assert shown.private and MARKER in shown.text
    assert MARKER not in now_playing(jarvis, source="mcp").text
    details = [row.details for row in jarvis.db.query(AuditEvent)]
    assert details and MARKER not in str(details) and MARKER not in caplog.text


# ── playlists ────────────────────────────────────────────────────────────

def test_a_saved_playlist_opens_without_claiming_to_play(jarvis, opened) -> None:
    remember(jarvis, focus_playlist=f"The focus playlist is {FOCUS}.")
    done = open_playlist(jarvis, "my Focus playlist")
    assert done.status == "done" and "is open" in done.text and "Press play" in done.text
    assert opened == [FOCUS]


@pytest.mark.parametrize("memories", [
    {},
    {"gym_playlist": "https://open.spotify.com/playlist/gym"},
    {"focus_playlist": "the one with the piano"},  # no link was saved
    {"focus_notes": "https://open.spotify.com/playlist/notes"},  # not called a playlist
])
def test_an_unknown_playlist_says_how_to_save_one(jarvis, opened, memories) -> None:
    remember(jarvis, **memories)
    missing = open_playlist(jarvis, "focus")
    assert missing.status == "failed" and "remember that my focus playlist is" in missing.text
    assert opened == []


def test_several_matches_are_asked_about_without_naming_them(jarvis, opened) -> None:
    remember(jarvis, deep_focus_playlist=FOCUS, morning_focus_playlist="spotify:playlist:abc")
    asked = open_playlist(jarvis, "focus")
    assert asked.status == "failed" and "full name" in asked.text
    assert "morning" not in asked.text and opened == []
    assert open_playlist(jarvis, "morning focus").status == "done" and opened == ["spotify:playlist:abc"]


@pytest.mark.parametrize("link", [
    f"https://{MARKER}.example.com/playlist",
    "http://open.spotify.com/playlist/plain",
    "https://open.spotify.com.example.com/playlist",
    "file:///C:/Windows/System32/calc.exe",
])
def test_a_link_to_anywhere_else_is_refused(jarvis, opened, link) -> None:
    remember(jarvis, focus_playlist=link)
    refused = open_playlist(jarvis, "focus")
    assert refused.status == "failed" and "I only open Spotify" in refused.text
    assert MARKER not in refused.text and opened == []


def test_a_link_windows_cannot_open_is_reported(jarvis, monkeypatch) -> None:
    def broken(url: str) -> None:
        raise OSError(url)

    monkeypatch.setattr(runtime, "current", replace(runtime.current, open_link=broken))
    remember(jarvis, focus_playlist="spotify:playlist:abc")
    failed = open_playlist(jarvis, "focus")
    assert failed.status == "failed" and "couldn't open that link" in failed.text


def test_an_exact_playlist_name_beats_a_partial_one() -> None:
    saved = {"focus_playlist": FOCUS, "deep focus playlist": "spotify:playlist:deep"}
    assert find_playlists(saved, "focus") == [FOCUS]
    assert find_playlists(saved, "deep") == ["spotify:playlist:deep"]
    assert find_playlists(saved, "my playlist") == [FOCUS, "spotify:playlist:deep"]
    assert find_playlists({}, "") == []


# ── status ───────────────────────────────────────────────────────────────

def test_status_never_asks_the_player(jarvis, player, monkeypatch) -> None:
    def state() -> str:
        return next(info.state for info in jarvis.connectors() if info.id == "media")

    player.slow = True
    assert state() == "connected"
    monkeypatch.setattr(runtime, "current", replace(runtime.current, media_player=None))
    assert state() == "unavailable" and "need Windows" in control(jarvis, "play").text
