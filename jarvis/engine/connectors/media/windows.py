"""The real player: Windows' own media controls, the ones behind the keyboard's play and pause keys."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from jarvis.engine.connectors.media.player import Answer, Command, Track

if TYPE_CHECKING:
    from winrt.windows.foundation import IAsyncOperation
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSession as Session
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

#: How long to wait for each answer from Windows. A command takes two.
WAIT_SECONDS = 3.0
#: Titles come from any app or web page, so they are cut to a sensible length.
MAX_TEXT = 200

#: Apps whose Windows id doesn't hold their name.
_APP_NAMES = {"308046B0AF4A39CB": "Firefox", "MSEdge": "Edge", "ZuneMusic": "Media Player"}


class WindowsMediaPlayer:
    """The `MediaPlayer` for whichever app is playing."""

    def send(self, command: Command) -> Answer:
        return _on_own_thread(lambda: _send(_pick(_manager(), prefer_playing=command != "play"), command))

    def now_playing(self) -> Track | None:
        return _on_own_thread(lambda: _read(_pick(_manager(), prefer_playing=True)))


def _on_own_thread[T](work: Callable[[], T]) -> T:
    """Run `work` on a new thread, where waiting for Windows is always allowed.

    The caller's thread may be a single-threaded COM apartment (importing `comtypes`, which
    `pycaw` needs, makes it one), and `wait()` raises `RuntimeError` there.
    """
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="media") as pool:
        return pool.submit(work).result()


def _finish[T](operation: IAsyncOperation[T]) -> T:
    """Wait for Windows to answer. Raises `TimeoutError`, or `OSError` if the operation failed."""
    from winrt.windows.foundation import AsyncStatus

    if operation.wait(WAIT_SECONDS) == AsyncStatus.STARTED:
        operation.cancel()
        raise TimeoutError
    return operation.get_results()


def _manager() -> Manager:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

    return _finish(GlobalSystemMediaTransportControlsSessionManager.request_async())


def _pick(manager: Manager, prefer_playing: bool) -> Session | None:
    """The player Windows would control; with `prefer_playing`, one that is playing comes first."""
    current = manager.get_current_session()
    if not prefer_playing or (current is not None and _is_playing(current)):
        return current
    return next((session for session in manager.get_sessions() if _is_playing(session)), current)


def _is_playing(session: Session) -> bool:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus

    return session.get_playback_info().playback_status == PlaybackStatus.PLAYING


def _send(session: Session | None, command: Command) -> Answer:
    if session is None:
        return Answer.NO_PLAYER
    controls = session.get_playback_info().controls
    enabled, request = {
        "play": (controls.is_play_enabled, session.try_play_async),
        "pause": (controls.is_pause_enabled, session.try_pause_async),
        "next": (controls.is_next_enabled, session.try_skip_next_async),
        "previous": (controls.is_previous_enabled, session.try_skip_previous_async),
    }[command]
    if not enabled:
        return Answer.UNSUPPORTED
    return Answer.ACCEPTED if _finish(request()) else Answer.REFUSED


def _read(session: Session | None) -> Track | None:
    if session is None:
        return None
    details = _finish(session.try_get_media_properties_async())
    title, artist = (details.title, details.artist) if details is not None else ("", "")
    return Track(_one_line(title), _one_line(artist), app=app_name(session.source_app_user_model_id),
                 playing=_is_playing(session))


def _one_line(text: str) -> str:
    return " ".join(text.split())[:MAX_TEXT]


def app_name(app_id: str) -> str:
    """A readable name from a Windows app id: "Spotify.exe" and "SpotifyAB.SpotifyMusic_x!Spotify" -> "Spotify"."""
    package, _, entry = app_id.partition("!")
    # Many store apps call their entry just "App", so the package says more.
    name = entry if entry not in ("", "App") else package.split("_")[0]
    if name.lower().endswith(".exe"):
        name = name[:-len(".exe")]
    name = name.rsplit("\\", 1)[-1].rsplit(".", 1)[-1]
    return _APP_NAMES.get(name, name) or "an unnamed app"
