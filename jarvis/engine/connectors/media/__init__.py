"""Media: control whichever player is running, say what's on, and open saved playlist links.

Playback goes through Windows' own media controls, never a music service's API. Playlists are
memories the owner saved ("remember that my focus playlist is <link>").
"""

from __future__ import annotations

from pydantic import Field

from jarvis.engine.connectors.base import (
    ActionResult,
    ActionSpec,
    Args,
    Connector,
    ConnectorError,
    Manifest,
    NeedsDetail,
    OutcomeUnknown,
    Say,
    Status,
)
from jarvis.engine.connectors.media.player import Answer, Command, MediaPlayer, Track
from jarvis.engine.connectors.media.playlists import find_playlists
from jarvis.kernel.events import ConnectorState
from jarvis.kernel.net import HostNotAllowed


class ControlArgs(Args):
    command: Command


class NowPlayingArgs(Args):
    pass


class PlaylistArgs(Args):
    playlist: str = Field(min_length=1)


_NOT_DONE = {
    Answer.NO_PLAYER: "no player is running. Start one and ask again.",
    Answer.UNSUPPORTED: "the player isn't offering that at the moment.",
    Answer.REFUSED: "the player refused.",
}


class MediaConnector(Connector):
    manifest = Manifest(
        id="media",
        name="Media",
        description="Controls whichever player is running and opens your saved playlists.",
        tier="local",
        opens=("spotify:", "open.spotify.com", "music.youtube.com", "www.youtube.com", "youtube.com",
               "music.apple.com"),
        actions=(
            ActionSpec(
                "control", "Control playback", "Play, pause, or skip to the next or previous track.", ControlArgs,
                intent="media.control",
                guide=("Control the music or video that is already on: play or resume, pause or stop, next, previous. "
                       "Not for a named playlist or song. entities: {command: play|pause|next|previous}"),
            ),
            ActionSpec(
                "now_playing", "What's playing", "Say what is playing, by whom and in which app.", NowPlayingArgs,
                private=True, kind="search",
                intent="media.now_playing",
                guide="Say which song, video or artist is playing right now. entities: {}",
            ),
            ActionSpec(
                "open_playlist", "Open a playlist", "Open one of the user's saved playlist links by name.",
                PlaylistArgs,
                intent="media.open_playlist",
                guide=("Open, play or put on one of the user's saved playlists by name. "
                       "entities: {playlist: its name in the user's words, e.g. 'focus'}"),
            ),
        ),
    )

    def status(self) -> Status:
        if self.ctx.media_player is None:
            return Status(ConnectorState.UNAVAILABLE, "Needs Windows.")
        return Status(ConnectorState.CONNECTED)

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        try:
            track = self._player().now_playing()
        except TimeoutError:
            raise ConnectorError("the player didn't answer in time. Ask again in a moment.") from None
        return ActionResult(_describe(track))

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        if isinstance(args, PlaylistArgs):
            return self._open_playlist(args.playlist)
        if isinstance(args, ControlArgs):
            return self._control(args.command)
        raise NotImplementedError(action.id)

    def _player(self) -> MediaPlayer:
        if self.ctx.media_player is None:
            raise ConnectorError("media controls need Windows.")
        return self.ctx.media_player

    def _control(self, command: Command) -> ActionResult:
        try:
            answer = self._player().send(command)
        except TimeoutError:
            raise OutcomeUnknown("the player didn't answer in time.") from None
        if answer is not Answer.ACCEPTED:
            raise ConnectorError(_NOT_DONE[answer])
        return ActionResult(Say("done"))

    def _open_playlist(self, name: str) -> ActionResult:
        """Open the link. What the owner saved stays out of the messages: they can reach a model."""
        links = find_playlists(self.ctx.memories(), name)
        if not links:
            raise ConnectorError("no playlist link is saved under that name. "
                                 "To save one, say \"remember that my focus playlist is\" and paste its link.")
        if len(links) > 1:
            raise NeedsDetail("the playlist's full name (several match)")
        try:
            self.ctx.open_link(links[0])
        except HostNotAllowed:
            raise ConnectorError("I only open Spotify, YouTube and Apple Music playlists, "
                                 "and that one's link goes elsewhere.") from None
        except OSError:
            raise ConnectorError("Windows couldn't open that link. "
                                 "Try saving the playlist's web link instead.") from None
        return ActionResult(Say("media_playlist_open"))


def _describe(track: Track | None) -> Say:
    if track is None:
        return Say("media_nothing")
    if not track.title:
        return Say("media_untitled", {"app": track.app})
    what = f"{track.title} by {track.artist}" if track.artist else track.title
    return Say("media_playing" if track.playing else "media_paused", {"track": what, "app": track.app})
