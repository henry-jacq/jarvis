"""The real computer: volume through pycaw, the Start menu and opening things through the Windows shell.

All of it is COM, which has to be set up and released on the thread that uses it, so each call gets
a short thread of its own. The service's worker threads can't be used directly: importing comtypes
sets COM up on the importing thread for good, in a mode where the blocking calls of WinRT (the media
controls) are refused.
"""

from __future__ import annotations

import ctypes
import logging
import os
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from jarvis.engine.connectors.base import ConnectorError
from jarvis.engine.connectors.system.machine import App, Machine, Volume

if TYPE_CHECKING:
    from pycaw.api.endpointvolume import IAudioEndpointVolume

logger = logging.getLogger(__name__)

#: Documents, Downloads and Desktop, by the ids Windows gives them (KNOWNFOLDERID).
_FOLDER_IDS = (
    "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "374DE290-123F-4565-9164-39C4925E467B",
    "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
)
#: The Start menu's "All apps" list: the user's and all users' shortcuts, and Store apps.
_APPS_FOLDER = "shell:AppsFolder"

_NO_SOUND = "I couldn't reach a sound output."


class WindowsMachine(Machine):
    def volume(self) -> Volume:
        return _with_com(_read_volume, _NO_SOUND)

    def set_level(self, level: int) -> None:
        _with_com(lambda: _speakers().SetMasterVolumeLevelScalar(level / 100, None), _NO_SOUND)

    def set_muted(self, muted: bool) -> None:
        _with_com(lambda: _speakers().SetMute(muted, None), _NO_SOUND)

    def apps(self) -> list[App]:
        return _with_com(_start_menu, "I couldn't read the Start menu.")

    def open_app(self, app: App) -> None:
        _with_com(lambda: os.startfile(f"{_APPS_FOLDER}\\{app.id}"), "Windows couldn't open that app.")

    def folders(self) -> list[Path]:
        return [folder for folder in map(_known_folder, _FOLDER_IDS) if folder is not None]

    def open_file(self, path: Path) -> None:
        _with_com(lambda: os.startfile(path), "Windows couldn't open that file.")


def _with_com[T](work: Callable[[], T], problem: str) -> T:
    """Run `work` where COM is set up. If it fails, raise a `ConnectorError` that says `problem`."""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="system-com") as thread:
        return thread.submit(_run_with_com, work, problem).result()


def _run_with_com[T](work: Callable[[], T], problem: str) -> T:
    import comtypes

    comtypes.CoInitialize()
    try:
        return work()
    except Exception as exc:  # noqa: BLE001 - any failure means Windows refused
        # Only the reason is kept. The error's traceback holds COM objects, and releasing one after
        # CoUninitialize can crash the process, so the new error is raised once this one is gone.
        reason = _reason(exc)
    finally:
        comtypes.CoUninitialize()
    logger.warning("%s (%s)", problem, reason)
    raise ConnectorError(problem)


def _reason(exc: Exception) -> str:
    """The kind of error and its Windows code. Never the message, which can quote a file's path."""
    code = getattr(exc, "winerror", None) or getattr(exc, "hresult", None)
    return f"{type(exc).__name__}, code {code}"


def _speakers() -> IAudioEndpointVolume:
    from pycaw.utils import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


def _read_volume() -> Volume:
    speakers = _speakers()
    return Volume(level=round(speakers.GetMasterVolumeLevelScalar() * 100), muted=bool(speakers.GetMute()))


def _start_menu() -> list[App]:
    from comtypes.client import CreateObject

    items = CreateObject("Shell.Application", dynamic=True).NameSpace(_APPS_FOLDER).Items()
    entries = (items.Item(index) for index in range(items.Count))
    return [App(name=entry.Name, id=entry.Path) for entry in entries]


def _known_folder(folder_id: str) -> Path | None:
    """Where Windows keeps a folder now, which OneDrive may have moved. None if it doesn't exist."""
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(folder_id).bytes_le)
    place = ctypes.c_wchar_p()
    failed = ctypes.WinDLL("shell32").SHGetKnownFolderPath(guid, 0, None, ctypes.byref(place))
    path = place.value
    ctypes.WinDLL("ole32").CoTaskMemFree(place)
    return Path(path) if path and not failed else None
