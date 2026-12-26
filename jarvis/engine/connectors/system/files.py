"""Finding files by name, and deciding which ones may be opened.

Only the folders passed in count (Documents, Downloads and Desktop). Searching never follows a
link out of them, and `file_to_open` follows every link first and then checks where it ended up.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jarvis.engine.connectors.base import ConnectorError

#: A search gives up after this long and says so.
SEARCH_SECONDS = 3.0

#: The only types that open. Anything else is refused, because it might run code: programs, scripts
#: and shortcuts, but also web pages, SVG and the Office formats that can hold macros.
SAFE_TYPES = frozenset({
    ".pdf", ".txt", ".md", ".rtf", ".csv", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff",
    ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm",
})

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class FoundFile:
    path: Path
    modified: datetime


@dataclass(frozen=True)
class Search:
    """Every match so far, newest first."""

    files: list[FoundFile]
    #: False when time ran out before every folder was read.
    finished: bool


def search_files(folders: Sequence[Path], name: str, clock: Callable[[], float] = time.monotonic) -> Search:
    """Files whose name contains every word of `name`, in any order."""
    words = re.findall(r"[^\W_]+", name.casefold())
    if not words:
        return Search([], finished=True)
    deadline = clock() + SEARCH_SECONDS
    finished = True
    found: list[FoundFile] = []
    for entry in _entries_in(folders):
        if clock() > deadline:
            finished = False
            break
        if entry.is_file(follow_symlinks=False) and all(word in entry.name.casefold() for word in words):
            found.append(FoundFile(Path(entry.path), _modified(entry)))
    found.sort(key=lambda file: file.modified, reverse=True)
    return Search(found, finished)


def file_to_open(path: Path, folders: Sequence[Path]) -> Path:
    """The real file behind `path`, once it has passed every check. Open this one, not `path`."""
    try:
        real = path.resolve(strict=True)
        inside = any(real.is_relative_to(folder.resolve()) for folder in folders)
    except (OSError, ValueError):
        raise ConnectorError("that file isn't there any more.") from None
    if not inside:
        raise ConnectorError("I only open files in Documents, Downloads and Desktop.")
    # A colon names a hidden stream: "tool.exe:notes.pdf" is really tool.exe.
    if ":" in real.name or real.suffix.lower() not in SAFE_TYPES or not real.is_file():
        raise ConnectorError("I only open ordinary documents, pictures, music and video.")
    return real


def _entries_in(folders: Sequence[Path]) -> Iterator[os.DirEntry[str]]:
    """Files and folders, nearest the top first, so one huge folder can't use up the time for the rest."""
    waiting = deque(str(folder.resolve()) for folder in folders)
    queued = set(waiting)
    while waiting:
        for entry in _visible_entries(waiting.popleft()):
            yield entry
            if entry.is_dir(follow_symlinks=False) and entry.path not in queued:
                queued.add(entry.path)
                waiting.append(entry.path)


def _visible_entries(folder: str) -> Iterator[os.DirEntry[str]]:
    """What a folder holds, without links, hidden entries or anything Windows won't let us read."""
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not (entry.is_symlink() or entry.is_junction() or _is_hidden(entry)):
                    yield entry
    except OSError:
        return


def _is_hidden(entry: os.DirEntry[str]) -> bool:
    """A dot name anywhere, or Windows' hidden attribute, which no other system has."""
    if entry.name.startswith("."):
        return True
    if sys.platform != "win32":
        return False
    return bool(entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)


def _modified(entry: os.DirEntry[str]) -> datetime:
    """Added to the epoch because `fromtimestamp` fails on the odd dates some files carry."""
    return _EPOCH + timedelta(seconds=entry.stat(follow_symlinks=False).st_mtime)
